"""Spatial association and video-time confirmation; no inference dependencies."""
from collections import deque
from dataclasses import dataclass, field
from math import hypot

RULES = {"fire": (2.0, 0.40), "smoke": (3.0, 0.70)}
FIRE_FAST_CONFIDENCE = 0.50
INTERVAL = 0.2
MISS_GRACE = 1.0
END_AFTER = 5.0
CANDIDATE_TIMEOUT = 2.0


def proximity(a, b):
    """Loose overlap/center association, normalized by object size."""
    aw, ah = max(a[2]-a[0], 1), max(a[3]-a[1], 1)
    bw, bh = max(b[2]-b[0], 1), max(b[3]-b[1], 1)
    ix = max(0, min(a[2], b[2])-max(a[0], b[0]))
    iy = max(0, min(a[3], b[3])-max(a[1], b[1]))
    overlap = ix*iy / min(aw*ah, bw*bh)
    dx = (a[0]+a[2]-b[0]-b[2])/2
    dy = (a[1]+a[3]-b[1]-b[3])/2
    distance = hypot(dx/max(aw, bw), dy/max(ah, bh))
    return max(overlap, 1-distance) if overlap >= 0.1 or distance <= 0.65 else -1


@dataclass
class Event:
    id: int
    first: float
    last: float
    boxes: dict = field(default_factory=dict)
    confidences: dict = field(default_factory=dict)
    history: dict = field(default_factory=lambda: {k: deque() for k in RULES})
    class_first: dict = field(default_factory=dict)
    confirmed: set = field(default_factory=set)
    alarm_time: float = None
    hits: set = field(default_factory=set)

    def state(self, now):
        if self.alarm_time is None:
            return "SUSPECTED"
        return "ALARM" if now-self.last < MISS_GRACE else "TEMPORARILY LOST"

    def ratio(self, kind):
        h = self.history[kind]
        return sum(hit for _, hit in h)/len(h) if h else 0.0


class AlarmManager:
    def __init__(self, interval=INTERVAL):
        self.events = []
        self.next_id = 1
        self.total_alarms = 0
        self.interval = interval

    def update(self, now, detections):
        """Called once per sampled frame, including frames with no detections.

        detections: iterable of (canonical class name, xyxy box, confidence).
        Returns lifecycle messages; an event emits ALARM only once.
        """
        messages = []
        for event in list(self.events):
            timeout = END_AFTER if event.alarm_time is not None else CANDIDATE_TIMEOUT
            if now-event.last >= timeout:
                self.events.remove(event)
                messages.append(("ENDED" if event.alarm_time is not None else "DISMISSED", event))
            event.hits.clear()

        for kind, box, confidence in sorted(detections, key=lambda d: -d[2]):
            if kind not in RULES:
                continue
            candidates = []
            for event in self.events:
                # One class observation per region per sampled frame.
                if kind in event.hits:
                    continue
                score = max((proximity(box, old) for old, _ in event.boxes.values()), default=-1)
                if score >= 0:
                    candidates.append((score, event.id, event))
            if candidates:
                event = max(candidates, key=lambda c: (c[0], -c[1]))[2]
            else:
                event = Event(self.next_id, now, now)
                self.next_id += 1
                self.events.append(event)
            event.boxes[kind] = (tuple(box), now)
            event.confidences[kind] = float(confidence)
            event.class_first.setdefault(kind, now)
            event.last = now
            event.hits.add(kind)

        for event in self.events:
            if "fire" in event.hits and event.confidences["fire"] >= FIRE_FAST_CONFIDENCE:
                event.confirmed.add("fire")
            for kind, (window, threshold) in RULES.items():
                history = event.history[kind]
                history.append((now, kind in event.hits))
                while history and history[0][0] <= now-window+1e-7:
                    history.popleft()
                enough_time = kind in event.class_first and now-event.class_first[kind] >= window-1e-7
                enough_samples = len(history) >= max(1, int(window/self.interval))
                if enough_time and enough_samples and event.ratio(kind) >= threshold:
                    event.confirmed.add(kind)
            if event.confirmed and event.alarm_time is None:
                event.alarm_time = now
                self.total_alarms += 1
                messages.append(("ALARM", event))
        return messages
