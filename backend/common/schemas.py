"""核心业务输出仅两项：statistics（统计量）和 annotations（视频标记）。"""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator, SecretStr


class Metric(BaseModel):
    key: str
    name: str
    value: int
    unit: str = "个"
    scope: Literal["current_frame", "task_total", "cycle_total", "segment_total"] = "current_frame"
    display: bool = True  # 简洁面板只显示主要计数，其余计数仍保留在标准输出中。


class Annotation(BaseModel):
    type: Literal["bbox", "polygon"] = "bbox"
    points: list[tuple[float, float]] | None = None
    id: str
    coordinates: tuple[float, float, float, float]
    label: str
    class_name: str
    confidence: float = Field(ge=0, le=1)
    level: Literal["normal", "warning", "info"]
    # ID 只在同一任务的连续跟踪内有效，不代表跨摄像头真实身份。
    color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    target_id: str | None = None
    attributes: dict[str, bool | None] = Field(default_factory=dict)


class AlarmRecord(BaseModel):
    """单次类别确认记录；时间轴与来源信息由运行层补齐。"""
    id: str
    kind: Literal["fire", "smoke", "intrusion", "overspeed"]
    section_speed_kmh: float | None = None
    speed_limit_kmh: float | None = None
    excess_kmh: float | None = None
    section_distance_m: float | None = None
    section_time_s: float | None = None
    region_id: int | None = None
    region_name: str | None = None
    target_id: str | None = None
    event_id: int
    occurrence: int = 1
    timestamp_ms: float
    first_detected_ms: float
    task_id: str = ""
    camera_id: str = ""
    increment_id: str = "increment_002_fire_smoke"
    frame_id: int = 0
    source_type: Literal["file", "camera"] | None = None
    video_seconds: float | None = None
    occurred_at: str | None = None
    cycle_index: int = 1
    segment_index: int = 1


class IncrementOutput(BaseModel):
    task_id: str
    camera_id: str
    increment_id: str
    frame_id: int
    timestamp_ms: float
    sampled: bool = True
    inspection: dict | None = None
    sample_timestamp_ms: float | None = None
    sample_media_timestamp_ms: float | None = None
    sampled_at: str | None = None
    status: Literal["success"] = "success"
    statistics: list[Metric]
    annotations: list[Annotation]
    alarms: list[AlarmRecord] = Field(default_factory=list)  # 仅本帧新增确认；完整历史由任务保存。
    cycle_index: int = 1
    media_timestamp_ms: float = 0
    segment_index: int = 1


class TrackerSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    track_high_thresh: float = Field(default=.25, ge=0, le=1)
    track_low_thresh: float = Field(default=.10, ge=0, le=1)
    new_track_thresh: float = Field(default=.25, ge=0, le=1)
    track_buffer: int = Field(default=30, ge=1, le=1000)
    match_thresh: float = Field(default=.8, ge=0, le=1)
    fuse_score: bool = True

    @model_validator(mode="after")
    def validate_thresholds(self):
        if self.track_low_thresh > self.track_high_thresh:
            raise ValueError("跟踪低分阈值不能大于高分阈值")
        return self


class ConfirmationSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    window: float = Field(default=1., ge=.05, le=60)
    min_samples: int = Field(default=3, ge=1, le=300)
    ratio: float = Field(default=.8, ge=.51, le=1)
    min_span: float = Field(default=.3, ge=0, le=60)
    stale: float = Field(default=1.5, ge=.1, le=300)
    lost_timeout: float = Field(default=2., ge=.1, le=300)

    @model_validator(mode="after")
    def validate_window(self):
        if self.min_span > self.window:
            raise ValueError("最短确认跨度不能大于确认窗口")
        return self


class FireSmokeSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    interval: float = Field(default=.2, ge=.05, le=2)
    fire_window: float = Field(default=2, ge=.2, le=60)
    fire_ratio: float = Field(default=.4, ge=.1, le=1)
    smoke_confidence: float = Field(default=.35, ge=.1, le=.99)
    fire_fast_confidence: float = Field(default=.5, ge=.1, le=1)
    smoke_window: float = Field(default=3, ge=.2, le=60)
    smoke_ratio: float = Field(default=.7, ge=.1, le=1)
    end_after: float = Field(default=5, ge=1, le=300)

    @model_validator(mode="after")
    def validate_windows(self):
        if min(self.fire_window, self.smoke_window) < self.interval:
            raise ValueError("火烟确认窗口不能小于检测间隔")
        return self


class DangerRegion(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    name: str = Field(min_length=1, max_length=80)
    points: list[tuple[float, float]] = Field(min_length=3, max_length=100)

    @model_validator(mode="after")
    def validate_points(self):
        from increments.increment_003_danger_area.intrusion import validate_polygon
        validate_polygon(self.points)
        return self


class DangerAreaSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    model: Literal["yolo11m", "yolov8n"] = "yolo11m"
    regions: list[DangerRegion] = Field(default_factory=list, max_length=20)
    confirm: float = Field(default=.5, ge=0, le=60)
    recover: float = Field(default=1., ge=0, le=60)
    lost: float = Field(default=1., ge=.05, le=60)
    cooldown: float = Field(default=3., ge=0, le=3600)


class VehicleSpeedSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    points: list[tuple[float, float]] = Field(default_factory=list, max_length=4)
    length: float = Field(default=42, gt=0, le=10000)
    width: float = Field(default=10, gt=0, le=1000)
    maxSpeed: float = Field(default=30, gt=0, le=500, multiple_of=.01)
    captureMode: Literal["all", "overspeed", "none"] = "all"
    imageQuality: int = Field(default=90, ge=1, le=100)
    autoCleanup: bool = False
    retentionDays: int = Field(default=30, ge=1, le=3650)

    @model_validator(mode="after")
    def validate_points(self):
        p = self.points
        if not p:
            return self  # 允许暂存未标定的输入源，启动前另行检查。
        if len(p) != 4 or any(not 0 <= v <= 1 for point in p for v in point):
            raise ValueError("测速区需要画面内的四个顶点")
        for i, (x, y) in enumerate(p):
            a, b = p[i-1]
            c, d = p[(i+1) % 4]
            if (x-a)*(d-y) - (y-b)*(c-x) >= -1e-6:
                raise ValueError("请按近左、近右、远右、远左顺序标定凸四边形")
        return self


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    incrementId: str = Field(min_length=1, max_length=80)
    threshold: float = Field(default=.25, ge=.1, le=.99)
    snapshotInterval: float = Field(default=5., ge=0, le=3600)  # 仅读取旧配置。
    inspectionInterval: float = Field(default=60, ge=3, le=3600)
    inspectionWindow: float = Field(default=3, ge=1, le=15)
    inspectionSamples: int = Field(default=15, ge=8, le=60)
    vestReview: Literal['auto', 'base', 'review'] = 'auto'
    sampleFps: int = Field(default=25, ge=1, le=25)
    duration: float = Field(default=0, ge=0, le=60)
    roi: tuple[float, float, float, float] | None = None
    vehicleSpeed: VehicleSpeedSettings = Field(default_factory=VehicleSpeedSettings)
    dangerArea: DangerAreaSettings = Field(default_factory=DangerAreaSettings)
    fireSmoke: FireSmokeSettings = Field(default_factory=FireSmokeSettings)
    personConfidence: float = Field(default=.6, ge=.01, le=.99)
    tracker: TrackerSettings = Field(default_factory=TrackerSettings)
    confirmation: ConfirmationSettings = Field(default_factory=ConfirmationSettings)

    @model_validator(mode="after")
    def validate_roi(self):
        if self.incrementId == "increment_004_vehicle_speed" and "threshold" not in self.model_fields_set:
            self.threshold = .1
        if self.inspectionWindow > self.inspectionInterval:
            raise ValueError("检测周期不能小于采样窗口")
        if self.inspectionSamples > self.inspectionWindow * 15:
            raise ValueError("采样频率不能超过每秒 15 帧")
        if self.roi:
            a, b, c, d = self.roi
            if not all(0 <= x <= 1 for x in self.roi) or a >= c or b >= d:
                raise ValueError("ROI 必须为有效归一化矩形 xyxy")
        return self


class SpeakerSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    device_id: str | None = Field(default=None, min_length=1, max_length=2048)
    volume: int = Field(default=60, ge=0, le=100)
    helmet_text: str = Field(default='请佩戴安全帽，注意施工安全。', min_length=1, max_length=300)
    vest_text: str = Field(default='请穿好安全服或反光衣，注意施工安全。', min_length=1, max_length=300)
    fire_text: str = Field(default='检测到明火，请现场人员注意并及时处置。', min_length=1, max_length=300)
    intrusion_text: str = Field(default='危险区域内有人，请立即离开。', min_length=1, max_length=300)
    smoke_text: str = Field(default='检测到烟雾，请现场人员核查。', min_length=1, max_length=300)

    @model_validator(mode="after")
    def validate_speaker(self):
        if self.enabled and not self.device_id:
            raise ValueError('启用播报时必须选择扬声器')
        for value in (self.helmet_text, self.vest_text, self.fire_text, self.smoke_text, self.intrusion_text):
            if not value.strip():
                raise ValueError('播报内容不能为空白')
        return self


class TaskRequest(BaseModel):
    speaker: SpeakerSettings = Field(default_factory=SpeakerSettings)
    record_violations: bool = False
    collect_training_data: bool = Field(default=False, strict=True)
    source_code: str | None = Field(default=None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    source_name: str = Field(default='', max_length=120)
    ocr_roi: tuple[float,float,float,float] = (0.,0.,1.,.2)

    stream_url: SecretStr | None = Field(default=None, exclude=True)
    source_id: str
    source_type: Literal["file", "camera"] = "file"
    settings: Settings
    input_roi: tuple[float,float,float,float] | None = None
    input_id: str | None = Field(default=None, max_length=100)
    loop: bool = False
    start_position_ms: float = Field(default=0, ge=0, allow_inf_nan=False)
    algorithms: list[Settings] | None = Field(default=None, min_length=1, max_length=8)

    @model_validator(mode="after")
    def validate_algorithms(self):
        if self.stream_url is not None:
            from urllib.parse import urlsplit
            url = self.stream_url.get_secret_value()
            parsed = urlsplit(url)
            if self.source_type != "camera" or self.source_id.startswith("local-") or parsed.scheme not in {"rtsp", "http", "https"} or not parsed.hostname:
                raise ValueError("请填写有效的 RTSP 网络摄像头地址")
        a,b,c,d = self.ocr_roi
        if not all(0 <= v <= 1 for v in self.ocr_roi) or a >= c or b >= d:
            raise ValueError("OCR时间区域必须为有效归一化矩形")
        if "input_roi" in self.model_fields_set:
            if self.input_roi:
                a,b,c,d = self.input_roi
                if not all(0 <= v <= 1 for v in self.input_roi) or a >= c or b >= d:
                    raise ValueError("输入源ROI必须为有效归一化矩形")
            self.settings.roi = self.input_roi
            for config in self.selected_algorithms():
                config.roi = self.input_roi
        if self.source_type == "camera" and self.loop:
            raise ValueError("循环仅适用于视频文件")
        if self.source_type == "camera" and self.start_position_ms:
            raise ValueError("摄像头不支持视频定位")
        if self.algorithms is not None:
            ids = [s.incrementId for s in self.algorithms]
            if len(set(ids)) != len(ids) or self.settings.incrementId not in ids:
                raise ValueError("增量不能重复，且必须包含当前主增量")
        return self

    def selected_algorithms(self):
        return self.algorithms or [self.settings]


class ClassDisplaySettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = True
    labels: bool = True
    boxes: bool = True


class VideoDisplaySettings(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    enabled: bool = True
    confidence: bool | None = None  # 旧导出请求未传此字段时沿用文字标签开关。
    ids: bool | None = None
    fills: bool = True
    roi: bool = True
    frameInfo: bool = True
    lineWidth: float = Field(default=1.5, ge=.5, le=8)
    labels: bool = True
    boxes: bool = True
    classes: dict[str, ClassDisplaySettings] = Field(default_factory=dict)


class VideoExportRequest(TaskRequest):
    display: VideoDisplaySettings = Field(default_factory=VideoDisplaySettings)
    overlay: bool = True

    @model_validator(mode="after")
    def validate_export_source(self):
        if self.source_type != "file" or self.loop or self.start_position_ms:
            raise ValueError("导出仅支持本地视频，从头到尾处理一遍")
        self.collect_training_data = False
        self.speaker.enabled = False
        return self
