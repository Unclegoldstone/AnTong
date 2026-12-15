from task_test_support import ppe_registry
import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from fastapi.testclient import TestClient
from common.schemas import TaskRequest
from main import app
from runtime.manager import TaskManager


def image():
    ok, data = cv2.imencode('.jpg', np.zeros((240, 320, 3), np.uint8))
    assert ok
    return base64.b64encode(data).decode('ascii')


class CameraTests(unittest.TestCase):
    def test_camera_websocket_and_stop(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            manager = TaskManager(tmp, ppe_registry())
            with patch('api.routes.manager', manager), TestClient(app) as client:
                response = client.post('/api/v1/tasks', json={
                    'source_id': 'local-test', 'source_type': 'camera',
                    'settings': {'incrementId': 'increment_001_ppe', 'snapshotInterval': 0}})
                self.assertEqual(response.status_code, 200, response.text)
                task_id = response.json()['id']
                with client.websocket_connect(f'/api/v1/tasks/{task_id}/stream') as ws:
                    for i in range(3):
                        ws.send_json({'type': 'camera_frame', 'frame_id': i,
                                      'timestamp_ms': i * 400, 'image_base64': image()})
                        packet = ws.receive_json()
                        self.assertEqual(packet['type'], 'frame', packet)
                        self.assertEqual(packet['frame_id'], i)
                        self.assertEqual(packet['output']['timestamp_ms'], i * 400)
                        self.assertEqual(packet['total_frames'], 0)
                        self.assertTrue(packet['image_base64'])
                    ws.send_json({'type': 'stop'})
                    done = ws.receive_json()
                    self.assertEqual(done['type'], 'complete', done)
                    self.assertEqual(done['reason'], 'stopped')
                self.assertEqual(manager.get(task_id).frames, 3)
                self.assertIsNone(manager.get(task_id).tracking_session)

    def test_local_camera_recovers_one_failed_frame_without_duplicate_upload(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = TaskManager(tmp, ppe_registry())
            task = manager.create(TaskRequest(source_id='local-test', source_type='camera',
                                               settings={'incrementId': 'increment_001_ppe'}))
            model = manager.model()
            original = model.infer
            calls = []

            def fail_once(*args, **kwargs):
                calls.append(kwargs['frame_id'])
                if len(calls) == 1:
                    raise RuntimeError('temporary detector failure')
                return original(*args, **kwargs)

            with patch('api.routes.manager', manager), TestClient(app) as client, \
                    patch('runtime.manager.TASK_RETRY_DELAYS', (.03,)), patch.object(model, 'infer', fail_once):
                with client.websocket_connect(f'/api/v1/tasks/{task.id}/stream') as ws:
                    ws.send_json({'type': 'camera_frame', 'frame_id': 0, 'timestamp_ms': 0, 'image_base64': image()})
                    self.assertEqual(ws.receive_json()['task']['task_retry_attempt'], 1)
                    self.assertEqual(ws.receive_json()['task']['task_retry_attempt'], 0)
                    self.assertEqual(ws.receive_json()['frame_id'], 0)
                    ws.send_json({'type': 'camera_frame', 'frame_id': 1, 'timestamp_ms': 200, 'image_base64': image()})
                    self.assertEqual(ws.receive_json()['frame_id'], 1)
                    ws.send_json({'type': 'stop'})
                    self.assertEqual(ws.receive_json()['reason'], 'stopped')
            self.assertEqual(calls, [0, 0, 1])
            self.assertEqual(task.frames, 2)

    def test_local_camera_accepts_stop_during_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = TaskManager(tmp, ppe_registry())
            task = manager.create(TaskRequest(source_id='local-test', source_type='camera',
                                               settings={'incrementId': 'increment_001_ppe'}))
            with patch('api.routes.manager', manager), TestClient(app) as client, \
                    patch('runtime.manager.TASK_RETRY_DELAYS', (30,)), \
                    patch.object(manager.model(), 'infer', side_effect=MemoryError()) as infer:
                with client.websocket_connect(f'/api/v1/tasks/{task.id}/stream') as ws:
                    ws.send_json({'type': 'camera_frame', 'frame_id': 0, 'timestamp_ms': 0, 'image_base64': image()})
                    notification = ws.receive_json()['task']
                    self.assertEqual(notification['task_retry_attempt'], 1)
                    self.assertIn('内存', notification['task_retry_error'])
                    ws.send_json({'type': 'stop'})
                    result = ws.receive_json()
                    self.assertEqual(result['reason'], 'stopped')
                    self.assertEqual(result['task_retry_attempt'], 0)
                infer.assert_called_once()

    def test_camera_bad_frames_and_source(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            manager = TaskManager(tmp, ppe_registry())
            with self.assertRaises(ValueError):
                manager.create(TaskRequest(source_id='rtsp://unknown', source_type='camera', settings={'incrementId': 'increment_001_ppe', 'snapshotInterval': 0}))
            task = manager.create(TaskRequest(source_id='local-test', source_type='camera', settings={'incrementId': 'increment_001_ppe', 'snapshotInterval': 0}))
            for message in [
                {'type': 'camera_frame', 'frame_id': 1, 'timestamp_ms': 0, 'image_base64': image()},
                {'type': 'camera_frame', 'frame_id': 0, 'timestamp_ms': -1, 'image_base64': image()},
                {'type': 'camera_frame', 'frame_id': 0, 'timestamp_ms': 0, 'image_base64': 'invalid'},
                {'type': 'camera_frame', 'frame_id': 0, 'timestamp_ms': float('nan'), 'image_base64': image()},
            ]:
                with self.assertRaises(ValueError):
                    manager.camera_frame(task, message)
            self.assertEqual(task.frames, 0)

    def test_camera_disconnect_closes_session(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            manager = TaskManager(tmp, ppe_registry())
            with patch('api.routes.manager', manager), TestClient(app) as client:
                task = manager.create(TaskRequest(source_id='local-test', source_type='camera', settings={'incrementId': 'increment_001_ppe', 'snapshotInterval': 0}))
                with client.websocket_connect(f'/api/v1/tasks/{task.id}/stream') as ws:
                    ws.send_json({'type': 'camera_frame', 'frame_id': 0, 'timestamp_ms': 0, 'image_base64': image()})
                    self.assertEqual(ws.receive_json()['type'], 'frame')
                self.assertEqual(task.reason, 'disconnected')
                self.assertIsNone(task.tracking_session)
