import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from common.schemas import TaskRequest
from main import app
from runtime.manager import TaskManager
from test_sources_services import registry, video


class SeekTests(unittest.TestCase):
    def setup_task(self, tmp, **settings):
        root = Path(tmp)
        manager = TaskManager(root, registry())
        task = manager.create(TaskRequest(source_id=video(root), settings={'incrementId': 'test_a'}, **settings))
        return manager, task

    def test_start_from_offset_only_analyzes_remaining_frame(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            manager, task = self.setup_task(tmp, start_position_ms=200)
            packet = manager.next_frame(task)
            self.assertEqual(packet['frame_id'], 0)
            self.assertEqual(packet['media_frame_index'], 2)
            self.assertAlmostEqual(packet['media_timestamp_ms'], 200)
            self.assertEqual(packet['output']['statistics'][0]['scope'], 'segment_total')
            self.assertIsNone(manager.next_frame(task))
            self.assertEqual(task.frames, 1)
            manager.finish(task)

    def test_seek_resets_session_and_archives_without_renumbering(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            manager, task = self.setup_task(tmp)
            manager.next_frame(task); manager.next_frame(task)
            old = task.sessions['test_a']
            reply = manager.seek(task, 0, 1)
            self.assertEqual(reply['media_frame_index'], 0)
            self.assertTrue(old['closed'])
            self.assertFalse(task.sessions)
            self.assertIsNone(task.last)
            packet = manager.next_frame(task)
            self.assertEqual(packet['frame_id'], 2)
            self.assertEqual(packet['media_frame_index'], 0)
            self.assertEqual(packet['segment_index'], 2)
            self.assertEqual(packet['seek_seq'], 1)
            self.assertEqual(packet['output']['statistics'][0]['value'], 1)
            self.assertIsNot(old, task.sessions['test_a'])
            manager.finish(task, 'stopped'); manager.finish(task, 'stopped')
            records = [json.loads(line) for line in (Path(tmp) / 'results' / task.id / 'segments.jsonl').read_text(encoding='utf-8').splitlines()]
            self.assertEqual([r['processed_frames'] for r in records], [2, 1])
            self.assertEqual(task.snapshot()['segment_frames'], 1)

    def test_seek_one_input_does_not_reset_other_input(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            manager, a = self.setup_task(tmp)
            b = manager.create(a.request.model_copy(update={'input_id': 'other-input'}))
            manager.next_frame(a); manager.next_frame(b)
            other_session = b.sessions['test_a']
            manager.seek(a, 200, 1)
            self.assertIs(b.sessions['test_a'], other_session)
            self.assertFalse(other_session['closed'])
            packet = manager.next_frame(b)
            self.assertEqual(packet['media_frame_index'], 1)
            self.assertEqual(packet['output']['statistics'][0]['value'], 2)
            self.assertEqual(b.seek_seq, 0)
            manager.finish(a, 'stopped'); manager.finish(b, 'stopped')

    def test_paused_seek_decodes_without_inference_until_resume(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            manager, task = self.setup_task(tmp)
            with patch('api.routes.manager', manager), TestClient(app) as client:
                with client.websocket_connect(f'/api/v1/tasks/{task.id}/stream') as ws:
                    self.assertEqual(ws.receive_json()['frame_id'], 0)
                    ws.send_json({'type': 'seek', 'position_ms': 200, 'seek_seq': 1, 'paused': True})
                    reply = ws.receive_json()
                    self.assertEqual(reply['type'], 'seeked')
                    self.assertTrue(reply['paused'])
                    self.assertEqual(task.frames, 1)
                    self.assertFalse(task.sessions)
                    self.assertIsNotNone(task.pending_frame)
                    self.assertEqual(client.get(f'/api/v1/tasks/{task.id}/result').json()['processed_frames'], 1)
                    ws.send_json({'type': 'resume', 'seek_seq': 1})
                    packet = ws.receive_json()
                    self.assertEqual(packet['frame_id'], 1)
                    self.assertEqual(packet['media_frame_index'], 2)
                    ws.send_json({'type': 'ack', 'frame_id': 1, 'seek_seq': 1})
                    self.assertEqual(ws.receive_json()['reason'], 'eof')
                self.assertEqual(task.frames, 2)

    def test_running_seek_and_late_ack_do_not_advance_wrong_segment(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            manager, task = self.setup_task(tmp)
            with patch('api.routes.manager', manager), TestClient(app) as client:
                with client.websocket_connect(f'/api/v1/tasks/{task.id}/stream') as ws:
                    ws.receive_json()
                    ws.send_json({'type': 'seek', 'position_ms': 100, 'seek_seq': 1, 'paused': False})
                    self.assertEqual(ws.receive_json()['type'], 'seeked')
                    packet = ws.receive_json()
                    self.assertEqual(packet['media_frame_index'], 1)
                    ws.send_json({'type': 'ack', 'frame_id': 0, 'seek_seq': 0})
                    ws.send_json({'type': 'ack', 'frame_id': 1, 'seek_seq': 1})
                    self.assertEqual(ws.receive_json()['media_frame_index'], 2)
                    ws.send_json({'type': 'seek', 'position_ms': 0, 'seek_seq': 2, 'paused': False})
                    self.assertEqual(ws.receive_json()['seek_seq'], 2)
                    packet = ws.receive_json()
                    self.assertEqual(packet['frame_id'], 3)
                    self.assertEqual(packet['media_frame_index'], 0)
                    ws.send_json({'type': 'stop'})
                    self.assertEqual(ws.receive_json()['reason'], 'stopped')

    def test_loop_after_custom_start_goes_back_to_beginning(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            manager, task = self.setup_task(tmp, loop=True, start_position_ms=200)
            self.assertEqual(manager.next_frame(task)['media_frame_index'], 2)
            packet = manager.next_frame(task)
            self.assertEqual(packet['cycle_index'], 2)
            self.assertEqual(packet['media_frame_index'], 0)
            self.assertEqual(packet['frame_id'], 1)
            self.assertEqual(task.last_completed_cycle['frames'], 1)
            manager.finish(task, 'stopped')

    def test_invalid_positions_sequences_and_camera(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            manager, task = self.setup_task(tmp)
            for position in [-1, float('nan'), float('inf'), True, 10000]:
                with self.subTest(position=position), self.assertRaises(ValueError):
                    manager.seek(task, position, 1)
            with self.assertRaises(ValueError): manager.seek(task, 0, 0)
            with self.assertRaises(ValueError):
                TaskRequest(source_id='local-test', source_type='camera', start_position_ms=1, settings={'incrementId': 'test_a'})
