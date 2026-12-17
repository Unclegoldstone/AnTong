"""按输入时钟划分采样窗口。只缓存最近一次完成的统计，不持有原始视频帧。"""
import math
from threading import RLock

from .inspection import Inspection


class SnapshotSession:
    def __init__(self, config, settings):
        self.config = config
        self.lock = RLock()
        self.closed = False
        self.last_frame, self.last_time = -1, -1.
        self.period = settings.inspectionInterval * 1000.
        self.window = settings.inspectionWindow * 1000.
        self.expected = settings.inspectionSamples
        self.step = self.window / self.expected
        self.review = settings.vestReview
        self.source_matches = False
        # 任务运行层按输入源设置开关。每次调用只允许取走本帧真实推理的结果。
        self.capture_enabled = False
        self.capture_prediction = None
        self.capture_error = None
        self.anchor = self.start = None
        self.last_snapshot = None
        self.inspection = None
        self.done = False
        self.collected = 0
        self.slot = -1

    def advance(self, frame_id, now):
        """每个时间段最多采用一张真实帧。掉帧时不重复补票，下一轮仍对齐原始时钟。"""
        if self.closed:
            raise ValueError('着装检测会话已结束')
        if frame_id <= self.last_frame or not math.isfinite(now) or now < self.last_time:
            raise ValueError('帧顺序或时间戳无效')
        self.last_frame, self.last_time = frame_id, now
        if self.anchor is None:
            self.anchor = now
        index = math.floor((now - self.anchor + 1e-5) / self.period)
        start = self.anchor + index * self.period
        if self.start != start:
            self.start = start
            self.done, self.slot, self.collected = False, -1, 0
            self.inspection = None
        if self.done:
            return False, 'waiting'
        slot = math.floor((now - start + 1e-5) / self.step)
        if slot >= self.expected:
            self.done, self.inspection = True, None
            return False, 'incomplete'
        if slot <= self.slot:
            return False, 'collecting'
        if self.inspection is None:
            self.inspection = Inspection(min_votes=self.config['min_votes'], ratio=self.config['vote_ratio'],
                                         strong_conflict=self.config['strong_conflict'], interval_ms=self.step)
        self.slot = slot
        self.collected += 1
        self.done = slot == self.expected - 1
        if self.done:
            return True, 'completed' if self.collected >= self.inspection.min_votes else 'incomplete'
        return True, 'collecting'

    def progress(self, status):
        return dict(status=status, collected=self.collected, expected=self.expected,
                    window_start_ms=self.start, next_ms=self.start + self.period)
