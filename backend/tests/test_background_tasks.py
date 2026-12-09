"""Background task lifecycle tests; no real camera, model weights, or network.

Run with a temporary ANTONG_DATA_DIR and common.config.ROOT when importing the
application in a restricted environment, to isolate the module-level manager.
"""
import json
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

import cv2
import numpy as np
from fastapi import HTTPException, WebSocketDisconnect

from common.schemas import AlarmRecord, IncrementOutput, Metric, TaskRequest
from runtime.manager import TaskManager
from runtime.services import IncrementService, ServiceRegistry


KEY = 'test_background'


class FakeDetector:
    def __init__(self):
        self.closed_sessions = []
        self.fail = False

    def create_session(self, settings):
        return {'seen': 0, 'closed': False}

    def infer(self, frame, *, session, task_id, camera_id, frame_id, timestamp_ms, **kwargs):
        if self.fail:
            raise ValueError('simulated inference failure')
        session['seen'] += 1
        return IncrementOutput(
            task_id=task_id, camera_id=camera_id, increment_id=KEY,
            frame_id=frame_id, timestamp_ms=timestamp_ms,
            statistics=[Metric(key='count', name='count', value=session['seen'])],
            annotations=[],
        )

    def finish_session(self, session, timestamp, reason):
        session['closed'] = True
        self.closed_sessions.append((session, reason))
        return {}


class FakeCamera:
    instances = []

    def __init__(self, url):
        self.released = False
        self.reads = 0
        self.__class__.instances.append(self)

    def read(self, stop):
        if stop.is_set():
            return None
        self.reads += 1
        return np.full((32, 48, 3), self.reads % 255, np.uint8)

    def release(self):
        self.released = True


class FakeObserver:
    """Disconnect after observing the current packet, without using sockets."""
    def __init__(self, control=None):
        self.headers = {'origin': 'http://127.0.0.1:5173'}
        self.messages = []
        self.control = control
        self.accepted = False
        self.closed = False

    async def accept(self):
        self.accepted = True

    async def send_json(self, message):
        self.messages.append(message)

    async def receive_json(self):
        if self.control is not None:
            control, self.control = self.control, None
            return control
        raise WebSocketDisconnect(code=1001)

    async def close(self, **kwargs):
        self.closed = True


async def inline_wait(awaitable, timeout=None):
    return await awaitable


async def inline_thread(function, *args, **kwargs):
    return function(*args, **kwargs)


def run_immediate(coroutine):
    # These handlers only await our immediate websocket and thread stubs;
    # no event loop is needed, avoiding unrelated Windows socketpair issues.
    try:
        coroutine.send(None)
    except StopIteration as result:
        return result.value
    finally:
        coroutine.close()
    raise AssertionError('Unexpected asynchronous suspension in observer test')


class BackgroundTaskTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='antong-background-test-')
        self.root = Path(self.temp.name)
        self.detector = FakeDetector()
        self.registry = ServiceRegistry()
        self.registry.register(IncrementService({'id': KEY, 'version': 'test'}, lambda: self.detector))
        self.manager = TaskManager(self.root, self.registry, ocr=Mock())
        self.manager.evidence.save = Mock(return_value=['test-evidence'])
        FakeCamera.instances = []
        self.camera_patch = patch('runtime.manager.NetworkCamera', FakeCamera)
        self.camera_patch.start()
        self.addCleanup(self.cleanup_background)

    def cleanup_background(self):
        self.manager.shutdown()
        self.camera_patch.stop()
        self.registry._executor.shutdown(wait=True, cancel_futures=True)
        self.temp.cleanup()

    def wait_until(self, predicate, timeout=3):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(.01)
        self.fail('Background task condition was not reached within timeout')

    def camera_request(self, input_id='camera-input'):
        return TaskRequest(
            source_type='camera', source_id='network-test', input_id=input_id,
            stream_url='rtsp://user:secret@example.invalid:554/Streaming/Channels/102',
            record_violations=True, settings={'incrementId': KEY, 'sampleFps': 25},
        )

    def start_camera(self, input_id='camera-input'):
        task = self.manager.create(self.camera_request(input_id))
        self.manager.start(task)
        return task

    def video_request(self, loop=False):
        key = 'a' * 32
        folder = self.root / 'videos' / key
        folder.mkdir(parents=True, exist_ok=True)
        video_path = folder / 'source.avi'
        writer = cv2.VideoWriter(str(video_path), cv2.VideoWriter_fourcc(*'MJPG'), 10, (48, 32))
        self.assertTrue(writer.isOpened())
        for index in range(12):
            writer.write(np.full((32, 48, 3), index * 15, np.uint8))
        writer.release()
        (folder / 'metadata.json').write_text(json.dumps({
            'stored_name': 'source.avi', 'fps': 10, 'frames': 12, 'duration_s': 1.2,
        }), encoding='utf-8')
        return TaskRequest(
            source_id=key, input_id='video-input', loop=loop,
            record_violations=True, settings={'incrementId': KEY, 'sampleFps': 25},
        )

    def test_unobserved_rtsp_task_keeps_analyzing_and_recording(self):
        task = self.start_camera()
        self.wait_until(lambda: task.frames >= 4)
        self.assertEqual(task.status, 'running')
        self.assertTrue(task.background)
        self.assertFalse(task.attached)
        self.assertGreaterEqual(self.manager.evidence.save.call_count, 4)
        self.assertGreaterEqual(task.violation_records, 4)
        with task.lock:
            self.assertEqual(task.latest_packet['frame_id'], task.frames - 1)
        snapshot = task.snapshot()
        self.assertEqual(snapshot['input_id'], 'camera-input')
        self.assertEqual(snapshot['source_type'], 'camera')
        self.assertNotIn('secret', json.dumps(snapshot))

    def test_concurrent_start_for_same_input_is_idempotent(self):
        request = self.camera_request()
        def start_again(_):
            task = self.manager.create(request.model_copy(deep=True))
            self.manager.start(task)
            return task
        with ThreadPoolExecutor(max_workers=6) as pool:
            tasks = list(pool.map(start_again, range(6)))
        self.assertEqual(len({task.id for task in tasks}), 1)
        self.wait_until(lambda: tasks[0].frames >= 2)
        self.assertEqual(len(FakeCamera.instances), 1)
        self.assertEqual(len(self.manager.tasks), 1)

    def test_stop_releases_capture_and_finishes_sessions_without_observer(self):
        task = self.start_camera()
        self.wait_until(lambda: task.frames >= 2)
        self.manager.stop_task(task)
        self.wait_until(lambda: task.done.is_set())
        self.assertEqual(task.status, 'finished')
        self.assertEqual(task.reason, 'stopped')
        self.assertFalse(task.worker.is_alive())
        self.assertTrue(FakeCamera.instances[0].released)
        self.assertFalse(task.sessions)
        self.assertTrue(self.detector.closed_sessions)
        count = task.frames
        time.sleep(.08)
        self.assertEqual(task.frames, count)
        self.assertTrue((self.root / 'results' / task.id / 'summary.json').is_file())

    def test_shutdown_stops_all_background_inputs(self):
        first = self.start_camera('first')
        second = self.start_camera('second')
        self.wait_until(lambda: first.frames >= 1 and second.frames >= 1)
        self.manager.shutdown()
        self.assertTrue(first.done.is_set())
        self.assertTrue(second.done.is_set())
        self.assertFalse(first.worker.is_alive())
        self.assertFalse(second.worker.is_alive())
        self.assertTrue(all(camera.released for camera in FakeCamera.instances))

    def test_background_failure_is_reported_and_capture_released(self):
        task = self.start_camera()
        self.wait_until(lambda: task.frames >= 1)
        self.detector.fail = True
        self.wait_until(lambda: task.done.is_set())
        self.assertEqual(task.status, 'error')
        self.assertIn('simulated inference failure', task.error)
        self.assertTrue(FakeCamera.instances[0].released)
        self.assertFalse(task.sessions)

    def test_file_runs_at_playback_rate_without_client(self):
        task = self.manager.create(self.video_request())
        started = time.monotonic()
        self.manager.start(task)
        self.wait_until(lambda: task.done.is_set(), timeout=4)
        self.assertEqual(task.status, 'finished')
        self.assertEqual(task.reason, 'eof')
        self.assertEqual(task.frames, 12)
        self.assertGreater(time.monotonic() - started, .75)

    def test_file_pause_and_seek_are_independent_of_observer(self):
        task = self.manager.create(self.video_request(loop=True))
        self.manager.start(task)
        self.wait_until(lambda: task.frames >= 2)
        # The manager owns the state; no client receive/ACK loop is involved.
        self.manager.set_paused(task, True)
        paused_count = task.frames
        time.sleep(.2)
        self.assertEqual(task.frames, paused_count)
        seeked = self.manager.seek(task, 500, task.seek_seq + 1, paused=True)
        self.assertEqual(seeked['media_frame_index'], 5)
        self.assertTrue(task.paused)
        self.wait_until(lambda: task.frames == paused_count + 1)
        self.assertEqual(task.latest_packet['media_frame_index'], 5)
        time.sleep(.2)
        self.assertEqual(task.frames, paused_count + 1)
        self.manager.set_paused(task, False)
        self.wait_until(lambda: task.frames > paused_count + 1)

    def test_local_browser_camera_is_not_marked_background(self):
        request = TaskRequest(source_type='camera', source_id='local-device', input_id='local-input', settings={'incrementId': KEY})
        task = self.manager.create(request)
        self.manager.start(task)
        self.assertFalse(task.background)
        self.assertEqual(task.frames, 0)
        self.manager.stop_task(task)
        self.assertEqual(task.status, 'finished')

    def test_viewer_disconnect_and_reconnect_do_not_stop_background_analysis(self):
        from api import routes
        task = self.start_camera()
        self.wait_until(lambda: task.frames >= 2)
        first = FakeObserver()
        with patch('api.routes.manager', self.manager), patch('api.routes.asyncio.wait_for', inline_wait):
            run_immediate(routes.observe_background(first, task))
        self.assertTrue(first.accepted)
        self.assertTrue(first.closed)
        self.assertEqual(first.messages[0]['type'], 'task')
        self.assertTrue(any(message['type'] == 'frame' for message in first.messages))
        detached_count = task.frames
        self.wait_until(lambda: task.frames > detached_count)
        self.assertEqual(task.status, 'running')
        second = FakeObserver()
        with patch('api.routes.manager', self.manager), patch('api.routes.asyncio.wait_for', inline_wait):
            run_immediate(routes.observe_background(second, task))
        self.assertEqual(second.messages[0]['task']['id'], task.id)
        self.assertGreater(second.messages[0]['task']['processed_frames'], detached_count)
        self.assertEqual(len(FakeCamera.instances), 1)
        self.assertEqual(task.status, 'running')

    def test_invalid_viewer_command_cannot_stop_producer(self):
        from api import routes
        task = self.start_camera()
        self.wait_until(lambda: task.frames >= 1)
        observer = FakeObserver(control={'type': 'invalid-test-command'})
        with patch('api.routes.manager', self.manager), patch('api.routes.asyncio.wait_for', inline_wait):
            run_immediate(routes.observe_background(observer, task))
        self.assertTrue(observer.closed)
        self.assertTrue(any(message['type'] == 'viewer_error' for message in observer.messages))
        frames = task.frames
        self.wait_until(lambda: task.frames > frames)

    def test_task_api_start_and_discovery_reuse_running_input(self):
        from api import routes
        request = self.camera_request()
        with patch('api.routes.manager', self.manager):
            started = routes.create_task(request)
            repeated = routes.create_task(request.model_copy(deep=True))
            self.assertEqual(started['id'], repeated['id'])
            self.assertTrue(started['background'])
            task = self.manager.get(started['id'])
            self.wait_until(lambda: task.frames >= 1)
            active = routes.list_tasks(active_only=True)['items']
            self.assertEqual(len(active), 1)
            self.assertEqual(active[0]['input_id'], 'camera-input')
            self.assertEqual(active[0]['id'], task.id)
            self.assertNotIn('secret', json.dumps(active))
            stopped = routes.stop(task.id)
            self.assertTrue(stopped['ok'])
            self.assertEqual(routes.list_tasks(active_only=True)['items'], [])

    def test_local_camera_disconnect_still_releases_browser_owned_task(self):
        from api import routes
        task = self.manager.create(TaskRequest(
            source_type='camera', source_id='local-device', input_id='local-input',
            settings={'incrementId': KEY},
        ))
        observer = FakeObserver()
        with patch('api.routes.manager', self.manager), \
                patch('api.routes.asyncio.wait_for', inline_wait), \
                patch('api.routes.asyncio.to_thread', inline_thread):
            run_immediate(routes.stream(observer, task.id))
        self.assertEqual(task.status, 'finished')
        self.assertEqual(task.reason, 'disconnected')
        self.assertFalse(task.background)

    def test_long_running_alarm_memory_is_bounded_but_history_is_complete(self):
        task = self.manager.create(self.camera_request())
        for begin in range(0, 4200, 200):
            output = IncrementOutput(
                task_id=task.id, camera_id='camera-input', increment_id='increment_002_fire_smoke',
                frame_id=begin, timestamp_ms=begin, statistics=[], annotations=[],
                alarms=[AlarmRecord(id='', kind='fire', event_id=index,
                                    timestamp_ms=index, first_detected_ms=index)
                        for index in range(begin, begin + 200)],
            )
            self.manager.record_alarms(task, [output], begin, '2026-12-09T12:00:00+08:00')
        self.assertEqual(len(task.alarm_records), 500)
        self.assertEqual(task.alarm_records[0]['event_id'], 3700)
        self.assertEqual(task.alarm_records[-1]['event_id'], 4199)
        self.assertEqual(len(task.alarm_ids), 4096)
        self.assertEqual(len(task.alarm_id_order), 4096)
        self.assertEqual(task.alarm_counts['fire'], 4200)
        # A duplicate in the retained window must not append to the full log.
        output.alarms = [output.alarms[-1], output.alarms[-1].model_copy(deep=True)]
        self.manager.record_alarms(task, [output], 4200, '2026-12-09T12:00:00+08:00')
        path = self.root / 'results' / task.id / 'alarms.jsonl'
        records = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
        self.assertEqual(len(records), 4200)
        self.assertEqual([record['event_id'] for record in records], list(range(4200)))
        self.assertEqual(task.snapshot()['alarm_counts']['fire'], 4200)
        self.assertEqual(len(task.snapshot()['alarm_records']), 500)

    def test_alarm_download_streams_only_initial_complete_prefix(self):
        from api import routes
        task = self.manager.create(self.camera_request())
        folder = self.root / 'results' / task.id
        folder.mkdir(parents=True)
        path = folder / 'alarms.jsonl'
        initial = b'{"event":1}\n' * 16000
        path.write_bytes(initial)
        def capture(content, **kwargs):
            return {'content': content, **kwargs}
        with patch('api.routes.manager', self.manager), patch('api.routes.StreamingResponse', capture):
            response = routes.alarm_history(task.id)
        with path.open('ab') as output:
            output.write(b'{"event":2}\n')
        blocks = list(response['content'])
        self.assertGreater(len(blocks), 1)
        self.assertTrue(all(0 < len(block) <= 65536 for block in blocks))
        self.assertEqual(b''.join(blocks), initial)
        self.assertEqual(response['headers']['Content-Length'], str(len(initial)))
        self.assertEqual(response['media_type'], 'application/x-ndjson')

    def test_alarm_download_reports_no_history(self):
        from api import routes
        task = self.manager.create(self.camera_request())
        with patch('api.routes.manager', self.manager), self.assertRaises(HTTPException) as error:
            routes.alarm_history(task.id)
        self.assertEqual(error.exception.status_code, 404)
