from task_test_support import frame_packet, completed_packet
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
import cv2
import numpy as np
from fastapi.testclient import TestClient
from common.schemas import IncrementOutput, Metric, TaskRequest
from main import app
from runtime.manager import TaskManager
from runtime.services import IncrementService, ServiceRegistry


class FakeIncrement:
    """仅测试调度协议，不注册到生产增量清单。"""
    def __init__(self, key, barrier=None, fail=False):
        self.key, self.barrier, self.fail = key, barrier, fail

    def create_session(self, settings):
        return {'seen': 0, 'threshold': settings.threshold, 'closed': False}

    def infer(self, frame, *, session, task_id, camera_id, frame_id, timestamp_ms, **kwargs):
        if self.barrier:
            self.barrier.wait(timeout=3)
        if self.fail:
            raise ValueError('test inference failure')
        session['seen'] += 1
        return IncrementOutput(task_id=task_id, camera_id=camera_id, increment_id=self.key,
            frame_id=frame_id, timestamp_ms=timestamp_ms,
            statistics=[Metric(key='count', name='count', value=session['seen'], scope='task_total')], annotations=[])

    def finish_session(self, session, timestamp, reason):
        session['closed'] = True
        return {}


def registry(barrier=None, fail=False):
    result = ServiceRegistry()
    for key in ['test_a', 'test_b']:
        result.register(IncrementService({'id': key}, lambda k=key: FakeIncrement(k, barrier, fail and k == 'test_b')))
    return result


def video(root):
    key = 'a' * 32
    folder = root / 'videos' / key
    folder.mkdir(parents=True)
    writer = cv2.VideoWriter(str(folder / 'source.avi'), cv2.VideoWriter_fourcc(*'MJPG'), 10, (160, 120))
    assert writer.isOpened()
    for i in range(3):
        writer.write(np.full((120, 160, 3), 20 * i, np.uint8))
    writer.release()
    (folder / 'metadata.json').write_text(json.dumps({'stored_name': 'source.avi', 'fps': 10, 'frames': 3, 'duration_s': .3}), encoding='utf-8')
    return key


class SourceServiceTests(unittest.TestCase):
    def test_real_model_shared_by_two_video_tasks(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            root = Path(tmp)
            manager = TaskManager(root)
            source = video(root)
            a = manager.create(TaskRequest(source_id=source, input_id='input-real-a', settings={'incrementId': 'increment_001_ppe', 'snapshotInterval': 0, 'personConfidence': .07}))
            b = manager.create(TaskRequest(source_id=source, input_id='input-real-b', settings={'incrementId': 'increment_001_ppe', 'snapshotInterval': 0, 'personConfidence': .2}))
            for task in [a, b, a, b]:
                packet = manager.next_frame(task)
                self.assertEqual(packet['output']['camera_id'], task.request.input_id)
            self.assertEqual(manager.model().load_count, 1)
            self.assertIsNot(a.tracking_session, b.tracking_session)
            self.assertEqual(a.tracking_session.config['person_confidence'], .07)
            self.assertEqual(b.tracking_session.config['person_confidence'], .2)
            manager.finish(a, 'stopped'); manager.finish(b, 'stopped')

    def test_two_increments_parallel_and_task_isolation(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            root = Path(tmp)
            services = registry(threading.Barrier(2))
            manager = TaskManager(root, services)
            source = video(root)
            request = TaskRequest(source_id=source, input_id='input-one', settings={'incrementId': 'test_a'},
                algorithms=[{'incrementId': 'test_a'}, {'incrementId': 'test_b', 'threshold': .7}])
            a, b = manager.create(request), manager.create(request.model_copy(update={'input_id': 'input-two'}))
            first = manager.next_frame(a)
            second = manager.next_frame(b)
            self.assertEqual(len(first['outputs']), 2)
            self.assertTrue(all(o['frame_id'] == 0 and o['camera_id'] == 'input-one' for o in first['outputs']))
            self.assertTrue(all(o['statistics'][0]['value'] == 1 for o in second['outputs']))
            self.assertIsNot(a.sessions['test_a'], b.sessions['test_a'])
            self.assertEqual(a.sessions['test_b']['threshold'], .7)
            self.assertIs(services.get('test_a').model(), services.get('test_a').model())
            manager.finish(a, 'stopped'); manager.finish(b, 'stopped')
            self.assertFalse(a.sessions)

    def test_loop_monotonic_frames_new_sessions_and_round_summary(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            root = Path(tmp)
            manager = TaskManager(root, registry())
            task = manager.create(TaskRequest(source_id=video(root), loop=True, settings={'incrementId': 'test_a'}))
            frames = [manager.next_frame(task) for _ in range(3)]
            old = task.sessions['test_a']
            frames.append(manager.next_frame(task))
            self.assertTrue(old['closed'])
            self.assertIsNot(old, task.sessions['test_a'])
            self.assertEqual([p['frame_id'] for p in frames], [0, 1, 2, 3])
            self.assertEqual([p['cycle_index'] for p in frames], [1, 1, 1, 2])
            self.assertEqual(frames[3]['cycle_frames'], 1)
            self.assertEqual(frames[3]['media_timestamp_ms'], 0)
            self.assertGreater(frames[3]['timestamp_ms'], frames[2]['timestamp_ms'])
            self.assertEqual(frames[3]['output']['statistics'][0]['value'], 1)
            self.assertEqual(frames[3]['output']['statistics'][0]['scope'], 'cycle_total')
            summaries = (root / 'results' / task.id / 'cycles.jsonl').read_text(encoding='utf-8').splitlines()
            self.assertEqual(json.loads(summaries[0])['frames'], 3)
            manager.finish(task, 'stopped')

    def test_non_loop_and_partial_failure_not_published(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            root = Path(tmp)
            manager = TaskManager(root, registry())
            source = video(root)
            task = manager.create(TaskRequest(source_id=source, settings={'incrementId': 'test_a'}))
            for _ in range(3): manager.next_frame(task)
            self.assertIsNone(manager.next_frame(task))
            manager.finish(task)
            failing = TaskManager(root, registry(fail=True))
            task = failing.create(TaskRequest(source_id=source, settings={'incrementId': 'test_a'}, algorithms=[{'incrementId': 'test_a'}, {'incrementId': 'test_b'}]))
            with self.assertRaises(ValueError): failing.next_frame(task)
            self.assertEqual(task.frames, 0)
            self.assertIsNone(task.last)
            failing.finish(task, 'error', 'test inference failure')
            self.assertFalse(task.sessions)

    def test_loop_websocket_and_request_validation(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            root = Path(tmp)
            manager = TaskManager(root, registry())
            source = video(root)
            with patch('api.routes.manager', manager), TestClient(app) as client:
                request = {'source_id': source, 'loop': True, 'settings': {'incrementId': 'test_a'}}
                task_id = client.post('/api/v1/tasks', json=request).json()['id']
                with client.websocket_connect(f'/api/v1/tasks/{task_id}/stream') as ws:
                    for i in range(5):
                        packet = frame_packet(ws)
                        self.assertEqual(packet['type'], 'frame')
                        if i == 4: client.post(f'/api/v1/tasks/{task_id}/stop')
                        ws.send_json({'type': 'ack', 'frame_id': packet['frame_id'], 'seek_seq': packet.get('seek_seq', 0)})
                    self.assertEqual(completed_packet(ws)['reason'], 'stopped')
                self.assertEqual(client.post('/api/v1/tasks', json={**request, 'settings': {'incrementId': 'unknown'}}).status_code, 400)
                duplicate = {**request, 'algorithms': [{'incrementId': 'test_a'}, {'incrementId': 'test_a'}]}
                self.assertEqual(client.post('/api/v1/tasks', json=duplicate).status_code, 422)
                self.assertGreaterEqual(manager.get(task_id).cycle_index, 2)
