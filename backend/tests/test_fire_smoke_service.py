import tempfile
import unittest
from pathlib import Path
from common.schemas import TaskRequest
from runtime.manager import TaskManager
from test_sources_services import video

FIRE='increment_002_fire_smoke'
PPE='increment_001_ppe'


class FireServiceTests(unittest.TestCase):
    def test_real_combined_increments_and_seek_reset(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            manager=TaskManager(Path(tmp))
            request=TaskRequest(source_id=video(Path(tmp)),settings={'incrementId':FIRE},
                                algorithms=[{'incrementId':FIRE},{'incrementId':PPE}])
            task=manager.create(request)
            packet=manager.next_frame(task)
            self.assertEqual({o['increment_id'] for o in packet['outputs']},{FIRE,PPE})
            self.assertTrue(all(o['frame_id']==packet['frame_id'] for o in packet['outputs']))
            old=task.sessions[FIRE]
            manager.seek(task,100,1)
            self.assertTrue(old.closed)
            packet=manager.next_frame(task)
            self.assertEqual(packet['seek_seq'],1)
            self.assertIsNot(task.sessions[FIRE],old)
            self.assertEqual(manager.registry.get(FIRE).model().load_count,1)
            manager.finish(task,'stopped')

    def test_fire_loop_new_session_and_shared_model(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            manager=TaskManager(Path(tmp))
            task=manager.create(TaskRequest(source_id=video(Path(tmp)),loop=True,settings={'incrementId':FIRE}))
            for _ in range(3): manager.next_frame(task)
            old=task.sessions[FIRE]
            packet=manager.next_frame(task)
            self.assertTrue(old.closed)
            self.assertEqual(packet['cycle_index'],2)
            self.assertIsNot(task.sessions[FIRE],old)
            self.assertEqual(manager.registry.get(FIRE).model().load_count,1)
            manager.finish(task,'stopped')
