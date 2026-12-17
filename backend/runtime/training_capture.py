"""按任务暂存完整推理帧，后台保存成对的原图和模型预测。"""
from collections import deque
from copy import deepcopy
from datetime import datetime
import errno
import json
from pathlib import Path
import shutil
import threading
from uuid import uuid4

import cv2

from runtime.violation_store import safe_code


RESERVE_BYTES = 5 * 1024**3
JPEG_QUALITY = 95
# 每路可缓存一轮默认设置下的 1440p 采样帧。大画幅另按字节限制，避免多路积压耗尽内存。
MAX_QUEUE_BYTES = 192 * 1024**2
# 多路采集共用目录。空间检查与落盘串行，避免并发写入耗尽同一份可用空间。
# 编码、推理和状态查询都不占用这把锁。
_WRITE_LOCK = threading.Lock()


def _json_bytes(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2).encode('utf-8')


def _publish(path, data):
    """只在写完后公布文件，不把半张图片或不完整的 JSON 暴露给标注程序。"""
    temp = path.with_name(f'.{uuid4().hex}.tmp')
    try:
        with temp.open('xb') as stream:
            stream.write(data)
        temp.rename(path)
    finally:
        temp.unlink(missing_ok=True)


class TrainingCapture:
    """只在首次采样时启动写入线程。队列同时限制帧数和原始帧总字节数。"""

    def __init__(self, root, source_code, task_id, *, reserve_bytes=RESERVE_BYTES, queue_size=16):
        if queue_size < 1 or reserve_bytes < 0:
            raise ValueError('采集队列长度须为正数，预留空间不能为负数')
        self.root = Path(root)
        self.source_code = safe_code(source_code)
        self.task_id = task_id
        self.reserve_bytes = reserve_bytes
        self.queue_size = queue_size
        self._condition = threading.Condition()
        self._queue = deque()
        self._queue_bytes = 0
        self._worker = None
        self._closed = self._stopped = False
        self._saved = self._pending = self._dropped = self._bytes = 0
        self._error = None

    @property
    def stopped(self):
        with self._condition:
            return self._stopped

    def snapshot(self):
        with self._condition:
            return dict(enabled=True, stopped=self._stopped, saved=self._saved, pending=self._pending,
                        dropped=self._dropped, bytes=self._bytes, error=self._error)

    def abort_submission(self):
        """采集准备失败时停止接收新帧，仍允许已入队的图像写完。"""
        with self._condition:
            self._stopped = self._closed = True
            self._dropped += 1
            self._error = '训练数据采集已停止，无法准备采集帧。请检查内存及模型输出。'
            self._condition.notify_all()

    def submit(self, frame, metadata):
        """不等磁盘或队列空位。解码缓冲区和预测字典在返回后均可被调用方复用。"""
        with self._condition:
            if self._closed or self._stopped:
                return False
            if len(self._queue) >= self.queue_size or self._queue_bytes + frame.nbytes > MAX_QUEUE_BYTES:
                self._dropped += 1
                self._error = '训练数据写入队列已满，部分帧未保存。请检查磁盘写入速度。'
                return False
            if self._worker is None:
                try:
                    worker = threading.Thread(target=self._run, name='training-capture', daemon=True)
                    worker.start()
                    self._worker = worker
                except Exception:
                    self._stopped = True
                    self._dropped += 1
                    self._error = '训练数据采集已停止，无法启动写入线程。'
                    return False
            try:
                self._queue.append((frame.copy(), deepcopy(metadata)))
            except Exception:
                self._dropped += 1
                self._error = '暂存训练数据失败，部分帧未保存。请检查可用内存。'
                return False
            self._pending += 1
            self._queue_bytes += frame.nbytes
            self._condition.notify()
            return True

    def close(self):
        """停止接收新帧，等待已经提交的图片和预测写完。"""
        with self._condition:
            self._closed = True
            self._condition.notify_all()
            worker = self._worker
        if worker is not None:
            worker.join()

    def _run(self):
        while True:
            with self._condition:
                self._condition.wait_for(lambda: self._queue or self._closed)
                if not self._queue:
                    return
                frame, metadata = self._queue.popleft()
                self._queue_bytes -= frame.nbytes
            try:
                size = self._save(frame, metadata)
            except Exception as exc:
                # 后台写入失败时只停止该任务的采集，不中断分析或其他输入源。
                with self._condition:
                    self._stopped = True
                    self._dropped += self._pending
                    self._pending = 0
                    self._queue.clear()
                    self._queue_bytes = 0
                    if isinstance(exc, OSError) and (exc.errno == errno.ENOSPC or getattr(exc, 'winerror', None) == 112):
                        self._error = f'训练数据采集已停止，磁盘空间不足，需预留 {self.reserve_bytes / 1024**3:g} GiB。'
                    else:
                        self._error = '训练数据采集已停止，保存失败。请检查采集目录、磁盘和写入权限。'
                return
            finally:
                # 等待下一轮采样时不持有上一帧。
                del frame, metadata
            with self._condition:
                self._pending -= 1
                self._saved += 1
                self._bytes += size

    def _save(self, frame, metadata):
        ok, image = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
        if not ok:
            raise ValueError('无法编码训练图片')
        captured = datetime.fromisoformat(metadata['captured_at'])
        day = captured.date().isoformat()
        prefix = (f"{captured.strftime('%H-%M-%S-%f')[:-3]}_{safe_code(self.task_id)}"
                  f"_c{int(metadata['cycle_index'])}_s{int(metadata['segment_index'])}_f{int(metadata['frame_id'])}")
        height, width = frame.shape[:2]
        metadata.update(task_id=self.task_id, source_code=self.source_code, width=width, height=height)
        metadata.setdefault('schema_version', 1)
        with _WRITE_LOCK:
            root = self.root.resolve()
            folder = root / self.source_code / day
            images, predictions = folder / 'images', folder / 'predictions'
            for directory in (images, predictions):
                if not directory.resolve().is_relative_to(root):
                    raise ValueError('采集目录超出指定范围')
                directory.mkdir(parents=True, exist_ok=True)
            stem = prefix
            suffix = 1
            while (images / f'{stem}.jpg').exists() or (predictions / f'{stem}.json').exists():
                suffix += 1
                stem = f'{prefix}_{suffix}'
            photo = images / f'{stem}.jpg'
            prediction = predictions / f'{stem}.json'
            metadata['image_path'] = f'images/{photo.name}'
            payload = _json_bytes(metadata)
            size = image.nbytes + len(payload)
            if shutil.disk_usage(folder).free < self.reserve_bytes + size + 16 * 1024:
                raise OSError(errno.ENOSPC, '磁盘可用空间不足')
            manifest = folder / 'metadata.json'
            if not manifest.exists():
                _publish(manifest, _json_bytes(dict(schema_version=1, source_code=self.source_code,
                    date=day, jpeg_quality=JPEG_QUALITY, image='images/{stem}.jpg',
                    prediction='predictions/{stem}.json', annotation_status='unverified')))
            # 以同名预测文件的出现作为一对文件保存完成的标志。
            _publish(photo, image)
            try:
                _publish(prediction, payload)
            except Exception:
                photo.unlink(missing_ok=True)
                raise
            return size
