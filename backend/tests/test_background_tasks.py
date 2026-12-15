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

    def test_inference_failure_retries_only_affected_camera_and_preserves_history(self):
        fault = threading.Event()
        original = self.detector.infer

        def infer(*args, **kwargs):
            if kwargs['camera_id'] == 'camera-input' and fault.is_set():
                raise RuntimeError('worker failed for rtsp://user:secret@example.invalid/live')
            output = original(*args, **kwargs)
            if output.frame_id == 0:
                output.alarms = [AlarmRecord(id='', kind='fire', event_id=1,
                                             timestamp_ms=output.timestamp_ms, first_detected_ms=output.timestamp_ms)]
            return output

        with patch.object(self.detector, 'infer', infer), patch('runtime.manager.TASK_RETRY_DELAYS', (.02,)):
            task = self.start_camera()
            other = self.start_camera('other-input')
            self.wait_until(lambda: task.latest_packet is not None and other.latest_packet is not None)
            worker, session, other_session = task.worker, task.tracking_session, other.tracking_session
            fault.set()
            self.wait_until(lambda: task.snapshot()['task_retry_attempt'] > 0)
            retry = task.snapshot()
            self.assertEqual(retry['status'], 'running')
            self.assertEqual(retry['reconnect_attempt'], 0)
            self.assertTrue(retry['task_retry_error'])
            self.assertNotIn('secret', json.dumps(retry))
            self.assertIsNone(task.latest_packet)
            self.assertTrue(session['closed'])
            self.assertIs(self.start_camera(), task)
            self.assertIs(task.worker, worker)
            other_count = other.frames
            self.wait_until(lambda: other.frames > other_count)
            self.assertIs(other.tracking_session, other_session)
            self.assertEqual(other.snapshot()['task_retry_attempt'], 0)

            fault.clear()
            self.wait_until(lambda: task.latest_packet is not None and not task.snapshot()['task_retry_attempt'])
            recovered = task.snapshot()
            self.assertIsNone(recovered['task_retry_error'])
            self.assertEqual(recovered['task_retry_delay_s'], 0)
            self.assertIsNot(task.tracking_session, session)
            self.assertGreater(recovered['processed_frames'], retry['processed_frames'])
            self.assertGreater(recovered['violation_records'], retry['violation_records'])
            self.assertEqual(recovered['alarm_counts']['fire'], 1)
            self.assertEqual(recovered['alarm_records'], retry['alarm_records'])
            self.assertEqual(task.latest_packet['task_id'], retry['id'])
            self.assertGreater(task.latest_packet['segment_index'], 1)

    def test_persistent_analysis_failure_backs_off_and_stop_interrupts_wait(self):
        task = self.manager.create(self.camera_request())
        attempts = []

        def fail(*args, **kwargs):
            state = task.snapshot()
            attempts.append((state['task_retry_attempt'], state['task_retry_delay_s']))
            raise ValueError('simulated inference failure')

        with patch.object(self.detector, 'infer', fail), patch('runtime.manager.TASK_RETRY_DELAYS', (.01, .02, 30)):
            self.manager.start(task)
            self.wait_until(lambda: task.snapshot()['task_retry_attempt'] == 3)
            self.assertEqual(attempts, [(0, 0), (1, .01), (2, .02)])
            self.assertEqual(task.snapshot()['task_retry_delay_s'], 30)
            self.assertEqual(task.frames, 0)
            self.assertFalse(task.done.is_set())
            started = time.monotonic()
            self.manager.stop_task(task)
            self.assertLess(time.monotonic() - started, 2)
        self.assertTrue(task.done.is_set())
        self.assertFalse(task.worker.is_alive())
        self.assertEqual((task.status, task.reason), ('finished', 'stopped'))
        self.assertEqual(task.snapshot()['task_retry_attempt'], 0)
        self.assertFalse(task.sessions)
        self.assertTrue(all(camera.released for camera in FakeCamera.instances))
        self.assertEqual(len(attempts), 3)

    def test_file_retries_the_failed_frame_without_skipping_or_duplicating_evidence(self):
        task = self.manager.create(self.video_request())
        original = self.detector.infer
        seen = []

        def fail_once(frame, **kwargs):
            # The fixture encodes the frame number as a grey level, independent of task counters.
            seen.append((kwargs['frame_id'], round(float(frame.mean()) / 15)))
            if len(seen) == 5:
                raise RuntimeError('temporary model error')
            return original(frame, **kwargs)

        with patch.object(self.detector, 'infer', fail_once), patch('runtime.manager.TASK_RETRY_DELAYS', (.01,)):
            self.manager.start(task)
            self.assertTrue(task.done.wait(5))
        self.assertEqual((task.status, task.reason), ('finished', 'eof'))
        self.assertEqual(seen, [(n, n) for n in [*range(5), *range(4, 12)]])
        self.assertEqual((task.frames, task.violation_records, task.media_frame_index), (12, 12, 11))
        saved = self.manager.evidence.save.call_args_list
        self.assertEqual([round(call.args[3] / 100) for call in saved], list(range(12)))
        self.assertEqual(task.snapshot()['task_retry_attempt'], 0)

    def test_file_reopens_at_failed_index_and_encoding_retry_does_not_duplicate_evidence(self):
        task = self.manager.create(self.video_request())
        original_open = self.manager.open_at
        original_encode = cv2.imencode
        reopened = []
        encoded = []

        def interrupted_open(*args, **kwargs):
            cap, pending = original_open(*args, **kwargs)
            reopened.append(pending[1])
            if len(reopened) == 1:
                reader = Mock(wraps=cap)
                reader.read.side_effect = (cap.read() if i < 2 else (False, None) for i in range(3))
                return reader, pending
            return cap, pending

        def fail_encode_once(ext, frame, *args):
            encoded.append(round(float(frame.mean()) / 15))
            if len(encoded) == 6:
                return False, None
            return original_encode(ext, frame, *args)

        with patch.object(self.manager, 'open_at', interrupted_open), \
                patch('runtime.manager.cv2.imencode', fail_encode_once), \
                patch('runtime.manager.TASK_RETRY_DELAYS', (.01,)):
            self.manager.start(task)
            self.assertTrue(task.done.wait(5))
        self.assertEqual(reopened, [0, 3])
        self.assertEqual(encoded, [*range(6), *range(5, 12)])
        self.assertEqual((task.frames, task.violation_records, task.reason), (12, 12, 'eof'))
        saved = self.manager.evidence.save.call_args_list
        self.assertEqual([round(call.args[3] / 100) for call in saved], list(range(12)))

    def test_observer_sees_analysis_retry_and_recovery_without_acknowledging_old_frame(self):
        import asyncio
        from api import routes

        with patch('runtime.manager.TASK_RETRY_DELAYS', (.05,)), patch('api.routes.asyncio.wait_for', inline_wait):
            task = self.start_camera()
            self.wait_until(lambda: task.latest_packet is not None)
            observer = FakeObserver()

            faults = iter((True, False))

            async def withhold_ack():
                fault = next(faults, None)
                if fault is None:
                    raise WebSocketDisconnect(code=1001)
                self.detector.fail = fault
                if fault:
                    self.wait_until(lambda: task.snapshot()['task_retry_attempt'] > 0)
                else:
                    self.wait_until(lambda: not task.snapshot()['task_retry_attempt'] and task.latest_packet is not None)
                raise asyncio.TimeoutError()

            observer.receive_json = withhold_ack
            run_immediate(routes.observe_background(observer, task))
            self.assertEqual([m['type'] for m in observer.messages], ['task', 'frame', 'task', 'task'])
            states = [m['task'] for m in observer.messages if m['type'] == 'task']
            self.assertEqual([bool(s['task_retry_attempt']) for s in states], [False, True, False])
            self.assertTrue(all(s['reconnect_attempt'] == 0 and s['status'] == 'running' for s in states))

    def test_invalid_rtsp_port_rejected_before_scheduling(self):
        request = self.camera_request()
        bad = request.model_copy(update={'stream_url': type(request.stream_url)('rtsp://user:secret@camera:99999/live')})
        with self.assertRaisesRegex(ValueError, '端口') as error:
            self.manager.create(bad)
        self.assertNotIn('secret', str(error.exception))
        self.assertEqual(self.manager.list_tasks(), [])

    def test_failed_first_connection_retries_at_capped_intervals_until_a_real_frame(self):
        task = self.manager.create(self.camera_request())
        failed = Mock()
        failed.read.side_effect = [None, ValueError('decode failure: secret')]
        good = FakeCamera('test')
        failures = [OSError('secret')] * 5 + [failed, failed]
        delays = []

        def wait(delay):
            delays.append(delay)
            snapshot, = self.manager.list_tasks()
            self.assertEqual(snapshot['id'], task.id)
            self.assertEqual(snapshot['reconnect_attempt'], len(delays))
            self.assertNotIn('secret', json.dumps(snapshot))
            return False

        with patch('runtime.manager.NetworkCamera', side_effect=[*failures, good]), \
                patch.object(task.stop, 'wait', wait):
            packet = self.manager.next_frame(task)
        self.assertEqual(delays, [1, 2, 4, 8, 16, 30, 30])
        self.assertEqual(failed.release.call_count, 2)
        self.assertEqual(task.snapshot()['reconnect_attempt'], 0)
        self.assertEqual((packet['segment_index'], packet['frame_id']), (1, 0))

    def test_disconnect_resets_tracking_but_retains_task_clock_and_alarms(self):
        task = self.manager.create(self.camera_request())
        first, second = Mock(), FakeCamera('test')
        frame = np.zeros((32, 48, 3), np.uint8)
        first.read.side_effect = [frame, OSError('disconnected')]
        original = self.detector.infer

        def alarm(*args, **kwargs):
            output = original(*args, **kwargs)
            output.alarms = [AlarmRecord(id='', kind='intrusion', event_id=1,
                                         timestamp_ms=output.timestamp_ms, first_detected_ms=output.timestamp_ms)]
            output.statistics.append(Metric(key='intrusion_alarm_events', name='alarm', value=1))
            return output

        with patch('runtime.manager.NetworkCamera', side_effect=[first, second]), \
                patch('runtime.manager.CAMERA_RETRY_DELAYS', (.01,)), patch.object(self.detector, 'infer', alarm):
            before = self.manager.next_frame(task)
            after = self.manager.next_frame(task)
        first.release.assert_called_once()
        self.assertEqual(before['task_id'], after['task_id'])
        self.assertEqual((after['segment_index'], after['segment_frames'], after['frame_id']), (2, 1, 1))
        self.assertGreater(after['timestamp_ms'], before['timestamp_ms'])
        self.assertEqual(after['segment_start_ms'], after['timestamp_ms'])
        self.assertEqual(after['violation_records'], 2)
        self.assertEqual(self.detector.closed_sessions[0][1], 'disconnected')
        self.assertEqual(task.tracking_session['seen'], 1)
        self.assertEqual([a['segment_index'] for a in task.alarm_records], [1, 2])
        self.assertEqual(after['output']['statistics'][-1]['value'], 2)
        self.manager.stop_task(task)
        segments = (self.root/'results'/task.id/'segments.jsonl').read_text(encoding='utf-8').splitlines()
        self.assertEqual([json.loads(line)['reason'] for line in segments], ['disconnected', 'stopped'])

    def test_stop_and_shutdown_interrupt_backoff_without_a_new_decoder(self):
        with patch('runtime.manager.NetworkCamera', side_effect=TimeoutError('secret')) as camera, \
                patch('runtime.manager.CAMERA_RETRY_DELAYS', (30,)):
            first = self.start_camera('a')
            second = self.start_camera('b')
            self.wait_until(lambda: first.reconnect_attempt and second.reconnect_attempt)
            self.assertIs(self.start_camera('a'), first)
            started = time.monotonic()
            self.manager.stop_task(first)
            self.manager.shutdown()
            self.assertLess(time.monotonic() - started, 2)
            self.assertEqual(camera.call_count, 2)
            self.assertEqual(self.manager.list_tasks(), [])
            for task in [first, second]:
                self.assertTrue(task.done.is_set())
                self.assertEqual(task.status, 'finished')
                self.assertEqual(task.snapshot()['reconnect_attempt'], 0)

    def test_observer_receives_retry_and_recovery_while_frame_ack_is_paused(self):
        import asyncio
        from api import routes
        disconnect = threading.Event()
        recover = threading.Event()

        class FlakyCamera(FakeCamera):
            def read(self, stop):
                if self is FakeCamera.instances[0] and self.reads:
                    disconnect.wait(2)
                    raise ValueError('lost stream')
                if self is not FakeCamera.instances[0]:
                    recover.wait(2)
                return super().read(stop)

        with patch('runtime.manager.NetworkCamera', FlakyCamera), \
                patch('runtime.manager.CAMERA_RETRY_DELAYS', (.01,)), \
                patch('api.routes.asyncio.wait_for', inline_wait):
            task = self.start_camera()
            self.wait_until(lambda: task.latest_packet is not None)
            observer = FakeObserver()

            async def withhold_ack():
                if not disconnect.is_set():
                    disconnect.set()
                    self.wait_until(lambda: task.reconnect_attempt > 0)
                elif not recover.is_set():
                    recover.set()
                    self.wait_until(lambda: task.frames >= 2)
                else:
                    raise WebSocketDisconnect(code=1001)
                raise asyncio.TimeoutError()

            observer.receive_json = withhold_ack
            run_immediate(routes.observe_background(observer, task))
            self.assertEqual([m['type'] for m in observer.messages], ['task', 'frame', 'task', 'task'])
            self.assertEqual([m['task']['reconnect_attempt'] for m in observer.messages
                              if m['type'] == 'task'], [0, 1, 0])
            self.assertEqual(task.status, 'running')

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
