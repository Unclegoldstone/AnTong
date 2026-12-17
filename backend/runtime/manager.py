"""后端独立分析；WebSocket 仅订阅最新结果，不决定分析任务生命周期。"""
import base64
from collections import deque
import json
import logging
import math
import numpy as np
import threading
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from uuid import uuid4

import cv2
from common.config import DATA, ROOT
from runtime.configuration import ConfigurationStore
from runtime.training_capture import TrainingCapture
from runtime.violation_store import ViolationStore, safe_code
from runtime.passages import PassageWriter, INCREMENT_ID as SPEED
from runtime.speakers import speakers
from common.schemas import IncrementOutput, TaskRequest
from runtime.services import default_registry
from runtime.network_camera import NetworkCamera, camera_config, validate_camera_url


RECENT_ALARM_LIMIT = 500
ALARM_DEDUP_LIMIT = 4096
CAMERA_RETRY_DELAYS = (1, 2, 4, 8, 16, 30)
TASK_RETRY_DELAYS = (1, 2, 4, 8, 16, 30)
logger = logging.getLogger(__name__)


def retry_message(exc):
    # Never forward the raw exception. It may contain a signed source URL or credentials.
    if isinstance(exc, MemoryError) or 'out of memory' in str(exc).lower():
        return '分析所需内存或显存不足'
    if isinstance(exc, (FileNotFoundError, ImportError)):
        return '无法加载分析所需的文件或组件'
    if isinstance(exc, OSError):
        return '任务读写失败，请检查文件、磁盘空间及权限'
    if isinstance(exc, cv2.error):
        return '视频画面处理失败'
    return '模型推理或视频帧处理异常'



class Task:
    def __init__(self, request: TaskRequest, source: Path, metadata: dict, purpose="analysis"):
        self.id = uuid4().hex
        self.request = request
        self.source = source
        self.metadata = metadata
        self.lock = threading.RLock()
        self.processing_lock = threading.RLock()
        self.stop = threading.Event()
        self.status = "running"
        self.attached = False
        self.purpose = purpose
        self.background = purpose == 'analysis' and not (request.source_type == 'camera' and request.source_id.startswith('local-'))
        self.paused = False
        self.step_once = False
        self.worker = None
        self.done = threading.Event()
        self.wake = threading.Event()
        self.latest_packet = None
        self.latest_inspection = None
        self.packet_serial = 0
        self.force_snapshot = False
        self.model_versions = {}
        self.violation_records = 0
        self.passage_writer = None
        self.recording_error = None
        self.training_capture = None
        self.prediction_warning = None
        self.speaker_status = None
        self.speaker_service = None
        self.cap = None
        self.reconnect_attempt = 0
        self.clear_task_retry()
        self.frames = 0
        self.last = None
        self.error = None
        self.reason = None
        self.alarm_records = []
        self.alarm_ids = set()
        self.alarm_id_order = deque()
        self.alarm_counts = {"fire": 0, "smoke": 0}
        self.sessions = {}
        self.outputs = {}
        self.cycle_index = 1
        self.cycle_frames = 0
        self.last_completed_cycle = None
        self.segment_index = 1
        self.segment_frames = 0
        self.archived_segment_index = 0
        self.segment_start_ms = request.start_position_ms
        self.seek_count = 0
        self.seek_seq = 0
        self.next_media_frame = 0
        self.media_frame_index = -1
        self.media_timestamp_ms = request.start_position_ms
        self.pending_frame = None
        self.started = time.monotonic()

    @property
    def tracking_session(self):
        # 兼容现有增量 1 测试；调度内部统一使用增量会话字典。
        return self.sessions.get(self.request.settings.incrementId)

    def clear_task_retry(self):
        self.task_retry_attempt = 0
        self.task_retry_delay_s = 0
        self.task_retry_error = None

    def speaker_snapshot(self):
        if self.speaker_status and self.speaker_status.get('id') and self.speaker_service:
            try:
                return self.speaker_service.get(self.speaker_status['id'])
            except KeyError:
                pass
        return self.speaker_status

    def capture_active(self):
        return (self.training_capture is not None and not self.force_snapshot
                and not self.training_capture.stopped)

    def capture_snapshot(self):
        if self.training_capture is None:
            return dict(enabled=False, stopped=False, saved=0, pending=0, dropped=0, bytes=0, error=None)
        state = self.training_capture.snapshot()
        state['error'] = state['error'] or self.prediction_warning
        return state

    def evidence_status(self):
        writer = self.passage_writer
        return {"violation_records": self.violation_records + (writer.violations if writer else 0),
                "recording_error": self.recording_error or (writer.error if writer else None)}

    def snapshot(self):
        with self.lock:
            return {"id": self.id, "status": self.status, "elapsed": round(time.monotonic() - self.started, 2),
                    **self.evidence_status(),
                    "training_capture": self.capture_snapshot(),
                    "speaker_status": self.speaker_snapshot(),
                    "processed_frames": self.frames, "total_frames": self.metadata["frames"],
                    "duration_s": self.metadata["duration_s"], "last_output": self.last, "outputs": list(self.outputs.values()),
                    "cycle_index": self.cycle_index, "cycle_frames": self.cycle_frames,
                    "last_completed_cycle": self.last_completed_cycle,
                    "segment_index": self.segment_index, "segment_frames": self.segment_frames,
                    "segment_start_ms": self.segment_start_ms, "seek_seq": self.seek_seq,
                    "media_frame_index": self.media_frame_index, "media_timestamp_ms": self.media_timestamp_ms,
                    "input_id": self.request.input_id, "loop": self.request.loop,
                    "source_type": self.request.source_type, "source_id": self.request.source_id,
                    "background": self.background, "paused": self.paused, "purpose": self.purpose,
                    "stop_requested": self.stop.is_set(),
                    "reconnect_attempt": self.reconnect_attempt,
                    "task_retry_attempt": self.task_retry_attempt,
                    "task_retry_delay_s": self.task_retry_delay_s,
                    "task_retry_error": self.task_retry_error,
                    "alarm_records": list(self.alarm_records), "alarm_counts": dict(self.alarm_counts),
                    "algorithms": [s.model_dump(mode="json") for s in self.request.selected_algorithms()],
                    "error": self.error, "reason": self.reason, "settings": self.request.settings.model_dump(mode="json")}


class TaskManager:
    def __init__(self, data_root=DATA, registry=None, evidence_root=None, ocr=None, speaker_service=None):
        self.data = Path(data_root)
        (self.data / "videos").mkdir(parents=True, exist_ok=True)
        (self.data / "results").mkdir(parents=True, exist_ok=True)
        self.tasks = {}
        self.lock = threading.RLock()
        self.registry = registry or default_registry()
        self.speakers = speaker_service if speaker_service is not None else speakers
        outputs = ROOT.parent / 'outputs' if self.data.resolve() == DATA.resolve() else self.data
        self.configuration = ConfigurationStore(self.data)
        saved = self.configuration.read('settings.json', {'version': 1})
        self.evidence = ViolationStore(evidence_root or saved.get('evidence_directory') or outputs / 'bads', ocr)
        self.dataset_root = Path(saved.get('dataset_directory') or outputs / 'datasets').absolute()

    def model(self):
        return self.registry.get("increment_001_ppe").model()

    def video(self, source_id):
        if len(source_id) != 32 or any(c not in "0123456789abcdef" for c in source_id):
            raise KeyError("视频不存在")
        folder = self.data / "videos" / source_id
        meta = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
        return folder / meta["stored_name"], meta

    def create(self, request, purpose='analysis'):
        if purpose == 'analysis' and request.input_id:
            with self.lock:
                existing = self._running_input(request.input_id)
                if existing is not None:
                    return existing
        for config in request.selected_algorithms():
            self.registry.get(config.incrementId)
            if config.incrementId == 'increment_004_vehicle_speed' and not config.vehicleSpeed.points:
                raise ValueError('请先为增量4标定测速区')
            if config.incrementId == 'increment_003_danger_area' and not config.dangerArea.regions:
                raise ValueError('请先为增量3绘制危险区')
        if request.source_type == "camera":
            if not request.source_id.startswith("local-"):
                if request.stream_url is None:
                    camera_config(self.data, request.source_id)
                else:
                    validate_camera_url(request.stream_url.get_secret_value())
            elif len(request.source_id) > 256:
                raise ValueError("本机摄像头编号无效")
            path, metadata = None, {"frames": 0, "duration_s": 0, "fps": request.settings.sampleFps}
        else:
            path, metadata = self.video(request.source_id)
            if not path.is_file():
                raise ValueError("视频文件不存在")
        if request.source_type == "file":
            self.validate_position(metadata, request.start_position_ms)
        task = Task(request, path, metadata, purpose)
        request.speaker.enabled = False  # 暂停播报，兼容旧客户端和已保存配置。
        self.speakers.validate(request.speaker)
        task.speaker_service = self.speakers
        task.model_versions = {c.incrementId:self.registry.get(c.incrementId).descriptor.get("version") for c in request.selected_algorithms()}
        with self.lock:
            # Recheck under the insertion lock for simultaneous Start requests.
            if purpose == 'analysis' and request.input_id:
                existing = self._running_input(request.input_id)
                if existing is not None:
                    return existing
            active = [t for t in self.tasks.values() if t.status == "running"]
            if len(active) >= 4:
                raise ValueError("本机最多允许 4 个同时运行的任务，请先停止其他任务")
            if purpose == 'analysis' and request.collect_training_data and 'increment_001_ppe' in task.model_versions:
                code = request.source_code or request.input_id or request.source_id
                task.training_capture = TrainingCapture(self.dataset_root, task.id if '://' in code else code, task.id)
            if purpose == 'analysis' and request.record_violations:
                for config in request.selected_algorithms():
                    if config.incrementId == SPEED and config.vehicleSpeed.autoCleanup:
                        # 即便暂时没有车辆通过，也按本输入源的设置检查历史照片。
                        source = safe_code(request.source_code or request.input_id or request.source_id)
                        task.passage_writer = PassageWriter(self.evidence.passages, config.vehicleSpeed,
                                                            source, request.input_id)
            self.tasks[task.id] = task
        return task

    def get(self, task_id):
        with self.lock:
            return self.tasks[task_id]

    def _running_input(self, input_id):
        return next((task for task in self.tasks.values()
                     if task.purpose == 'analysis' and task.status == 'running'
                     and task.request.input_id == input_id), None)

    def list_tasks(self, active_only=True):
        with self.lock:
            tasks = [task for task in self.tasks.values() if task.purpose == 'analysis'
                     and (not active_only or task.status == 'running')]
        return [task.snapshot() for task in tasks]

    def start(self, task):
        if not task.background:
            return task
        with task.lock:
            if task.worker is None and task.status == 'running' and not task.stop.is_set():
                task.worker = threading.Thread(target=self._run_task, args=(task,),
                                               name='analysis-' + task.id[:8], daemon=True)
                task.worker.start()
        return task

    def _prepare_task_retry(self, task, exc):
        """Called under processing_lock. Only reset the failed input, never shared models."""
        with task.lock:
            task.task_retry_attempt += 1
            delay = TASK_RETRY_DELAYS[min(task.task_retry_attempt, len(TASK_RETRY_DELAYS)) - 1]
            task.task_retry_delay_s = delay
            task.task_retry_error = retry_message(exc)
            task.latest_packet = task.latest_inspection = None
            task.reconnect_attempt = 0
            # Keep a decoded file frame for an exact retry. Live readers reopen
            # on the latest image, so analysis never replays a frozen RTSP frame.
            if task.cap is not None and task.pending_frame is None:
                cap, task.cap = task.cap, None
                try:
                    cap.release()
                except Exception:
                    logger.warning('Task %s could not release its reader', task.id)
            try:
                if task.segment_frames or task.sessions:
                    self.archive_segment(task, 'task_error')
            except Exception:
                task.recording_error = '异常片段归档失败，请检查记录目录及磁盘空间'
            finally:
                # An exception inside finish_session must not poison the next attempt.
                task.sessions.clear()
            if task.segment_frames:
                task.segment_index += 1
                task.segment_frames = 0
            task.last, task.outputs = None, {}
            task.step_once = task.paused  # Retry a single frame requested by a paused seek.
            logger.warning('Task %s failed (%s), retry %d in %ss',
                           task.id, type(exc).__name__, task.task_retry_attempt, delay)
            return delay

    @staticmethod
    def _publish(task, packet):
        with task.lock:
            ppe = task.outputs.get('increment_001_ppe')
            if ppe and ppe['sampled'] and (ppe.get('inspection') or {}).get('status') == 'completed':
                # 慢客户端可能跳过完成帧。每路仅暂存最近一张已编码的着装检测画面。
                task.latest_inspection = dict(output=ppe, width=packet['width'], height=packet['height'],
                                              image_base64=packet['image_base64'])
            task.latest_packet = packet
            task.packet_serial += 1
            task.clear_task_retry()

    def _run_task(self, task):
        try:
            while not task.stop.is_set():
                tick = time.monotonic()
                # A retry stays in this worker. Pause, seek and stop can all
                # interrupt the wait without waiting for the next retry tick.
                with task.processing_lock:
                    task.wake.clear()
                    if task.stop.is_set():
                        break
                    if task.paused and not task.step_once:
                        delay = .2
                    else:
                        task.step_once = False
                        try:
                            packet = self._next_frame(task)
                            if packet is None:  # Manual stop or normal end of file.
                                self.finish(task, 'stopped' if task.stop.is_set() else 'eof')
                                break
                            self._publish(task, packet)
                        except Exception as exc:
                            if task.stop.is_set():
                                break
                            delay = self._prepare_task_retry(task, exc)
                        else:
                            fps = task.request.settings.sampleFps
                            if task.request.source_type == 'file':
                                fps = min(fps, task.metadata['fps'])
                            delay = max(0, 1 / max(1, fps) - (time.monotonic() - tick))
                task.wake.wait(delay)
        except Exception as exc:
            self.finish(task, 'error', retry_message(exc))
        finally:
            if task.status == 'running':
                self.finish(task, 'stopped')
            task.done.set()

    def set_paused(self, task, paused):
        if task.request.source_type != 'file' or not task.background:
            return task.snapshot()
        with task.processing_lock, task.lock:
            task.paused = bool(paused)
            task.step_once = False
        task.wake.set()
        return task.snapshot()

    def stop_task(self, task):
        task.stop.set()
        task.wake.set()
        self.finish(task, 'stopped')
        worker = task.worker
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=2)
        return task.snapshot()

    def shutdown(self):
        with self.lock:
            tasks = list(self.tasks.values())
        # Signal every producer first, so shutdown is not delayed by another
        # task starting a fresh inference while a previous task is finishing.
        for task in tasks:
            task.stop.set()
            task.wake.set()
        for task in tasks:
            if task.purpose == 'analysis':
                self.stop_task(task)

    def finish(self, task, reason="eof", error=None):
        task.stop.set()
        task.wake.set()
        with task.processing_lock, task.lock:
            if task.status != "running":
                return
            if task.training_capture is not None:
                # 只有任务结束才排空写入队列，重连、跳转及循环均保留本任务的计数。
                task.training_capture.close()
            try:
                if task.passage_writer:
                    task.passage_writer.close()
                    task.violation_records += task.passage_writer.violations
                    task.recording_error = task.recording_error or task.passage_writer.error
                    task.passage_writer = None
                self.archive_segment(task, reason)
            except Exception:
                error = error or '任务结果归档失败，请检查记录目录及磁盘空间'
            task.status = "error" if error else "finished"
            task.reconnect_attempt = 0
            task.clear_task_retry()
            task.error = error
            task.reason = reason
            if reason != 'eof':
                self.speakers.cancel_task(task.id)
            if task.cap is not None:
                try:
                    task.cap.release()
                finally:
                    task.cap = None
            task.pending_frame = None
        try:
            folder = self.data / "results" / task.id
            folder.mkdir(exist_ok=True)
            (folder / "summary.json").write_text(json.dumps(task.snapshot(), ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            with task.lock:
                task.status = 'error'
                task.error = task.error or '任务摘要保存失败，请检查记录目录及磁盘空间'
        finally:
            if task.worker is None:
                task.done.set()

    @staticmethod
    def validate_position(metadata, position_ms):
        if isinstance(position_ms, bool) or not isinstance(position_ms, (int, float)) or not math.isfinite(position_ms) or position_ms < 0:
            raise ValueError("视频定位时间无效")
        if position_ms > metadata["duration_s"] * 1000 + 1:
            raise ValueError("定位时间超出视频长度")

    @staticmethod
    def decoded_position(cap, expected, fps):
        position = cap.get(cv2.CAP_PROP_POS_FRAMES)
        index = max(0, round(position) - 1) if math.isfinite(position) and position >= 1 else expected
        milliseconds = cap.get(cv2.CAP_PROP_POS_MSEC)
        if not math.isfinite(milliseconds) or milliseconds < 0 or (index > 0 and milliseconds == 0):
            milliseconds = index / fps * 1000
        return index, milliseconds

    def open_at(self, task, position_ms, *, frame_index=None):
        self.validate_position(task.metadata, position_ms)
        # A decoder retry has an exact frame index. Do not round-trip it through milliseconds.
        target = frame_index if frame_index is not None else min(
            int(position_ms * task.metadata["fps"] / 1000), task.metadata["frames"] - 1)
        cap = cv2.VideoCapture(str(task.source))
        try:
            if not cap.isOpened():
                raise ValueError("无法解码视频")
            if target and not cap.set(cv2.CAP_PROP_POS_FRAMES, target):
                raise ValueError("该视频不支持位置跳转")
            ok, frame = cap.read()
            if not ok:
                raise ValueError("定位后的视频帧无法解码")
            index, milliseconds = self.decoded_position(cap, target, task.metadata["fps"])
            return cap, (frame, index, milliseconds)
        except Exception:
            cap.release()
            raise

    def close_partial_inspection(self, task, next_start=None):
        # 停止、跳转、循环或断流跨过整个窗口时，保留未完成记录，不伪造零人次。
        data = task.outputs.get('increment_001_ppe')
        progress = data and data.get('inspection')
        if not progress or progress['status'] != 'collecting' or progress['window_start_ms'] == next_start:
            return
        progress['status'] = 'incomplete'
        if task.request.record_violations and not task.force_snapshot:
            now = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='milliseconds')
            try:
                self.evidence.save(task, None, [IncrementOutput.model_validate(data)], task.media_timestamp_ms, now)
            except Exception as exc:
                task.recording_error = f'着装检测记录保存失败：{exc}'

    def archive_segment(self, task, reason):
        self.close_partial_inspection(task)
        self.registry.finish(task, reason)
        # 停止可能丢弃正在编码的画面，已确认并落盘的告警仍须体现在最终累计中。
        totals = self.alarm_totals(task)
        for output in task.outputs.values():
            for metric in output['statistics']:
                if metric["key"] in totals:
                    metric["value"] = totals[metric["key"]]
        if task.segment_frames and task.archived_segment_index != task.segment_index:
            folder = self.data / "results" / task.id
            folder.mkdir(exist_ok=True)
            record = {"segment_index": task.segment_index, "cycle_index": task.cycle_index,
                      "start_ms": task.segment_start_ms, "end_ms": task.media_timestamp_ms,
                      "processed_frames": task.segment_frames, "reason": reason,
                      "outputs": list(task.outputs.values())}
            with (folder / "segments.jsonl").open("a", encoding="utf-8") as log:
                log.write(json.dumps(record, ensure_ascii=False) + "\n")
            task.archived_segment_index = task.segment_index  # 重复 finish 不重复归档。

    def seek(self, task, position_ms, seek_seq, paused=None):
        with task.processing_lock:
            result = self._seek(task, position_ms, seek_seq)
            if paused is not None and task.background:
                task.paused = bool(paused)
                task.step_once = task.paused  # Show the sought frame, then pause.
            task.wake.set()
            return result

    def _seek(self, task, position_ms, seek_seq):
        if task.request.source_type != "file" or task.stop.is_set():
            raise ValueError("当前任务不支持视频跳转")
        if type(seek_seq) is not int or seek_seq <= task.seek_seq:
            raise ValueError("视频跳转序号必须递增")
        # 先用新解码器定位成功，避免定位失败破坏原解码器。
        cap, pending = self.open_at(task, position_ms)
        with task.lock:
            self.archive_segment(task, "seek")
            if task.cap is not None:
                task.cap.release()
            task.cap, task.pending_frame = cap, pending
            task.segment_index += 1
            task.segment_frames = 0
            task.segment_start_ms = pending[2]
            task.seek_count += 1
            task.seek_seq = seek_seq
            task.next_media_frame = pending[1] + 1
            task.media_frame_index, task.media_timestamp_ms = pending[1], pending[2]
            task.last, task.outputs = None, {}
            task.latest_packet = None
            task.latest_inspection = None
            task.packet_serial += 1
        return {"type": "seeked", "task_id": task.id, "seek_seq": seek_seq,
                "alarm_records": list(task.alarm_records),
                "segment_index": task.segment_index, "media_timestamp_ms": pending[2],
                "media_frame_index": pending[1], "duration_s": task.metadata["duration_s"]}

    @staticmethod
    def snapshot_interval(task):
        algorithms = task.request.selected_algorithms()
        return algorithms[0].inspectionInterval if len(algorithms)==1 and algorithms[0].incrementId=='increment_001_ppe' else 0

    def next_frame(self, task):
        with task.processing_lock:
            return self._next_frame(task)

    def _read_network_frame(self, task):
        """Handle transport errors here. Processing failures use the separate task retry state."""
        while not task.stop.is_set():
            if task.cap is None:
                # 配置错误不可重试，保留在解码异常处理范围之外。
                url = (task.request.stream_url.get_secret_value() if task.request.stream_url is not None
                       else camera_config(self.data, task.request.source_id))
            try:
                if task.cap is None:
                    task.cap = NetworkCamera(url)
                frame = task.cap.read(task.stop)
                if frame is not None and frame.size:
                    return frame
            except (ValueError, OSError, cv2.error):
                # 解码器异常可能包含账号密码，重连提示只传递次数。
                pass
            if task.stop.is_set():
                break
            if task.cap is not None:
                task.cap.release()
                task.cap = None
            with task.lock:
                if not task.reconnect_attempt and task.segment_frames:
                    # 断流前后的跟踪、着装检测投票和告警确认窗口彼此独立。
                    self.archive_segment(task, 'disconnected')
                    task.latest_packet = task.latest_inspection = None
                task.reconnect_attempt += 1
                delay = CAMERA_RETRY_DELAYS[min(task.reconnect_attempt, len(CAMERA_RETRY_DELAYS)) - 1]
            # stop_task/shutdown 先置 stop 再等待处理锁，不必等到退避结束。
            if task.stop.wait(delay):
                break
        return None

    def _next_frame(self, task):
        if task.stop.is_set():
            return None
        if task.request.source_type == "camera":
            frame = self._read_network_frame(task)
            if frame is None:
                return None
            timestamp = (time.monotonic() - task.started) * 1000
            if task.reconnect_attempt or task.task_retry_attempt:
                with task.lock:
                    if task.segment_frames:
                        task.segment_index += 1
                        task.segment_frames = 0
                        task.last, task.outputs = None, {}
                    task.segment_start_ms = timestamp
                    task.reconnect_attempt = 0
            return self.process_frame(task, frame, timestamp)
        if task.pending_frame is None:
            self._read_file_frame(task)
        if task.pending_frame is None:
            return None
        frame, index, media_ms = task.pending_frame
        if not task.segment_frames:
            task.segment_start_ms = media_ms
        timestamp = task.frames / task.metadata["fps"] * 1000
        packet = self.process_frame(task, frame, timestamp, media_ms, index)
        task.pending_frame = None
        task.next_media_frame = index + 1
        return packet

    def _read_file_frame(self, task):
        target = task.next_media_frame
        if target < task.metadata['frames']:
            if task.cap is None:
                if target:
                    task.cap, task.pending_frame = self.open_at(task, 0, frame_index=target)
                else:
                    task.cap, task.pending_frame = self.open_at(task, task.request.start_position_ms)
            else:
                ok, frame = task.cap.read()
                if not ok or frame is None:
                    raise ValueError('视频解码提前结束')
                index, media_ms = self.decoded_position(task.cap, target, task.metadata['fps'])
                task.pending_frame = frame, index, media_ms
            return
        if not task.request.loop:
            return
        # Obtain the new reader before committing the end of this cycle. If
        # reopening fails, retry at the boundary without replaying the old file.
        cap, pending = self.open_at(task, 0)
        try:
            self.archive_segment(task, 'cycle_end')
            completed = {'cycle_index': task.cycle_index, 'frames': task.cycle_frames,
                         'outputs': list(task.outputs.values()), 'contains_seeks': task.seek_count > 0}
            folder = self.data / 'results' / task.id
            folder.mkdir(exist_ok=True)
            with (folder / 'cycles.jsonl').open('a', encoding='utf-8') as log:
                log.write(json.dumps(completed, ensure_ascii=False) + '\n')
        except Exception:
            cap.release()
            raise
        if task.cap is not None:
            task.cap.release()
        task.cap, task.pending_frame = cap, pending
        task.last_completed_cycle = completed
        task.cycle_index += 1
        task.cycle_frames = 0
        task.segment_index += 1
        task.segment_frames = 0
        task.last, task.outputs = None, {}
        task.latest_inspection = None

    def camera_frame(self, task, message):
        with task.processing_lock:
            return self._camera_frame(task, message)

    def _camera_frame(self, task, message):
        if task.request.source_type != "camera":
            raise ValueError("任务不是本机摄像头")
        if message.get("type") != "camera_frame" or message.get("frame_id") != task.frames:
            raise ValueError("摄像头帧编号不匹配")
        timestamp = message.get("timestamp_ms")
        if isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)) or not math.isfinite(timestamp) or timestamp < 0:
            raise ValueError("摄像头时间戳无效")
        if task.last and timestamp <= task.last["timestamp_ms"]:
            raise ValueError("摄像头时间戳必须递增")
        encoded = message.get("image_base64")
        if not isinstance(encoded, str) or len(encoded) > 2_800_000:
            raise ValueError("摄像头图像过大或格式错误")
        try:
            data = base64.b64decode(encoded, validate=True)
            frame = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
        except (ValueError, cv2.error) as exc:
            raise ValueError("摄像头图像解码失败") from exc
        if frame is None or frame.shape[0] * frame.shape[1] > 1920 * 1080:
            raise ValueError("摄像头图像无效或分辨率超过 1080p")
        # Only valid, decoded browser frames qualify. Protocol errors above
        # must remain terminal, and the WebSocket still owns this camera.
        if task.task_retry_attempt:
            task.segment_start_ms = timestamp
        try:
            packet = self.process_frame(task, frame, timestamp)
        except Exception as exc:
            if not task.stop.is_set():
                self._prepare_task_retry(task, exc)
            return None
        if packet is not None and task.task_retry_attempt:
            with task.lock:
                task.clear_task_retry()
        return packet

    def record_alarms(self, task, outputs, media_timestamp, occurred_at):
        """内存仅保留近期窗口；JSONL与累计计数保留全部确认历史。"""
        records = []
        pending_ids = set()
        with task.lock:
            for output in outputs:
                for alarm in output.alarms:
                    alarm.id = f"{task.id}-s{task.segment_index}-{output.increment_id}-{alarm.event_id}-{alarm.kind}-{alarm.occurrence}"
                    alarm.source_type = task.request.source_type
                    alarm.cycle_index, alarm.segment_index = task.cycle_index, task.segment_index
                    if task.request.source_type == "file":
                        alarm.video_seconds = media_timestamp / 1000
                    else:
                        alarm.occurred_at = occurred_at
                    if alarm.id not in task.alarm_ids and alarm.id not in pending_ids:
                        records.append(alarm.model_dump(mode="json"))
                        pending_ids.add(alarm.id)
            if records:
                folder = self.data / "results" / task.id
                folder.mkdir(exist_ok=True)
                with (folder / "alarms.jsonl").open("a", encoding="utf-8") as log:
                    for record in records:
                        log.write(json.dumps(record, ensure_ascii=False) + "\n")
                        if len(task.alarm_id_order) >= ALARM_DEDUP_LIMIT:
                            task.alarm_ids.discard(task.alarm_id_order.popleft())
                        task.alarm_id_order.append(record['id'])
                        task.alarm_ids.add(record["id"])
                        task.alarm_records.append(record)
                        if len(task.alarm_records) > RECENT_ALARM_LIMIT:
                            del task.alarm_records[:-RECENT_ALARM_LIMIT]
                        task.alarm_counts[record["kind"]] = task.alarm_counts.get(record["kind"], 0) + 1
            totals = self.alarm_totals(task)
            for output in outputs:
                for metric in output.statistics:
                    if metric.key in totals:
                        metric.value = totals[metric.key]

    @staticmethod
    def alarm_totals(task):
        # 摄像头重连后保留所有累计告警。文件中的入侵计数仍按连续片段统计。
        return {f'{kind}_alarm_events': count for kind, count in task.alarm_counts.items()
                if kind in ('fire', 'smoke') or task.request.source_type == 'camera'}

    @staticmethod
    def _capture_sample(task, frame, timestamp, media_timestamp, media_index, occurred_at):
        # output.sampled 只表示本轮完成。此处按实际进入增量 1 模型的每一帧保存。
        session = task.sessions.get('increment_001_ppe')
        prediction = getattr(session, 'capture_prediction', None)
        if prediction is None:
            return
        session.capture_prediction = None
        if session.capture_error:
            task.prediction_warning = session.capture_error
        request = task.request
        # 只收集标注所需字段，不序列化任务请求、摄像头地址或认证信息。
        prediction.update(
            captured_at=occurred_at, source_type=request.source_type,
            source_name=request.source_name if '://' not in request.source_name else '',
            input_id=request.input_id if '://' not in (request.input_id or '') else None,
            increment_id='increment_001_ppe', model_version=task.model_versions['increment_001_ppe'],
            frame_id=task.frames, cycle_index=task.cycle_index, segment_index=task.segment_index,
            timestamp_ms=timestamp, media_timestamp_ms=media_timestamp, media_frame_index=media_index,
            annotation_status='unverified', box_format='xyxy_pixels_full_image',
        )
        if request.source_type == 'file':
            prediction['video_id'] = request.source_id
            prediction['source_file'] = Path(task.metadata.get('name') or '').name
        task.training_capture.submit(frame, prediction)

    def analyze_frame(self, task, frame, timestamp, media_ms=None, media_index=None):
        # 摄像头记录该帧开始分析时的实际日期时间，避免推理耗时平移告警时间。
        occurred_at = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="milliseconds")
        results = self.registry.analyze(task, frame, timestamp)
        media_timestamp = timestamp if media_ms is None else media_ms
        if task.capture_active():
            try:
                self._capture_sample(task, frame, timestamp, media_timestamp, media_index, occurred_at)
            except Exception as exc:
                # 采集故障不能让任务重试同一帧或丢失着装检测结果。
                task.training_capture.abort_submission()
                logger.warning('Task %s could not enqueue training data (%s)', task.id, type(exc).__name__)
        self.record_alarms(task, results, media_timestamp, occurred_at)
        for output in results:
            output.cycle_index = task.cycle_index
            output.media_timestamp_ms = media_timestamp
            output.segment_index = task.segment_index
            if output.inspection:
                self.close_partial_inspection(task, output.inspection['window_start_ms'])
            if output.increment_id == "increment_001_ppe" and output.sampled:
                output.sample_media_timestamp_ms = media_timestamp
                output.sampled_at = occurred_at
            if task.request.source_type == "file" and (task.seek_count or task.request.start_position_ms):
                for metric in output.statistics:
                    if metric.scope == "task_total" and metric.key not in ("fire_alarm_events", "smoke_alarm_events"):
                        metric.scope = "segment_total"
            elif task.request.loop:
                for metric in output.statistics:
                    if metric.scope == "task_total" and metric.key not in ("fire_alarm_events", "smoke_alarm_events"):
                        metric.scope = "cycle_total"
        if task.request.record_violations and not task.force_snapshot:
            try:
                saved = self.evidence.save(task,frame,results,media_timestamp,occurred_at)
                task.violation_records += len(saved)
                if saved or any(r.inspection and r.inspection['status'] in ('completed', 'incomplete') for r in results):
                    task.recording_error = None
            except Exception as exc:
                # 推理继续，但前端必须明确提示证据保存失败。
                task.recording_error = f'违规证据保存失败：{exc}'
        # 扬声器播报暂时移除，不提交音频任务。
        return results

    def process_frame(self, task, frame, timestamp, media_ms=None, media_index=None):
        if task.stop.is_set():
            return None
        frame_id = task.frames
        # Prepare the preview before inference writes any evidence. Retrying a
        # failed JPEG encode must not save the same file frame or alarms twice.
        h, w = frame.shape[:2]
        preview = cv2.resize(frame, (1280, round(h * 1280 / w))) if w > 1280 else frame
        ok, jpeg = cv2.imencode(".jpg", preview, [cv2.IMWRITE_JPEG_QUALITY, 82])
        if not ok:
            raise ValueError("视频帧编码失败")
        encoded = base64.b64encode(jpeg).decode("ascii")
        start = time.perf_counter()
        results = self.analyze_frame(task, frame, timestamp, media_ms, media_index)
        media_timestamp = timestamp if media_ms is None else media_ms
        inference_ms = round((time.perf_counter() - start) * 1000, 2)
        if task.stop.is_set():
            return None
        outputs = {r.increment_id: r.model_dump(mode="json") for r in results}
        primary = outputs[task.request.settings.incrementId]
        with task.lock:
            task.frames += 1
            task.cycle_frames += 1
            task.segment_frames += 1
            task.media_timestamp_ms = media_timestamp
            if media_index is not None:
                task.media_frame_index = media_index
            task.outputs, task.last = outputs, primary
            packet = {"type": "frame", "task_id": task.id, "frame_id": frame_id,
                      "timestamp_ms": timestamp, "media_timestamp_ms": media_timestamp,
                      "cycle_index": task.cycle_index, "cycle_frames": task.cycle_frames,
                      "segment_index": task.segment_index, "seek_seq": task.seek_seq,
                      "segment_frames": task.segment_frames, "segment_start_ms": task.segment_start_ms,
                      "media_frame_index": task.media_frame_index,
                      "width": preview.shape[1], "height": preview.shape[0],
                      "processed_frames": task.frames, "total_frames": task.metadata["frames"],
                      "duration_s": task.metadata["duration_s"], "source_fps": task.metadata["fps"],
                      **task.evidence_status(),
                      "training_capture": task.capture_snapshot(),
                      "speaker_status": task.speaker_snapshot(),
                      "processing_ms": inference_ms, "updated_at": datetime.now(timezone.utc).isoformat(),
                      "output": task.last, "outputs": list(task.outputs.values()), "image_mime": "image/jpeg",
                      "image_base64": encoded}
        return packet


manager = TaskManager()
