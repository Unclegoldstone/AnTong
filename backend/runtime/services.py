"""进程内共享增量服务；注册处集中声明，任务只持有各自会话。"""
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from importlib.util import find_spec
from common.config import INCREMENT
from common.roi import crop_roi, map_annotations
from increments.increment_002_fire_smoke.inference import FireSmokeDetector, ROOT as FIRE_ROOT
from increments.increment_001_ppe.inference import PPEDetector
from increments.increment_003_danger_area.inference import DangerAreaDetector, ROOT as DANGER_ROOT


class IncrementService:
    def __init__(self, descriptor, factory, available=lambda: True):
        self.descriptor = descriptor
        self.factory = factory
        self.available = available
        self._model = None
        self._lock = Lock()

    def model(self):
        with self._lock:
            if self._model is None:
                self._model = self.factory()
            return self._model

    def infer(self, frame, settings, session, **metadata):
        if settings.incrementId == 'increment_003_danger_area':
            return self.model().infer(frame, threshold=settings.threshold, session=session, **metadata)
        cropped,bounds = crop_roi(frame, settings.roi)
        output = self.model().infer(cropped, threshold=settings.threshold, roi=None, session=session, **metadata)
        return map_annotations(output,bounds,frame.shape)


class ServiceRegistry:
    def __init__(self):
        self.services = {}
        self._executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="increment")

    def register(self, service):
        key = service.descriptor['id']
        if key in self.services:
            raise ValueError(f"增量重复注册：{key}")
        self.services[key] = service

    def get(self, key):
        if key not in self.services:
            raise ValueError(f"未注册的增量：{key}")
        service = self.services[key]
        if not service.available():
            raise ValueError(f"增量不可用：{key}")
        return service

    def catalog(self):
        return [{**s.descriptor, 'available': s.available()} for s in self.services.values()]

    def analyze(self, task, frame, timestamp):
        settings = task.request.selected_algorithms()
        # 同一输入源最多一帧在途；全局最多四个任务，每帧最多八个增量。
        def run(config):
            service = self.get(config.incrementId)
            if config.incrementId not in task.sessions:
                task.sessions[config.incrementId] = service.model().create_session(config)
            session = task.sessions[config.incrementId]
            snapshot = config.incrementId == 'increment_001_ppe'
            if snapshot and not getattr(task,'force_snapshot',False) and config.snapshotInterval > 0:
                if session.last_snapshot is not None and timestamp-session.last_snapshot_time < config.snapshotInterval*1000-1e-5:
                    cached = session.last_snapshot.model_copy(deep=True)
                    cached.frame_id, cached.timestamp_ms = task.frames,timestamp
                    cached.sampled, cached.annotations = False,[]  # 旧坐标不能贴到当前人物上。
                    return cached
            output = service.infer(frame, config, session, task_id=task.id,
                camera_id=task.request.input_id or task.request.source_id,
                frame_id=task.frames, timestamp_ms=timestamp)
            if snapshot:
                output.sample_timestamp_ms = timestamp
                session.last_snapshot,session.last_snapshot_time = output,timestamp
            return output
        if len(settings) == 1:
            return [run(settings[0])]
        jobs = [self._executor.submit(run, config) for config in settings]
        # 等全部增量返回或失败后才释放该帧，避免失败后会话被仍在运行的请求修改。
        results, errors = [], []
        for job in jobs:
            try:
                results.append(job.result())
            except Exception as exc:
                errors.append(exc)
        if errors:
            raise errors[0]
        return results

    def finish(self, task, reason):
        for key, session in list(task.sessions.items()):
            timestamp = task.last['timestamp_ms'] if task.last else 0
            counts = self.services[key].model().finish_session(session, timestamp, reason)
            output = task.outputs.get(key)
            if output:
                for metric in output['statistics']:
                    if metric['key'] in counts:
                        metric['value'] = counts[metric['key']]
        task.sessions.clear()


def default_registry():
    registry = ServiceRegistry()
    registry.register(IncrementService({
        'id': 'increment_001_ppe', 'name': '增量1 · 人数、安全着装(安全帽、安全服)检测', 'version': '2.1.0',
        'category': '工地防护用品', 'metricLabel': '未戴安全帽人数',
        'description': '单帧人员、安全帽及安全服检测，默认每5秒一次；不跟踪、不跨帧确认，证据不足时保留未知。',
        'requiresRegion': False, 'supportsEvents': False, 'streamProtocol': 'frame_ack_v1',
    }, PPEDetector, lambda: all((INCREMENT / 'weights' / f).is_file() for f in ('best.pt', 'yolo11s.pt')) and find_spec('ultralytics') is not None))
    registry.register(IncrementService({
        'id': 'increment_002_fire_smoke', 'name': '增量2 · 明火、烟雾检测', 'version': '1.2.0',
        'category': '物体与环境状态检测', 'metricLabel': '明火、烟雾数量',
        'description': 'YOLOv8 火烟检测：高置信度明火立即告警，其余按时间窗口确认；分类累计并记录确认时间。',
        'requiresRegion': False, 'supportsEvents': True, 'streamProtocol': 'frame_ack_v1',
    }, FireSmokeDetector, lambda: (FIRE_ROOT / 'weights/best.pt').is_file() and find_spec('ultralytics') is not None))
    registry.register(IncrementService({
        'id': 'increment_003_danger_area', 'name': '增量3 · 危险区域人员入侵检测', 'version': '1.0.0',
        'category': '目标跟踪与区域事件分析', 'metricLabel': '危险区入侵人数',
        'description': 'YOLO11m/YOLOv8n + ByteTrack，脚下点进入多边形危险区并持续确认后报警。',
        'requiresRegion': True, 'supportsEvents': True, 'streamProtocol': 'frame_ack_v1',
    }, DangerAreaDetector, lambda: all((DANGER_ROOT / 'weights' / name).is_file() for name in ('yolo11m.pt','yolov8n.pt')) and find_spec('ultralytics') is not None))
    return registry
