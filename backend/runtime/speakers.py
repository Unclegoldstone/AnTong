"""服务器扬声器：稳定设备 ID、每设备有界队列；播放不阻塞推理。"""
import json
import os
import queue
import subprocess
import threading
from collections import OrderedDict
from pathlib import Path
from uuid import uuid4

from common.schemas import SpeakerSettings


class SpeakerError(ValueError):
    pass


class WindowsAudio:
    def __init__(self):
        self.script = Path(__file__).with_name('speaker_bridge.ps1')

    def _launch(self):
        if os.name != 'nt':
            raise SpeakerError('当前扬声器功能仅支持 Windows 后端。')
        executable = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
        return subprocess.Popen(
            [str(executable), '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', str(self.script)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding='utf-8', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

    def call(self, payload, register=None, timeout=120):
        process = self._launch()
        try:
            if register:
                register(process)
            stdout, stderr = process.communicate(json.dumps(payload, ensure_ascii=False), timeout=timeout)
            try:
                result = json.loads(stdout.strip().lstrip('\ufeff'))
            except (ValueError, AttributeError):
                raise SpeakerError('音频服务没有返回有效结果：' + (stderr.strip()[:300] or '请检查设备与中文语音。'))
            if process.returncode or result.get('error'):
                raise SpeakerError(result.get('error') or stderr.strip()[:300] or '音频播放失败。')
            return result
        except subprocess.TimeoutExpired as exc:
            raise SpeakerError('音频操作超时，请检查扬声器和语音服务。') from exc
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate()

    def catalog(self):
        return self.call({'action': 'list'}, timeout=8)

    def speak(self, device_id, text, volume, register):
        self.call({'action': 'speak', 'device_id': device_id, 'text': text, 'volume': volume}, register)


def violation_message(outputs, settings):
    """采样帧产生一次 PPE 提醒；火烟只消费新增确认，不消费累计次数。"""
    messages = []
    for output in outputs:
        if not output.sampled:
            continue
        if output.increment_id == 'increment_001_ppe':
            values = {m.key: m.value for m in output.statistics if m.scope == 'current_frame'}
            if values.get('no_hardhat', 0) > 0:
                messages.append(settings.helmet_text)
            if values.get('no_safety_vest', 0) > 0:
                messages.append(settings.vest_text)
        elif output.increment_id == 'increment_003_danger_area':
            if any(a.kind == 'intrusion' for a in output.alarms):
                messages.append(settings.intrusion_text)
        elif output.increment_id == 'increment_002_fire_smoke':
            kinds = {a.kind for a in output.alarms}
            if 'fire' in kinds:
                messages.append(settings.fire_text)
            if 'smoke' in kinds:
                messages.append(settings.smoke_text)
    return '。'.join(dict.fromkeys(messages))


class SpeakerService:
    def __init__(self, driver=None, queue_limit=16):
        self.driver = driver or WindowsAudio()
        self.queue_limit = queue_limit
        self.lock = threading.RLock()
        self.jobs = OrderedDict()
        self.queues = {}
        self.threads = []
        self.processes = {}
        self.closed = False

    def catalog(self):
        data = self.driver.catalog()
        return {'supported': True, **data}

    def validate(self, settings: SpeakerSettings):
        if settings.enabled and not any(d['id'] == settings.device_id for d in self.catalog()['devices']):
            raise SpeakerError('所选扬声器不可用，请刷新设备列表并重新选择。')

    def submit(self, settings, text, task_id=None):
        if not settings.enabled or not text:
            return None
        with self.lock:
            if self.closed:
                raise SpeakerError('扬声器服务已关闭。')
            device = settings.device_id
            if device not in self.queues:
                if len(self.queues) >= 32:
                    raise SpeakerError('扬声器会话数量已达上限，请重启后端释放离线设备。')
                pending = self.queues[device] = queue.Queue(maxsize=self.queue_limit)
                worker = threading.Thread(target=self._worker, args=(pending,), daemon=True, name='speaker-output')
                self.threads.append(worker)
                worker.start()
            job_id = uuid4().hex
            job = {'id': job_id, 'task_id': task_id, 'device_id': device, 'text': text,
                   'volume': settings.volume, 'status': 'queued', 'error': None}
            self.jobs[job_id] = job
            try:
                self.queues[device].put_nowait(job_id)
            except queue.Full:
                del self.jobs[job_id]
                raise SpeakerError('该扬声器播报队列已满，本次提醒未入队。')
            # 只清理完成的历史，不丢弃仍在排队的任务。
            for key in list(self.jobs):
                if len(self.jobs) <= 200:
                    break
                if self.jobs[key]['status'] in {'completed', 'failed', 'cancelled'}:
                    del self.jobs[key]
            return dict(job)

    def _worker(self, pending):
        while True:
            try:
                key = pending.get(timeout=.25)
            except queue.Empty:
                if self.closed:
                    return
                continue
            try:
                with self.lock:
                    job = self.jobs.get(key)
                    if not job or job['status'] != 'queued':
                        continue
                    job['status'] = 'speaking'

                def register(process):
                    with self.lock:
                        if job['status'] == 'cancelled' or self.closed:
                            process.terminate()
                        else:
                            self.processes[key] = process

                self.driver.speak(job['device_id'], job['text'], job['volume'], register)
                with self.lock:
                    if job['status'] != 'cancelled':
                        job['status'] = 'completed'
            except Exception as exc:
                with self.lock:
                    if job and job['status'] != 'cancelled':
                        job['status'], job['error'] = 'failed', str(exc)
            finally:
                with self.lock:
                    self.processes.pop(key, None)
                pending.task_done()

    def get(self, key):
        with self.lock:
            return dict(self.jobs[key])

    def cancel_task(self, task_id):
        with self.lock:
            for key, job in self.jobs.items():
                if job['task_id'] == task_id and job['status'] in {'queued', 'speaking'}:
                    job['status'] = 'cancelled'
                    process = self.processes.get(key)
                    if process and process.poll() is None:
                        process.terminate()

    def close(self):
        with self.lock:
            self.closed = True
            for key, job in self.jobs.items():
                if job['status'] in {'queued', 'speaking'}:
                    job['status'] = 'cancelled'
            for process in self.processes.values():
                if process.poll() is None:
                    process.terminate()
        for worker in self.threads:
            worker.join(timeout=2)


speakers = SpeakerService()
