import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from increments.increment_001_ppe.tests.test_snapshot import detector, FakeYOLO


class InferenceTests(unittest.TestCase):
    def test_models_are_loaded_once_and_snapshot_sessions_are_independent(self):
        model=detector(loaded=False)
        created=[]
        def fake_yolo(path):
            created.append(path)
            return FakeYOLO(person=path=='person.pt')
        fake_torch=SimpleNamespace(cuda=SimpleNamespace(is_available=lambda:False))
        with patch.dict(sys.modules,{'torch':fake_torch,'ultralytics':SimpleNamespace(YOLO=fake_yolo)}):
            a=model.create_session(); b=model.create_session()
            for session in (a,b):
                output=model.infer(np.zeros((240,320,3),np.uint8),task_id='a',camera_id='b',
                    frame_id=0,timestamp_ms=0,session=session)
                self.assertFalse(output.sampled)
                self.assertEqual(output.statistics, [])
                self.assertEqual(output.inspection['collected'], 1)
            self.assertIsNot(a.inspection, b.inspection)
        self.assertEqual(created,['person.pt','ppe.pt'])
        self.assertEqual(model.load_count,1)
        self.assertIsNot(a,b)
        self.assertEqual((a.last_frame,b.last_frame),(0,0))

    def test_finished_session_rejects_more_frames(self):
        model=detector(); session=model.create_session()
        model.finish_session(session,0,'stopped')
        with self.assertRaisesRegex(ValueError,'着装检测会话已结束'):
            model.infer(np.zeros((240,320,3),np.uint8),task_id='a',camera_id='b',
                frame_id=0,timestamp_ms=0,session=session)

    def test_frame_order_is_checked_per_session(self):
        model=detector(); session=model.create_session()
        frame=np.zeros((240,320,3),np.uint8)
        model.infer(frame,task_id='a',camera_id='b',frame_id=0,timestamp_ms=0,session=session)
        with self.assertRaisesRegex(ValueError,'帧顺序或时间戳无效'):
            model.infer(frame,task_id='a',camera_id='b',frame_id=0,timestamp_ms=1,session=session)


if __name__=='__main__': unittest.main()
