"""四点道路标定和双向区间测速。模型共享，跟踪、计时和待确认照片按任务隔离。"""
from collections import deque
from dataclasses import dataclass, field
from math import isfinite
from pathlib import Path
from threading import Lock
from types import SimpleNamespace

import cv2
import numpy as np
from pydantic import PrivateAttr

from common.roi import crop_roi
from common.schemas import AlarmRecord, Annotation, IncrementOutput, Metric
from .speed import Passage, ShortGapBoxes, SpeedEstimator, box_iou

INCREMENT_ID = 'increment_004_vehicle_speed'
# 与现场版使用相同的 COCO 权重，复用已有文件，单独加载推理实例。
WEIGHTS = Path(__file__).resolve().parents[1] / 'increment_001_ppe/weights/yolo11s.pt'
GREEN, RED = '#25ed73', '#ff3333'


@dataclass
class Capture:
    jpeg: bytes
    timestamp_ms: float
    frame_id: int
    box: tuple
    score: float


@dataclass
class Observation:
    frame: np.ndarray
    timestamp_ms: float
    frame_id: int
    box: tuple
    score: float
    y: float

    def capture(self, encoded):
        # 一帧可能有多车过线，同一帧的原图只压缩一次。
        if self.frame_id not in encoded:
            ok, data = cv2.imencode('.jpg', self.frame, [cv2.IMWRITE_JPEG_QUALITY, 95])
            if not ok:
                raise ValueError('计时线抓拍编码失败')
            encoded[self.frame_id] = data.tobytes()
        return Capture(encoded[self.frame_id], self.timestamp_ms, self.frame_id, self.box, self.score)


@dataclass
class GateBuffer:
    # 过线确认使用三帧中值，可能比真实过线晚一帧。只短暂保留靠近计时线的原始观测。
    recent: deque = field(default_factory=lambda: deque(maxlen=3))
    entry: Capture | None = None

    def update(self, p, old_entry, now_ms, encoded):
        if p.entry != old_entry:
            self.entry = None
        if not p.entry:
            return {}
        first, start = p.entry
        last = p.far if first == p.near else p.near
        start *= 1000
        finish = start + p.elapsed * 1000 if p.elapsed is not None else now_ms
        # 仅选区间内的真实帧。数值容差用于恰落在蓝线上的投影点。
        valid = [r for r in self.recent if start - .01 <= r.timestamp_ms <= finish + .01]
        if self.entry is None:
            for r in valid:
                if abs(r.y-first) < abs(r.y-last) and r.timestamp_ms-start <= 650:
                    self.entry = r.capture(encoded)
                    break
        if p.average is None:
            return {}
        result = {'entry': self.entry} if self.entry else {}
        for r in reversed(valid):
            if abs(r.y-last) < abs(r.y-first) and finish-r.timestamp_ms <= 650:
                result['exit'] = r.capture(encoded)
                break
        return result


@dataclass(frozen=True)
class CompletedPassage:
    target_id: str
    direction: str
    speed_kmh: float
    limit_kmh: float
    distance_m: float
    elapsed_s: float
    entry_ms: float

    @property
    def overspeed(self):
        return self.speed_kmh > self.limit_kmh


class SpeedOutput(IncrementOutput):
    _passages: list[CompletedPassage] = PrivateAttr(default_factory=list)
    # 图片只交给本帧的本地证据存储，不进入 API、日志和视频标记。
    _captures: dict[str, dict[str, Capture]] = PrivateAttr(default_factory=dict)


def zone(key, points, color, label=''):
    xs, ys = zip(*points)
    return Annotation(id=key, type='polygon', points=points, label=label,
        class_name='speed_zone' if len(points) == 4 else 'speed_gate',
        coordinates=(min(xs), min(ys), max(xs), max(ys)), confidence=1, level='info', color=color)


def vehicle(tid, box, score, label, over):
    return Annotation(id=f'vehicle-{tid}', target_id=str(tid), coordinates=box, confidence=score,
        label=label, level='warning' if over else 'normal', color=RED if over else GREEN,
        class_name='overspeed_vehicle' if over else 'speed_vehicle')


def clip(box):
    return tuple(max(0., min(1., float(v))) for v in box)


class VehicleSpeedDetector:
    def __init__(self):
        self.model = None
        self.lock = Lock()

    def create_session(self, settings):
        from ultralytics.trackers.byte_tracker import BYTETracker
        road = settings.vehicleSpeed.model_copy(deep=True)
        if not road.points:
            raise ValueError('增量4需要先标定测速区')
        polygon = np.float32(road.points)
        world = np.float32([[0, 0], [road.width, 0], [road.width, road.length], [0, road.length]])
        matrix = cv2.getPerspectiveTransform(polygon, world)
        inverse = np.linalg.inv(matrix)
        shapes = [zone('speed-road', road.points, '#ffeb65', f'限速 {road.maxSpeed:g} km/h')]
        gates = Passage(road.length)
        for i, y in enumerate((gates.near, gates.far)):
            points = cv2.perspectiveTransform(np.float32([[[0, y], [road.width, y]]]), inverse)
            shapes.append(zone(f'gate-{i}', points[0].tolist(), '#2980ff'))
        return SimpleNamespace(road=road, polygon=polygon, matrix=matrix, shapes=shapes,
            roi=settings.roi, fps=settings.sampleFps, tracker=BYTETracker(SimpleNamespace(**settings.tracker.model_dump())),
            tracks={}, gaps=ShortGapBoxes(), captures={}, last_time=-1, last_frame=-1,
            count=0, total=0, closed=False, lock=Lock(), record=True)

    def predict(self, frame, session, threshold):
        with self.lock:
            if self.model is None:
                from ultralytics import YOLO
                self.model = YOLO(str(WEIGHTS))
            boxes = self.model.predict(frame, conf=threshold, imgsz=1280, classes=[2, 3, 5, 7],
                agnostic_nms=True, iou=.7, verbose=False, save=False)[0].boxes.cpu().numpy()
        return session.tracker.update(boxes, frame)

    def infer(self, frame, *, task_id, camera_id, frame_id, timestamp_ms, threshold=.1, session):
        with session.lock:
            now = timestamp_ms / 1000
            if session.closed or frame_id <= session.last_frame or not isfinite(now) or now < session.last_time:
                raise ValueError('会话已关闭或帧时间顺序无效')
            session.last_time, session.last_frame = now, frame_id
            output = SpeedOutput(task_id=task_id, camera_id=camera_id, increment_id=INCREMENT_ID,
                frame_id=frame_id, timestamp_ms=timestamp_ms, annotations=list(session.shapes), statistics=[])
            cropped, (left, top, _, _) = crop_roi(frame, session.roi)
            rows = self.predict(cropped, session, threshold)
            self._measure(frame, session, output, rows, left, top)
            return output

    def _measure(self, frame, s, out, rows, left, top):
        now, limit = out.timestamp_ms / 1000, s.road.maxSpeed
        h, w = frame.shape[:2]
        seen, boxes, encoded = set(), [], {}
        snapshot = None
        for tid, estimator in list(s.tracks.items()):
            if now - estimator.last_seen > max(1.5, estimator.max_gap):
                del s.tracks[tid]
                s.captures.pop(tid, None)
        for x1, y1, x2, y2, track_id, score, *_ in rows:
            box = clip(((left+x1)/w, (top+y1)/h, (left+x2)/w, (top+y2)/h))
            tid = int(track_id)
            seen.add(tid)
            foot = ((box[0]+box[2])/2, box[3])
            if cv2.pointPolygonTest(s.polygon, foot, False) < 0:
                s.gaps.tracks.pop(tid, None)
                s.tracks.pop(tid, None)
                s.captures.pop(tid, None)
                continue
            boxes.append(box)
            y = float(cv2.perspectiveTransform(np.float32([[foot]]), s.matrix)[0, 0, 1])
            if tid not in s.tracks:
                s.tracks[tid] = SpeedEstimator(s.road.length, s.fps)
            track = s.tracks[tid]
            p = track.passage
            pending = p.average is None
            entry = p.entry
            speed = track.update(now, y) if now != track.last_seen else None
            photos = {}
            if s.record and s.road.captureMode != 'none' and pending:
                if tid not in s.captures:
                    s.captures[tid] = GateBuffer()
                cache = s.captures[tid]
                while cache.recent and out.timestamp_ms - cache.recent[0].timestamp_ms > 1300:
                    cache.recent.popleft()
                # 原帧仅在计时线内侧的四分之一区间缓存，每帧所有目标共用一份。
                if (p.near - 1e-5 <= y <= p.far + 1e-5
                        and min(y-p.near, p.far-y) <= (p.far-p.near)/4):
                    if snapshot is None:
                        snapshot = frame.copy()
                    cache.recent.append(Observation(snapshot, out.timestamp_ms, out.frame_id, box, float(score), y))
                photos = cache.update(p, entry, out.timestamp_ms, encoded)
            avg = round(p.average, 2) if p.average is not None else None
            over = avg is not None and avg > limit
            label = '测速中' if speed is None else f'估速 {speed:.1f} km/h'
            if avg is not None:
                label = f'区间 {avg:.2f} km/h'
                if over:
                    label += f' · 超 {avg-limit:.2f} km/h'
                if pending:
                    s.count += 1
                    s.captures.pop(tid, None)
                    if s.record:
                        out._passages.append(CompletedPassage(str(tid),
                            'near_to_far' if p.entry[0] == p.near else 'far_to_near',
                            avg, limit, p.far-p.near, p.elapsed, p.entry[1]*1000))
                        if photos and (over or s.road.captureMode == 'all'):
                            out._captures[str(tid)] = photos
                    if over:
                        s.total += 1
                        out.alarms.append(AlarmRecord(id=f'{out.task_id}-speed-{s.total}', kind='overspeed',
                            event_id=s.total, target_id=str(tid), frame_id=out.frame_id, task_id=out.task_id,
                            camera_id=out.camera_id, increment_id=INCREMENT_ID, timestamp_ms=out.timestamp_ms,
                            first_detected_ms=p.entry[1]*1000, section_speed_kmh=avg, speed_limit_kmh=limit,
                            excess_kmh=round(avg-limit, 2), section_distance_m=p.far-p.near, section_time_s=p.elapsed))
            mark = vehicle(tid, box, score, label, over)
            out.annotations.append(mark)
            s.gaps.observe(tid, now, box, mark)
        count = len(boxes)
        for tid, box, mark in s.gaps.missing(now, seen):
            box = clip(box)
            if cv2.pointPolygonTest(s.polygon, ((box[0]+box[2])/2, box[3]), False) < 0:
                continue
            if any(box_iou(box, other) >= .5 for other in boxes):
                continue
            boxes.append(box)
            out.annotations.append(mark.model_copy(update={'coordinates':box}))
        out.statistics = [
            Metric(key='speed_vehicle', name='当前测速区车辆', value=count, unit='辆'),
            Metric(key='section_passages', name='完成区间测速', value=s.count, unit='辆', scope='task_total'),
            Metric(key='overspeed_alarm_events', name='累计超速车辆', value=s.total, unit='辆', scope='task_total')]

    def finish_session(self, session, timestamp_ms, reason):
        with session.lock:
            session.closed = True
            session.tracks.clear()
            session.captures.clear()
            session.gaps.tracks.clear()
            return {'overspeed_alarm_events':session.total, 'section_passages':session.count}
