import os
import unittest
import numpy as np
from increments.increment_001_ppe.inference import PPEDetector


class RealInferenceTests(unittest.TestCase):
    def test_shared_models_and_independent_single_frame_sessions(self):
        model=PPEDetector(); a=model.create_session(); b=model.create_session()
        for session in [a,b]:
            out=model.infer(np.zeros((240,320,3),np.uint8),task_id='a',camera_id='b',frame_id=0,timestamp_ms=0,session=session)
            self.assertEqual(len([m for m in out.statistics if m.display]),3)
            self.assertFalse(hasattr(session,'tracker'))
        self.assertEqual(model.load_count,1)
        model.finish_session(a,0,'stopped')
        with self.assertRaises(ValueError):
            model.infer(np.zeros((240,320,3),np.uint8),task_id='a',camera_id='b',frame_id=1,timestamp_ms=5000,session=a)


if __name__=='__main__': unittest.main()
