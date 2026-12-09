import unittest
from unittest.mock import patch
import numpy as np
from common.schemas import Settings
from increments.increment_001_ppe.inference import PPEDetector


class ParameterTests(unittest.TestCase):
    def test_snapshot_defaults_validation_and_legacy_payload(self):
        defaults=Settings(incrementId='increment_001_ppe')
        self.assertEqual(defaults.snapshotInterval,5)
        for value in [-1,3601,float('nan')]:
            with self.assertRaises(ValueError): Settings(incrementId='increment_001_ppe',snapshotInterval=value)
        for value in [float('nan'),1.1]:
            with self.assertRaises(ValueError): Settings(incrementId='increment_001_ppe',personConfidence=value)
        # 旧请求字段仍可解析，但不创建跟踪器或跨帧确认状态。
        legacy=Settings(incrementId='increment_001_ppe',tracker={'track_buffer':17},confirmation={'window':2})
        session=PPEDetector().create_session(legacy)
        self.assertFalse(hasattr(session,'tracker')); self.assertFalse(hasattr(session,'state'))

    def test_parameters_are_isolated_and_drive_real_person_model(self):
        model=PPEDetector()
        a=model.create_session(Settings(incrementId='increment_001_ppe',personConfidence=.07))
        b=model.create_session(Settings(incrementId='increment_001_ppe'))
        self.assertEqual(a.config['person_confidence'],.07)
        self.assertEqual(b.config['person_confidence'],.1)
        model._load()
        with patch.object(model._person_model,'predict',wraps=model._person_model.predict) as predict:
            for session,threshold in [(a,.07),(b,.1)]:
                model.infer(np.zeros((240,320,3),np.uint8),task_id='a',camera_id='b',frame_id=0,timestamp_ms=0,session=session)
                self.assertEqual(predict.call_args.kwargs['conf'],threshold)
        self.assertEqual(model.load_count,1)
