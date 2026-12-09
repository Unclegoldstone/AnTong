"""共享人员模型，每个输入源独立 ByteTrack 和危险区确认状态。"""
from pathlib import Path
from threading import Lock, RLock
from types import SimpleNamespace
import math
import cv2
import numpy as np
import yaml
from common.roi import crop_roi
from common.schemas import Annotation, AlarmRecord, IncrementOutput, Metric, Settings
from .intrusion import AlarmState

ROOT = Path(__file__).resolve().parent
INCREMENT_ID = 'increment_003_danger_area'


class DangerAreaDetector:
    def __init__(self):
        self.models = {}
        self.lock = Lock()
        self.config = yaml.safe_load((ROOT/'config.yaml').read_text(encoding='utf-8'))

    def create_session(self, settings=None):
        config = (settings or Settings(incrementId=INCREMENT_ID)).model_copy(deep=True)
        if not config.dangerArea.regions:
            raise ValueError('增量3需要先绘制至少一个危险区')
        from ultralytics.trackers.byte_tracker import BYTETracker
        # 当前固定版本的 BYTETracker 自带每实例 ID 计数器。
        tracker = BYTETracker(SimpleNamespace(**config.tracker.model_dump()))
        alarm = config.dangerArea
        return SimpleNamespace(config=config, tracker=tracker,
            manager=AlarmState(confirm=alarm.confirm, recover=alarm.recover, lost=alarm.lost, cooldown=alarm.cooldown),
            lock=RLock(), last_frame=-1, last_time=-1., closed=False, total=0)

    def predict(self, frame, session, threshold):
        # 模型只加载一次；predict 串行访问，跟踪状态不放在共享 YOLO 对象里。
        name = session.config.dangerArea.model
        with self.lock:
            if name not in self.models:
                import torch
                from ultralytics import YOLO
                model = YOLO(str(ROOT / self.config['weights'][name]))
                device = 0 if torch.cuda.is_available() else 'cpu'
                ids = [int(k) for k, v in model.names.items() if v.lower() == 'person']
                if not ids:
                    raise ValueError('模型缺少 person 类别')
                self.models[name] = model, device, ids
            model, device, ids = self.models[name]
            boxes = model.predict(frame, conf=threshold, classes=ids, imgsz=self.config['image_size'],
                device=device, verbose=False, save=False)[0].boxes.cpu().numpy()
        return session.tracker.update(boxes, frame)

    def infer(self, frame, *, task_id, camera_id, frame_id, timestamp_ms, threshold=.2, roi=None, session=None):
        if session is None:
            raise ValueError('危险区检测必须提供独立会话')
        with session.lock:
            now = timestamp_ms / 1000
            if session.closed or frame_id <= session.last_frame or not math.isfinite(now) or now < session.last_time:
                raise ValueError('会话已关闭或帧时间顺序无效')
            cropped, bounds = crop_roi(frame, session.config.roi)
            tracks = self.predict(cropped, session, threshold)
            left, top, right, bottom = bounds
            h, w = frame.shape[:2]
            regions = session.config.dangerArea.regions
            polygons = [np.array(r.points, np.float32) for r in regions]
            people, observations = [], {}
            for x1, y1, x2, y2, tid, score, *_ in tracks:
                box = ((left+x1)/w, (top+y1)/h, (left+x2)/w, (top+y2)/h)
                box = tuple(max(0., min(1., float(v))) for v in box)
                foot = ((box[0]+box[2])/2, box[3])
                for rid, poly in enumerate(polygons):
                    observations[(rid, int(tid))] = cv2.pointPolygonTest(poly, foot, False) >= 0
                people.append((int(tid), box, float(score)))
            events, active = session.manager.update(now, observations)
            # 仅当前帧可见且已确认的人员计入实时人数；漏检宽限只维持区域警示状态。
            intruders = {tid for tid, _, _ in people if any((rid, tid) in active and observations[(rid, tid)] for rid in range(len(regions)))}
            annotations, alarms = [], []
            for rid, region in enumerate(regions):
                warning = any(k[0] == rid for k in active)
                xs, ys = zip(*region.points)
                annotations.append(Annotation(type='polygon', points=region.points,
                    coordinates=(min(xs), min(ys), max(xs), max(ys)), id=f'zone-{rid}',
                    class_name='danger_zone', label=region.name + (' · 入侵报警' if warning else ''), confidence=1,
                    color='#dc2626' if warning else '#eab308', level='warning' if warning else 'info'))
            for tid, box, score in people:
                warning = tid in intruders
                annotations.append(Annotation(id=f'{frame_id}-{tid}', coordinates=box, target_id=str(tid),
                    class_name='intrusion_person' if warning else 'danger_person', label='危险区入侵' if warning else '人员',
                    confidence=score, color='#dc2626' if warning else '#379575', level='warning' if warning else 'normal'))
            for rid, tid in events:
                session.total += 1
                alarms.append(AlarmRecord(id=str(session.total), kind='intrusion', event_id=session.total,
                    region_name=regions[rid].name, region_id=rid, target_id=str(tid),
                    timestamp_ms=timestamp_ms, first_detected_ms=session.manager.states[(rid, tid)]['since']*1000,
                    task_id=task_id, camera_id=camera_id, increment_id=INCREMENT_ID, frame_id=frame_id))
            session.last_frame, session.last_time = frame_id, now
            return IncrementOutput(task_id=task_id, camera_id=camera_id, increment_id=INCREMENT_ID,
                frame_id=frame_id, timestamp_ms=timestamp_ms, annotations=annotations, alarms=alarms,
                statistics=[Metric(key='person', name='当前人数', value=len(people), unit='人'),
                    Metric(key='intrusion_person', name='危险区入侵人数', value=len(intruders), unit='人'),
                    Metric(key='intrusion_alarm_events', name='累计入侵报警', value=session.total, unit='次', scope='task_total')])

    def finish_session(self, session, timestamp_ms, reason):
        with session.lock:
            session.closed = True
            session.manager.states.clear()
            return {'intrusion_alarm_events': session.total}
