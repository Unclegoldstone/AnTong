"""增量 1。先在输入源 ROI 检出人员，再按人裁剪并在一个采样窗口内确认装备。"""
from copy import deepcopy
from functools import lru_cache
import math
from pathlib import Path
from threading import Lock

import yaml

from common.schemas import Annotation, IncrementOutput, Metric, Settings
from common.roi import crop_roi, map_annotations
from .capture import PredictionTrace
from .inspection import Observation
from .schedule import SnapshotSession
from .visibility import blocked_slots

ROOT = Path(__file__).resolve().parent
INCREMENT_ID = 'increment_001_ppe'
PPE = {
    'Hardhat': ('helmet', True),
    'NO-Hardhat': ('helmet', False),
    'Safety Vest': ('vest', True),
    'NO-Safety Vest': ('vest', False),
}
METRICS = dict(total_people='总人数', compliant='合规人数', improper_attire='违规人数',
               no_helmet='未戴安全帽', no_vest='未穿反光背心', both_missing='两项均未穿戴')


def expanded_crop(box, shape, padding):
    x1, y1, x2, y2 = box
    w, h = x2 - x1, y2 - y1
    return (max(0, int(x1-w*padding)), max(0, int(y1-h*padding)),
            min(shape[1], math.ceil(x2+w*padding)), min(shape[0], math.ceil(y2+h*padding)))


def owner_of(coords, people, slot='helmet'):
    """按头部、躯干位置选择唯一人员。两人都可能匹配时丢弃该证据。"""
    cx, cy = (coords[0]+coords[2])/2, (coords[1]+coords[3])/2
    candidates = []
    low, high, target = (-.15, .4, .12) if slot == 'helmet' else (.18, .82, .45)
    for i, (x1, y1, x2, y2) in enumerate(people):
        rx, ry = (cx-x1)/max(1, x2-x1), (cy-y1)/max(1, y2-y1)
        if -.1 <= rx <= 1.1 and low <= ry <= high:
            candidates.append(((rx-.5)**2+(ry-target)**2, i))
    candidates.sort()
    if not candidates or (len(candidates) > 1 and candidates[1][0]-candidates[0][0] < .04):
        return None
    return candidates[0][1]


def decide(evidence, blocked):
    if blocked or len(evidence) != 1:
        return None, 0.
    return next(iter(evidence.items()))


def build_output(observations, decisions, shape, **metadata):
    """同一人在末帧只计一次，两项缺失分别进入明细。"""
    height, width = shape[:2]
    counts = dict.fromkeys(METRICS, 0)
    counts['total_people'] = len(observations)
    annotations = []
    for item, decision in zip(observations, decisions, strict=True):
        helmet, vest = decision.helmet, decision.vest
        coords = tuple(max(0., min(1., x/size)) for x, size in zip(item.box, (width, height, width, height)))
        # 仅明确缺失才判违规。证据不足按合规统计，保留各部位的实际判定。
        if helmet is not False and vest is not False:
            counts['compliant'] += 1
            annotations.append(Annotation(id=f"f{metadata['frame_id']}-ppe-{decision.track_id}", coordinates=coords,
                label='', class_name='compliant_attire', level='normal', color='#16a34a',
                confidence=min(decision.helmet_conf, decision.vest_conf), attributes={'helmet': helmet, 'vest': vest}))
            continue
        counts['improper_attire'] += 1
        counts['no_helmet'] += helmet is False
        counts['no_vest'] += vest is False
        counts['both_missing'] += helmet is False and vest is False
        reasons, support = [], []
        if helmet is False:
            reasons.append('未戴安全帽')
            support.append(decision.helmet_conf)
        if vest is False:
            reasons.append('未穿反光背心')
            support.append(decision.vest_conf)
        annotations.append(Annotation(id=f"f{metadata['frame_id']}-ppe-{decision.track_id}", coordinates=coords,
            target_id=str(decision.track_id), label='、'.join(reasons), class_name='improper_attire',
            level='warning', confidence=min(support), attributes={'helmet': helmet, 'vest': vest}))
    return IncrementOutput(**metadata, sampled=True, sample_timestamp_ms=metadata['timestamp_ms'],
        statistics=[Metric(key=k, name=name, value=counts[k], unit='人') for k, name in METRICS.items()],
        annotations=annotations)


class PPEDetector:
    @staticmethod
    def _read_config(config_path):
        path = Path(config_path).resolve()
        config = yaml.safe_load(path.read_text(encoding='utf-8'))
        return config, path.parent/config['ppe_weights'], path.parent/config['person_weights']

    @staticmethod
    @lru_cache(maxsize=1)
    def _default_weights():
        # 注册表每帧检查可用性。只缓存配置中的路径，仍检查权重文件是否存在。
        _, ppe, person = PPEDetector._read_config(ROOT/'config.yaml')
        return ppe, person

    @classmethod
    def weights_available(cls):
        try:
            return all(path.is_file() for path in cls._default_weights())
        except (OSError, yaml.YAMLError, KeyError, TypeError):
            return False

    def __init__(self, config_path=ROOT/'config.yaml'):
        self.root = Path(config_path).resolve().parent
        self.config, self.weights, self.person_weights = self._read_config(config_path)
        for path in (self.weights, self.person_weights):
            if not path.is_file():
                raise FileNotFoundError(path)
        self._lock = Lock()
        self._model = self._person_model = self._vest = self.device = None
        self.load_count = 0

    def create_session(self, settings=None):
        settings = settings or Settings(incrementId=INCREMENT_ID)
        config = deepcopy(self.config)
        config['person_confidence'] = settings.personConfidence
        return SnapshotSession(config, settings)

    def _load(self):
        if self._model is not None:
            return
        import torch
        from ultralytics import YOLO
        requested = self.config.get('device', 'auto')
        self.device = (0 if torch.cuda.is_available() else 'cpu') if requested == 'auto' else requested
        person, ppe = YOLO(str(self.person_weights)), YOLO(str(self.weights))
        self.person_classes = [i for i, n in person.names.items() if n.lower() == 'person']
        self.ppe_classes = [i for i, n in ppe.names.items() if n in PPE]
        if not self.person_classes or set(PPE)-set(ppe.names.values()):
            raise ValueError('人员/安全帽/安全服模型类别不匹配')
        self._person_model, self._model = person, ppe
        self.load_count += 1

    def _review_vests(self, frame, people, blocked, evidence, trace=None):
        from .vest_review import VestReview, torso
        indices = [i for i, slots in enumerate(blocked) if 'vest' not in slots]
        if not indices:
            return
        if self._vest is None:
            self._vest = VestReview(self.root/self.config['vest_review_weights'], self.device)
        size = self.config['batch_size']
        for start in range(0, len(indices), size):
            batch = indices[start:start+size]
            margins = self._vest.scores([torso(frame, people[i])[0] for i in batch])
            for i, margin in zip(batch, margins, strict=True):
                if trace is not None:
                    trace.vest_scores[i] = margin
                    trace.vest_threshold = self._vest.threshold
                votes = evidence[i]['vest']
                if not math.isfinite(margin):
                    blocked[i].add('vest')
                elif margin >= self._vest.threshold:
                    # 仅作为强正证据，线性分类器的原始分数不是概率。
                    votes[True] = 1.
                    votes.pop(False, None)
                elif False in votes and margin > self.config['vest_negative_margin']:
                    blocked[i].add('vest')

    def _observe(self, frame, config, threshold, review, trace=None):
        self._load()
        options = dict(device=self.device, save=False, verbose=False)
        result = self._person_model.predict(frame, classes=self.person_classes, conf=config['person_confidence'],
                                            imgsz=config['person_image_size'], **options)[0]
        people = result.boxes.xyxy.cpu().tolist()
        if trace is not None:
            trace.person_boxes = result.boxes
        evidence = [{'helmet': {}, 'vest': {}} for _ in people]
        blocked, metadata = [], []
        height, width = frame.shape[:2]
        for i, box in enumerate(people):
            x, y, r, b = box
            if b-y < config['min_person_height'] or min(x, y, width-r, height-b) <= 2:
                blocked.append({'helmet', 'vest'})
                continue
            slots = blocked_slots(people, i, config['max_part_overlap'])
            if trace is not None:
                trace.occluded[i] = sorted(slots)
            blocked.append(slots)
            if len(slots) < 2:
                metadata.append((i, *expanded_crop(box, frame.shape, config['padding'])))
        size = config['batch_size']
        for offset in range(0, len(metadata), size):
            batch = metadata[offset:offset+size]
            crops = [frame[y:b, x:r].copy() for _, x, y, r, b in batch]
            predictions = self._model.predict(crops, classes=self.ppe_classes, conf=threshold,
                                              imgsz=config['ppe_image_size'], **options)
            for prediction, (i, dx, dy, _, _) in zip(predictions, batch, strict=True):
                boxes = prediction.boxes
                for box, cls, conf in zip(boxes.xyxy.cpu().tolist(), boxes.cls.cpu().tolist(), boxes.conf.cpu().tolist()):
                    name = prediction.names[int(cls)]
                    if name not in PPE:
                        continue
                    slot, state = PPE[name]
                    coords = [box[0]+dx, box[1]+dy, box[2]+dx, box[3]+dy]
                    eligible = slot not in blocked[i] and owner_of(coords, people, slot) == i
                    if trace is not None:
                        trace.candidates.append((i, coords, name, slot, state, conf, eligible))
                    if not eligible:
                        continue
                    votes = evidence[i][slot]
                    votes[state] = max(votes.get(state, 0.), float(conf))
        if review:
            self._review_vests(frame, people, blocked, evidence, trace)
        observations = []
        for box, seen, slots in zip(people, evidence, blocked):
            slots.update(slot for slot, votes in seen.items() if len(votes) > 1)
            helmet, hc = decide(seen['helmet'], 'helmet' in slots)
            vest, vc = decide(seen['vest'], 'vest' in slots)
            observations.append(Observation(tuple(box), helmet, vest, hc, vc, 'helmet' in slots, 'vest' in slots))
        return observations

    def infer(self, frame, *, task_id, camera_id, frame_id, timestamp_ms, threshold=.25, roi=None, session=None):
        if frame is None or frame.ndim != 3 or frame.shape[2] != 3:
            raise ValueError('输入必须是BGR图像')
        session = session or self.create_session()
        with session.lock:
            session.capture_prediction = session.capture_error = None
            sample, status = session.advance(frame_id, timestamp_ms)
            metadata = dict(task_id=task_id, camera_id=camera_id, increment_id=INCREMENT_ID,
                            frame_id=frame_id, timestamp_ms=timestamp_ms, inspection=session.progress(status))
            if sample:
                cropped, bounds = crop_roi(frame, roi)
                review = session.review == 'review' or (session.review == 'auto' and session.source_matches)
                trace = PredictionTrace() if session.capture_enabled else None
                with self._lock:
                    observations = self._observe(cropped, session.config, threshold, review, trace)
                decisions = session.inspection.update(timestamp_ms, observations)
                if trace is not None:
                    progress = dict(metadata['inspection'], slot=session.slot, window_ms=session.window,
                                    step_ms=session.step, window_start_ms=float(session.start),
                                    next_ms=float(session.start + session.period))
                    prediction = dict(width=int(frame.shape[1]), height=int(frame.shape[0]),
                                      roi_px=list(map(int, bounds)), inspection=progress)
                    try:
                        prediction.update(trace.prediction(session, self, threshold, review, observations, decisions, bounds))
                    except Exception as exc:
                        # 仍可留存原图。null 区别于模型实际返回无人时的空列表。
                        session.capture_error = f'模型预标注生成失败（{type(exc).__name__}），请手动标注该帧'
                        prediction.update(people=None, prediction_error=session.capture_error)
                    session.capture_prediction = prediction
                if session.done:
                    session.inspection = None
                if status == 'completed':
                    output = build_output(observations, decisions, cropped.shape, **metadata)
                    session.last_snapshot = map_annotations(output, bounds, frame.shape)
                    return session.last_snapshot
            previous = session.last_snapshot
            if previous is None:
                return IncrementOutput(**metadata, sampled=False, statistics=[], annotations=[])
            # 缓存统计及采样时刻，绝不把上轮坐标贴在当前画面上。
            return previous.model_copy(update={**metadata, 'sampled': False, 'annotations': []}, deep=True)

    def finish_session(self, session, timestamp_ms, reason):
        with session.lock:
            session.closed = True
            session.inspection = session.last_snapshot = None
            session.capture_prediction = session.capture_error = None
            return {}
