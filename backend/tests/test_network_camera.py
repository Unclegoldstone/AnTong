from task_test_support import ppe_registry, frame_packet, completed_packet
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
from fastapi.testclient import TestClient
from main import app
from common.schemas import TaskRequest
from runtime.manager import TaskManager
from runtime.network_camera import NetworkCamera, camera_config


class FakeCamera:
    instances = []
    def __init__(self, url):
        self.released = False
        self.instances.append(self)
    def read(self, stop):
        return np.zeros((240, 320, 3), np.uint8)
    def release(self):
        self.released = True


class NetworkTests(unittest.TestCase):
    def test_server_camera_websocket_and_secret_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            url='rtsp://admin:secret@example.com:554/Streaming/Channels/102'
            (root/'cameras.json').write_text(json.dumps([dict(id='net-1',stream_url=url,name='Test')]),encoding='utf-8')
            manager=TaskManager(root, ppe_registry())
            with patch('api.routes.manager',manager), patch('api.routes.DATA',root), patch('runtime.manager.NetworkCamera',FakeCamera), TestClient(app) as client:
                listing=client.get('/api/v1/cameras')
                self.assertNotIn('secret',listing.text)
                self.assertNotIn('stream_url',listing.text)
                result=client.post('/api/v1/tasks',json=dict(source_id='net-1',source_type='camera',record_violations=False,settings=dict(incrementId='increment_001_ppe',snapshotInterval=0)))
                self.assertEqual(result.status_code,200,result.text)
                tid=result.json()['id']
                self.addCleanup(manager.shutdown)
                with client.websocket_connect(f'/api/v1/tasks/{tid}/stream') as ws:
                    previous = -1
                    for i in range(2):
                        packet=frame_packet(ws)
                        self.assertEqual(packet['type'],'frame',packet)
                        self.assertGreater(packet['frame_id'], previous)
                        previous = packet['frame_id']
                        self.assertEqual(packet['total_frames'],0)
                        ws.send_json(dict(type='ack',frame_id=packet['frame_id'],seek_seq=packet.get('seek_seq',0))) if i==0 else None
                    ws.send_json(dict(type='stop'))
                    done=completed_packet(ws)
                    self.assertEqual(done['reason'],'stopped')
                self.assertTrue(FakeCamera.instances[-1].released)
                self.assertNotIn('secret',json.dumps(manager.get(tid).snapshot()))

    def test_direct_url_without_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager=TaskManager(Path(tmp), ppe_registry())
            with patch('api.routes.manager',manager), patch('runtime.manager.NetworkCamera',FakeCamera), TestClient(app) as client:
                result=client.post('/api/v1/tasks',json=dict(source_id='network-direct',source_type='camera',stream_url='rtsp://admin:secret@example.com:554/Streaming/Channels/102',record_violations=False,settings=dict(incrementId='increment_001_ppe',snapshotInterval=0)))
                self.assertEqual(result.status_code,200,result.text)
                tid=result.json()['id']
                self.addCleanup(manager.shutdown)
                self.assertNotIn('secret',manager.get(tid).request.model_dump_json())
                with client.websocket_connect(f'/api/v1/tasks/{tid}/stream') as ws:
                    packet=frame_packet(ws)
                    self.assertEqual(packet['type'],'frame',packet)
                    ws.send_json(dict(type='stop'))
                    self.assertEqual(completed_packet(ws)['reason'],'stopped')
                self.assertTrue(FakeCamera.instances[-1].released)

    def test_config_rejects_unknown_and_private_protocol(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            with self.assertRaises(ValueError): camera_config(root,'unknown')
            (root/'cameras.json').write_text(json.dumps([dict(id='x',stream_url='ezopen://example')]))
            with self.assertRaises(ValueError): camera_config(root,'x')

    def test_latest_frame_and_stop(self):
        c=NetworkCamera.__new__(NetworkCamera)
        c.closed=threading.Event(); c.condition=threading.Condition()
        c.latest=np.zeros((2,2,3)); c.serial=5; c.consumed=0; c.error=None
        self.assertIs(c.read(threading.Event()),c.latest)
        self.assertEqual(c.consumed,5)
        c.release()
        self.assertIsNone(c.read(threading.Event()))


class RTSPDecodeTests(unittest.TestCase):
    def test_tcp_decode_and_release(self):
        from unittest.mock import MagicMock
        import cv2
        cap = MagicMock()
        cap.open.return_value = True
        frame = np.zeros((10, 20, 3), np.uint8)
        cap.read.side_effect = [(True, frame), (False, None)]
        with patch('cv2.VideoCapture', return_value=cap):
            camera = NetworkCamera('rtsp://admin:secret@example.com:554/Streaming/Channels/102')
            camera.thread.join(2)
            self.assertFalse(camera.thread.is_alive())
            self.assertIs(camera.read(threading.Event()), frame)
            with self.assertRaisesRegex(ValueError, 'RTSP'):
                camera.read(threading.Event())
            cap.release.assert_called_once()
            self.assertEqual(cap.open.call_args.args[1], cv2.CAP_FFMPEG)
            import os
            self.assertEqual(os.environ['OPENCV_FFMPEG_CAPTURE_OPTIONS'], 'rtsp_transport;tcp')
            self.assertNotIn('secret', camera.error)
            camera.release()

    def test_rtsp_preview(self):
        with patch('runtime.network_camera.NetworkCamera', FakeCamera), TestClient(app) as client:
            with client.websocket_connect('/api/v1/camera-preview') as ws:
                ws.send_json({'url': 'rtsp://admin:secret@example.com:554/Streaming/Channels/102', 'binary': True})
                self.assertTrue(ws.receive_bytes().startswith(b'\xff\xd8'))
                ws.send_json({'type': 'stop'})
        self.assertTrue(FakeCamera.instances[-1].released)
