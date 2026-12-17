"""单轮着装检测中的人员关联与分部位投票。每个采样窗口使用独立实例。"""
from dataclasses import dataclass, field
import math


Box = tuple[float, float, float, float]


@dataclass(frozen=True)
class Observation:
    """像素 xyxy 框及本帧证据。None 表示未检出，blocked 表示本部位不可判。"""
    box: Box
    helmet: bool | None = None
    vest: bool | None = None
    helmet_conf: float = 0.
    vest_conf: float = 0.
    blocked_helmet: bool = False
    blocked_vest: bool = False


@dataclass(frozen=True)
class Decision:
    track_id: int
    helmet: bool | None
    vest: bool | None
    helmet_votes: int
    vest_votes: int
    helmet_no: int
    vest_no: int
    helmet_conf: float
    vest_conf: float


@dataclass
class _Votes:
    total: int = 0
    no: int = 0
    yes_sum: float = 0.
    no_sum: float = 0.
    max_yes: float = 0.
    max_no: float = 0.
    latest: bool | None = None

    def add(self, value, conf, blocked, policy):
        # 遮挡、小框和截断不得累积证据或套用旧结论。一般漏检只跳过当前票。
        if blocked:
            return None, 0.
        if value is not None:
            self.latest = bool(value)
            self.total += 1
            if value:
                self.yes_sum += conf
                self.max_yes = max(self.max_yes, conf)
            else:
                self.no += 1
                self.no_sum += conf
                self.max_no = max(self.max_no, conf)

        if self.total >= policy.min_votes:
            yes = self.total - self.no
            if (self.latest is False and self.no / self.total >= policy.ratio
                    and self.max_yes < policy.strong_conflict):
                return False, self.no_sum / self.no
            if (self.latest is True and yes / self.total >= policy.ratio
                    and self.max_no < policy.strong_conflict):
                return True, self.yes_sum / yes
        return None, 0.


@dataclass
class _Track:
    number: int
    box: Box
    vx: float = 0.
    vy: float = 0.
    helmet: _Votes = field(default_factory=_Votes)
    vest: _Votes = field(default_factory=_Votes)

    def predict(self, dt):
        l, t, r, b = self.box
        dx, dy = self.vx * dt, self.vy * dt
        return l + dx, t + dy, r + dx, b + dy

    def move(self, box, dt):
        l, t, r, b = self.box
        x, y, u, v = box
        self.vx = (x + u - l - r) / (2 * dt)
        self.vy = (y + v - t - b) / (2 * dt)
        self.box = box


def _iou(a, b):
    l, t, r, bottom = a
    x, y, u, v = b
    area = max(0., min(r, u)-max(l, x)) * max(0., min(bottom, v)-max(t, y))
    return area / ((r-l)*(bottom-t) + (u-x)*(v-y) - area)


def _unique(scores):
    """候选须有足够重叠且明显优于次选。返回唯一匹配索引或 None。"""
    best, runner_up, index = 0., 0., None
    for i, score in enumerate(scores):
        if score > best:
            runner_up, best, index = best, score, i
        elif score > runner_up:
            runner_up = score
    if best >= .30 and best - runner_up >= .12:
        return index
    return None


def _match(tracks, boxes, dt):
    """同时核对上一帧位置和按实际采样间隔外推的位置，拒绝多对一或一对多的模糊交接。"""
    if not tracks or not boxes:
        return {}
    scores = []
    for track in tracks:
        predicted = track.predict(dt)
        scores.append([.4 * _iou(track.box, box) + .6 * _iou(predicted, box) for box in boxes])
    forward = [_unique(row) for row in scores]
    backward = [_unique(col) for col in zip(*scores)]
    return {i: tracks[j] for i, j in enumerate(backward) if j is not None and forward[j] == i}


class Inspection:
    """仅保留相邻采样中互为唯一最佳匹配的轨迹，失配后不跨人续票。"""
    def __init__(self, min_votes=8, ratio=.90, strong_conflict=.75, interval_ms=200.):
        if (min_votes < 1 or not .5 < ratio <= 1 or not 0 < strong_conflict <= 1
                or not math.isfinite(interval_ms) or interval_ms <= 0):
            raise ValueError("请检查有效票数、比例、冲突阈值和采样间隔")
        self.min_votes = min_votes
        self.ratio = ratio
        self.strong_conflict = strong_conflict
        self.interval_ms = interval_ms
        self._last_ms = None
        self._tracks = []
        self._next_id = 1

    def update(self, timestamp_ms: float, observations: list[Observation]) -> list[Decision]:
        """只返回当前帧的人，顺序与传入的观测一致。汇报时使用窗口末次返回值。"""
        if not math.isfinite(timestamp_ms) or (self._last_ms is not None and timestamp_ms <= self._last_ms):
            raise ValueError("着装检测的采样时间必须严格递增")
        boxes = [tuple(map(float, item.box)) for item in observations]
        for (l, t, r, b), item in zip(boxes, observations):
            if not (all(map(math.isfinite, (l, t, r, b))) and r > l and b > t
                    and 0 <= item.helmet_conf <= 1 and 0 <= item.vest_conf <= 1):
                raise ValueError("人员框或穿戴证据分数无效")
        dt = timestamp_ms - self._last_ms if self._last_ms is not None else 0.
        matched = _match(self._tracks, boxes, dt) if dt <= 2.5 * self.interval_ms else {}
        tracks, decisions = [], []
        for i, (box, item) in enumerate(zip(boxes, observations)):
            track = matched.get(i)
            if track is None:
                track = _Track(self._next_id, box)
                self._next_id += 1
            else:
                track.move(box, dt)
            tracks.append(track)
            h, hc = track.helmet.add(item.helmet, item.helmet_conf, item.blocked_helmet, self)
            v, vc = track.vest.add(item.vest, item.vest_conf, item.blocked_vest, self)
            decisions.append(Decision(track.number, h, v, track.helmet.total, track.vest.total,
                                      track.helmet.no, track.vest.no, hc, vc))
        self._last_ms, self._tracks = timestamp_ms, tracks
        return decisions
