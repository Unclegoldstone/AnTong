"""共享火烟模型；输入源各自持有时间确认与空间事件状态。"""
from pathlib import Path
from threading import Lock, RLock
from types import SimpleNamespace
import math
import yaml
from common.schemas import Annotation, IncrementOutput, Metric, FireSmokeSettings, AlarmRecord
from .temporal_alarm import AlarmManager

ROOT = Path(__file__).resolve().parent
INCREMENT_ID = 'increment_002_fire_smoke'
LABELS = {'fire': '明火', 'smoke': '烟雾'}
STATES = {'ALARM': '已告警', 'SUSPECTED': '疑似', 'TEMPORARILY LOST': '暂未检出'}


class FireSmokeDetector:
    def __init__(self, config_path=ROOT / 'config.yaml'):
        self.config = yaml.safe_load(Path(config_path).read_text(encoding='utf-8'))
        self.weights = Path(config_path).resolve().parent / self.config['weights']
        if not self.weights.is_file():
            raise FileNotFoundError(self.weights)
        self._model = None
        self._lock = Lock()
        self.load_count = 0

    def create_session(self, settings=None):
        config = settings.fireSmoke.model_copy(deep=True) if settings else FireSmokeSettings(**self.config['temporal'])
        manager = AlarmManager(config.interval, {'fire': (config.fire_window, config.fire_ratio),
                                               'smoke': (config.smoke_window, config.smoke_ratio)}, config.end_after, config.fire_fast_confidence)
        return SimpleNamespace(config=config, manager=manager, next_sample=0., last_sample=None,
                               last_time=-1., last_frame=-1, closed=False, lock=RLock())

    def _load(self):
        if self._model is not None:
            return
        import torch
        from ultralytics import YOLO
        model = YOLO(str(self.weights))
        aliases = {'fire': 'fire', 'flame': 'fire', 'flames': 'fire', '明火': 'fire', '火焰': 'fire', 'smoke': 'smoke', '烟雾': 'smoke'}
        mapping = {int(i): aliases[str(name).strip().lower()] for i, name in model.names.items() if str(name).strip().lower() in aliases}
        if set(mapping.values()) != {'fire', 'smoke'}:
            raise ValueError(f'火烟模型类别不匹配：{model.names}')
        self.device = 0 if torch.cuda.is_available() else 'cpu'
        self.mapping, self._model = mapping, model
        self.load_count += 1

    def infer(self, frame, *, task_id, camera_id, frame_id, timestamp_ms, threshold=.25, roi=None, session=None):
        if session is None:
            raise ValueError('火烟增量必须提供独立会话')
        h, w = frame.shape[:2]
        now = timestamp_ms / 1000
        with session.lock:
            if session.closed or frame_id <= session.last_frame or now < session.last_time or not math.isfinite(now):
                raise ValueError('会话已关闭或帧时间顺序无效')
            alarms = []
            sampled = now + 1e-7 >= session.next_sample
            if sampled:
                with self._lock:
                    self._load()
                    result = self._model.predict(frame, device=self.device, imgsz=self.config['image_size'],
                        conf=min(threshold, session.config.smoke_confidence), quantize=16 if self.device != 'cpu' else 32, save=False, verbose=False)[0]
                    rows = result.boxes.data.detach().cpu().tolist() if result.boxes is not None else []
                detections = []
                for x1, y1, x2, y2, conf, cls, *_ in rows:
                    if int(cls) not in self.mapping:
                        continue
                    kind = self.mapping[int(cls)]
                    cutoff = threshold if kind == 'fire' else session.config.smoke_confidence
                    if conf < cutoff:
                        continue
                    cx, cy = (x1+x2)/(2*w), (y1+y2)/(2*h)
                    if roi and not (roi[0] <= cx <= roi[2] and roi[1] <= cy <= roi[3]):
                        continue
                    detections.append((self.mapping[int(cls)], (x1,y1,x2,y2), conf))
                # 摄像头低帧率时按实际采样间隔计算最少样本，避免永远无法确认。
                if session.last_sample is not None:
                    session.manager.interval = max(session.config.interval, now-session.last_sample)
                session.manager.update(now, detections)
                alarms = [AlarmRecord(id=f'{event.id}-{kind}', kind=kind, event_id=event.id,
                    occurrence=event.confirmation_counts[kind],
                    timestamp_ms=confirmed*1000, first_detected_ms=event.class_first[kind]*1000,
                    task_id=task_id, camera_id=camera_id, frame_id=frame_id)
                    for event, kind, confirmed in session.manager.new_confirmations]
                session.last_sample = now
                session.next_sample = (math.floor((now+1e-7)/session.config.interval)+1)*session.config.interval
            session.last_time, session.last_frame = now, frame_id
            annotations, counts = [], {'fire': 0, 'smoke': 0}
            for event in session.manager.events:
                for kind, (box, seen) in event.boxes.items():
                    if now-seen > 2:
                        continue
                    counts[kind] += 1
                    coords = tuple(max(0., min(1., v/(w if i%2==0 else h))) for i,v in enumerate(box))
                    state = 'SUSPECTED' if kind not in event.confirmed else ('ALARM' if now-seen < 1 else 'TEMPORARILY LOST')
                    annotations.append(Annotation(id=f'{frame_id}-{event.id}-{kind}', target_id=str(event.id),
                        coordinates=coords, label=f'{LABELS[kind]} #{event.id} · {STATES[state]} · 命中率 {event.ratio(kind):.0%} · 置信度',
                        class_name=kind, confidence=event.confidences.get(kind, 0.),
                        color='#ff0000' if kind == 'fire' else ('#ffff00' if kind in event.confirmed else '#c8c8c8'),
                        level='warning' if kind in event.confirmed else 'info'))
            metrics = [Metric(key=k, name=f'{LABELS[k]}区域', value=counts[k], unit='处') for k in LABELS]
            metrics.extend(Metric(key=f'{k}_alarm_events', name=f'累计{LABELS[k]}告警', value=session.manager.class_alarms[k], unit='次', scope='task_total') for k in LABELS)
            metrics.append(Metric(key='alarm_events', name='合并区域累计告警', value=session.manager.total_alarms, unit='次', scope='task_total', display=False))
            return IncrementOutput(task_id=task_id,camera_id=camera_id,increment_id=INCREMENT_ID,
                frame_id=frame_id,timestamp_ms=timestamp_ms,statistics=metrics,annotations=annotations,alarms=alarms,
                sampled=sampled, sample_timestamp_ms=session.last_sample * 1000 if session.last_sample is not None else None)

    def finish_session(self, session, timestamp_ms, reason):
        with session.lock:
            session.closed = True
            session.manager.events.clear()
            return {'alarm_events': session.manager.total_alarms}
