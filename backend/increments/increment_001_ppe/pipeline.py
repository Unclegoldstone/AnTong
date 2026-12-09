"""单帧不规范着装检测：安全帽与安全服正类均未检出的人员才输出违规人物框。"""
from copy import deepcopy
from pathlib import Path
from threading import Lock, RLock
import math
import numpy as np
import yaml
from common.schemas import Annotation, IncrementOutput, Metric
from common.roi import crop_roi, map_annotations

ROOT = Path(__file__).resolve().parent
INCREMENT_ID = 'increment_001_ppe'
PPE = {
    'Hardhat': ('helmet', True, '已戴安全帽'),
    'NO-Hardhat': ('helmet', False, '未戴安全帽'),
    'Safety Vest': ('vest', True, '已穿安全服'),
    'NO-Safety Vest': ('vest', False, '未穿安全服'),
}


def expanded_crop(box, shape, padding):
    x1,y1,x2,y2 = box
    w,h = x2-x1,y2-y1
    return max(0,int(x1-w*padding)),max(0,int(y1-h*padding)),min(shape[1],math.ceil(x2+w*padding)),min(shape[0],math.ceil(y2+h*padding))


def owner_of(coords, people, slot='helmet'):
    """按头部/躯干位置为两类装备分别选择唯一人员，防止邻人装备串配。"""
    cx,cy = (coords[0]+coords[2])/2,(coords[1]+coords[3])/2
    candidates=[]
    low,high,target=(-.15,.4,.12) if slot=='helmet' else (.18,.82,.45)
    for i,(x1,y1,x2,y2) in enumerate(people):
        rx,ry=(cx-x1)/max(1,x2-x1),(cy-y1)/max(1,y2-y1)
        if -.1 <= rx <= 1.1 and low <= ry <= high:
            candidates.append(((rx-.5)**2+(ry-target)**2,i))
    return min(candidates)[1] if candidates else None


def decide(evidence, margin, visible=True):
    """缺少装备证据不等于未穿戴；证据冲突或对应部位不可见时保留未知。"""
    if not visible or not evidence: return None,None
    positive,negative=evidence.get(True),evidence.get(False)
    if positive and negative and abs(positive[0]-negative[0]) <= margin: return None,None
    if positive and (not negative or positive[0] > negative[0]): return True,positive
    return False,negative


class SnapshotSession:
    def __init__(self, config):
        self.config=deepcopy(config)
        self.lock=RLock()
        self.closed=False
        self.last_frame=-1
        self.last_time=-1.
        # 仅调度层使用的最近快照缓存，不含跨帧人员ID或确认状态。
        self.last_snapshot=None
        self.last_snapshot_time=None


def build_output(*,people,scores,evidence,width,height,task_id,camera_id,frame_id,timestamp_ms,min_height,margin):
    """Only people without either positive PPE detection are improper.

    Positive evidence has already passed the confidence threshold and unique
    ownership matching in infer(). Negative/ambiguous PPE detections never
    override a positive helmet or vest. min_height/margin stay in the signature
    for existing callers; min_height only gates the crop inference upstream.
    """
    annotations=[]
    normalize=lambda box: tuple(max(0.,min(1.,v/(width if i%2==0 else height))) for i,v in enumerate(box))
    for i,(box,score) in enumerate(zip(people,scores)):
        helmet_detected=bool(evidence[i].get('helmet',{}).get(True))
        vest_detected=bool(evidence[i].get('vest',{}).get(True))
        if helmet_detected or vest_detected:
            continue
        annotations.append(Annotation(id=f'f{frame_id}-improper-{i}',coordinates=normalize(box),
            label='不规范着装',class_name='improper_attire',confidence=score,
            level='warning',attributes={'helmet':False,'vest':False}))
    return IncrementOutput(task_id=task_id,camera_id=camera_id,increment_id=INCREMENT_ID,frame_id=frame_id,
        timestamp_ms=timestamp_ms,sample_timestamp_ms=timestamp_ms,
        statistics=[Metric(key='improper_attire',name='不规范着装人数',value=len(annotations),unit='人')],
        annotations=annotations)




class PPEDetector:
    def __init__(self,config_path=ROOT/'config.yaml'):
        self.root=Path(config_path).resolve().parent
        self.config=yaml.safe_load(Path(config_path).read_text(encoding='utf-8'))
        self.weights=self.root/self.config['ppe_weights']; self.person_weights=self.root/self.config['person_weights']
        for path in (self.weights,self.person_weights):
            if not path.is_file(): raise FileNotFoundError(path)
        self._model=None; self._person_model=None; self._lock=Lock(); self.device=None; self.load_count=0

    def create_session(self,settings=None):
        config=deepcopy(self.config)
        if settings is not None: config['person_confidence']=settings.personConfidence
        return SnapshotSession(config)

    def _load(self):
        if self._model is not None: return
        import torch
        from ultralytics import YOLO
        requested=self.config.get('device','auto')
        self.device=(0 if torch.cuda.is_available() else 'cpu') if requested=='auto' else requested
        person,ppe=YOLO(str(self.person_weights)),YOLO(str(self.weights))
        self.person_classes=[i for i,n in person.names.items() if n.lower()=='person']
        self.ppe_classes=[i for i,n in ppe.names.items() if n in PPE]
        if not self.person_classes or set(PPE)-set(ppe.names.values()): raise ValueError('人员/安全帽/安全服模型类别不匹配')
        self._person_model,self._model=person,ppe; self.load_count+=1

    def infer(self,frame,*,task_id,camera_id,frame_id,timestamp_ms,threshold=.25,roi=None,session=None):
        if frame is None or frame.ndim!=3 or frame.shape[2]!=3: raise ValueError('输入必须是BGR图像')
        session=session or self.create_session()
        original_shape=frame.shape
        frame,bounds=crop_roi(frame,roi)
        with session.lock:
            if session.closed: raise ValueError('快照会话已结束')
            if frame_id<=session.last_frame or not math.isfinite(timestamp_ms) or timestamp_ms<session.last_time:
                raise ValueError('帧顺序或时间戳无效')
            with self._lock:
                self._load()
                result=self._person_model.predict(frame,classes=self.person_classes,conf=session.config['person_confidence'],
                    imgsz=self.config['person_image_size'],device=self.device,save=False,verbose=False)[0]
                people=result.boxes.xyxy.cpu().tolist(); scores=result.boxes.conf.cpu().tolist()
                evidence=[{'helmet':{},'vest':{}} for _ in people]; crops=[]; metadata=[]
                for index,box in enumerate(people):
                    if box[3]-box[1]<self.config['min_person_height']: continue
                    x1,y1,x2,y2=expanded_crop(box,frame.shape,self.config['padding'])
                    if x2>x1 and y2>y1:
                        crops.append(frame[y1:y2,x1:x2].copy()); metadata.append((index,x1,y1))
                for offset in range(0,len(crops),self.config['batch_size']):
                    batch=crops[offset:offset+self.config['batch_size']]
                    predictions=self._model.predict(batch,classes=self.ppe_classes,conf=threshold,
                        imgsz=self.config['ppe_image_size'],device=self.device,save=False,verbose=False)
                    for prediction,(index,dx,dy) in zip(predictions,metadata[offset:offset+len(batch)]):
                        for coords,cls,conf in zip(prediction.boxes.xyxy.cpu().tolist(),prediction.boxes.cls.cpu().tolist(),prediction.boxes.conf.cpu().tolist()):
                            name=prediction.names[int(cls)]
                            if name not in PPE: continue
                            coords=[coords[0]+dx,coords[1]+dy,coords[2]+dx,coords[3]+dy]
                            slot,state,_=PPE[name]
                            if owner_of(coords,people,slot)!=index: continue
                            old=evidence[index][slot].get(state)
                            if old is None or conf>old[0]: evidence[index][slot][state]=(float(conf),coords,name)
            height,width=frame.shape[:2]
            output=build_output(people=people,scores=scores,evidence=evidence,width=width,height=height,
                task_id=task_id,camera_id=camera_id,frame_id=frame_id,timestamp_ms=timestamp_ms,
                min_height=self.config['min_person_height'],margin=self.config['conflict_margin'])
            session.last_frame,session.last_time=frame_id,timestamp_ms
            return map_annotations(output,bounds,original_shape)

    def finish_session(self,session,timestamp_ms,reason):
        with session.lock:
            session.closed=True; session.last_snapshot=None
            return {}
