"""现场版区间计时、稳健实时估速和短时补框。"""
from collections import deque

import numpy as np


class Passage:
    """Time crossings between interior lines using observations from one track."""

    def __init__(self, length):
        self.near = .05 * length
        self.far = .75 * length
        self.samples = deque(maxlen=3)
        self.previous = None
        self.entry = None
        self.average = None
        self.elapsed = None

    def update(self, timestamp, y):
        self.samples.append((timestamp, y))
        if self.average is not None:
            return
        if len(self.samples) == 1:
            self.previous = (timestamp, y)
        if len(self.samples) < 3:
            return
        # Timestamp the median at the middle observation, not the latest one.
        current = self.samples[1][0], sorted(pos for _, pos in self.samples)[1]
        self.cross(self.previous, current)
        self.previous = current
        if self.entry is not None and self.average is None:
            a, b, c = self.samples
            step1 = (b[1] - a[1]) / (b[0] - a[0])
            step2 = (c[1] - b[1]) / (c[0] - b[0])
            if step1 * step2 > 0 and .5 <= step2 / step1 <= 2:
                # A fast vehicle may leave the zone by the next frame.
                finish = self.near if self.entry[0] == self.far else self.far
                if (b[1] - finish) * (c[1] - finish) <= 0:
                    self.cross(current, c)

    def cross(self, previous, current):
        t0, y0 = previous
        t1, y1 = current
        if y1 == y0:
            return
        start, finish = (self.near, self.far) if y1 > y0 else (self.far, self.near)
        for line in (start, finish):
            fraction = (line - y0) / (y1 - y0)
            if not 0 < fraction <= 1:
                continue
            crossing = t0 + fraction * (t1 - t0)
            if line == start:
                self.entry = (line, crossing)
            elif self.entry is not None and self.entry[0] == start:
                self.elapsed = crossing - self.entry[1]
                self.average = 3.6 * (self.far - self.near) / self.elapsed
            else:
                self.entry = None


class SpeedEstimator:
    """One track, in metres along the calibrated road. Use real observations only."""

    def __init__(self, length, fps):
        self.length = length
        self.fps = fps
        self.history = deque()
        self.passage = Passage(length)
        self.last_seen = None
        self.last_speed = None
        self.max_gap = max(.65, 1.5 / fps)

    def update(self, timestamp, y):
        if self.last_seen is not None and timestamp - self.last_seen > self.max_gap:
            self.history.clear()
            self.last_speed = None
            # Never interpolate a crossing across a long detection gap.
            self.passage.samples.clear()
            self.passage.previous = None
        self.last_seen = timestamp
        self.passage.update(timestamp, y)
        self.history.append((timestamp, y))
        distance = min(1., max(0., y / self.length))
        window = max(1.0 + 1.5 * distance ** 2, 3.0 / self.fps)
        while self.history and timestamp - self.history[0][0] > max(2.5, window) + 1e-8:
            self.history.popleft()
        samples = np.asarray(self.history)
        samples = samples[samples[:, 0] >= timestamp - window - 1e-8]
        minimum = .5 + .55 * distance
        span = timestamp - samples[0, 0]
        # Require coverage throughout the window, not two isolated bursts.
        if span < minimum or len(samples) < max(4, min(10, self.fps * minimum * .45)):
            return None
        if not np.any((samples[:, 0] > timestamp - .75 * span) &
                      (samples[:, 0] < timestamp - .25 * span)):
            return None

        # Median of slopes over separated pairs resists isolated box jumps.
        if len(samples) > 48:
            samples = samples[np.linspace(0, len(samples) - 1, 48, dtype=int)]
        times, positions = samples.T
        left, right = np.triu_indices(len(times), 1)
        dt = times[right] - times[left]
        valid = dt >= .35 * span
        slopes = (positions[right] - positions[left])[valid] / dt[valid]
        slope = float(np.median(slopes))
        residual = positions - slope * (times - timestamp)
        center = np.median(residual)
        mad = np.median(np.abs(residual - center))
        if abs(residual[-1] - center) > max(.25 + distance ** 2, 4.5 * mad):
            return None
        speed = abs(slope) * 3.6
        if self.last_speed is not None:
            previous_time, previous_speed = self.last_speed
            elapsed = timestamp - previous_time
            if elapsed <= self.max_gap:
                alpha = 1.0 - np.exp(-elapsed / .22)
                speed = previous_speed + alpha * (speed - previous_speed)
        self.last_speed = timestamp, speed
        return float(speed)


def box_iou(a, b):
    """Intersection over union in image coordinates; degenerate boxes return 0."""
    intersection = max(0., min(a[2], b[2]) - max(a[0], b[0])) * max(0., min(a[3], b[3]) - max(a[1], b[1]))
    area_a = max(0., a[2] - a[0]) * max(0., a[3] - a[1])
    area_b = max(0., b[2] - b[0]) * max(0., b[3] - b[1])
    union = area_a + area_b - intersection
    return intersection / union if union > 0 else 0.


class ShortGapBoxes:
    """Display-only constant-velocity predictions; timestamps are video seconds."""
    def __init__(self, duration=.2):
        self.duration = duration
        self.tracks = {}

    def observe(self, tid, timestamp, box, annotation):
        box = tuple(float(v) for v in box)
        previous = self.tracks.get(tid)
        velocity = (0., 0.)
        if previous is not None:
            old_time, old_box, _, _ = previous
            dt = timestamp - old_time
            if 0 < dt <= self.duration + 1e-9:
                velocity = ((box[0] + box[2] - old_box[0] - old_box[2]) / (2 * dt),
                            (box[1] + box[3] - old_box[1] - old_box[3]) / (2 * dt))
        self.tracks[tid] = (timestamp, box, velocity, annotation)

    def missing(self, timestamp, seen):
        predictions = []
        for tid, (last_time, box, velocity, annotation) in list(self.tracks.items()):
            age = timestamp - last_time
            if age > self.duration + 1e-9:
                del self.tracks[tid]
                continue
            if tid in seen or age <= 0 or self.duration == 0:
                continue
            dx, dy = velocity[0] * age, velocity[1] * age
            predictions.append((tid, (box[0] + dx, box[1] + dy,
                                      box[2] + dx, box[3] + dy), annotation))
        return predictions
