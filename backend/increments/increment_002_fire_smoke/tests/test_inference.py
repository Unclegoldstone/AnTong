import unittest
from unittest.mock import Mock
from types import SimpleNamespace
import numpy as np
from pydantic import ValidationError
from common.schemas import Settings
from increments.increment_002_fire_smoke.inference import FireSmokeDetector, INCREMENT_ID


class DetectorTests(unittest.TestCase):
    def detector(self):
        model=FireSmokeDetector()
        model._model=Mock()
        model.device='cpu'
        model.mapping={0:'fire',1:'smoke'}
        model._model.predict.return_value=[SimpleNamespace(boxes=SimpleNamespace(data=Mock()))]
        model._model.predict.return_value[0].boxes.data.detach.return_value.cpu.return_value.tolist.return_value=[[10,10,50,50,.4,0]]
        return model

    def infer(self, model, session, i, roi=None):
        return model.infer(np.zeros((100,100,3),np.uint8), task_id='a',camera_id='source-a',frame_id=i,timestamp_ms=i*200,session=session,roi=roi)

    def test_confirmation_dedup_output_and_isolation(self):
        model=self.detector(); a=model.create_session(); b=model.create_session()
        outputs=[self.infer(model,a,i) for i in range(31)]
        self.assertEqual(outputs[0].statistics[-1].value,0)
        self.assertEqual(outputs[-1].statistics[-1].value,1)
        self.assertEqual(outputs[-1].annotations[0].level,'warning')
        self.assertEqual(outputs[-1].annotations[0].coordinates,(.1,.1,.5,.5))
        self.assertEqual(outputs[-1].annotations[0].confidence,.4)
        self.assertEqual(b.manager.total_alarms,0)
        self.assertEqual(model.finish_session(a,6200,'stopped'),{'alarm_events':1})
        with self.assertRaises(ValueError): self.infer(model,a,32)
        self.assertEqual(self.infer(model,b,0).statistics[-1].value,0)

    def test_roi_sampling_and_order(self):
        model=self.detector(); session=model.create_session()
        self.assertEqual(self.infer(model,session,0,roi=(.6,.6,1,1)).annotations,[])
        with self.assertRaises(ValueError): self.infer(model,session,0)
        model.infer(np.zeros((100,100,3),np.uint8),task_id='a',camera_id='b',frame_id=1,timestamp_ms=40,session=session)
        self.assertEqual(model._model.predict.call_count,1)

    def test_parameters_and_real_weights(self):
        with self.assertRaises(ValidationError): Settings(incrementId=INCREMENT_ID,fireSmoke={'interval':1,'fire_window':.2})
        a=Settings(incrementId=INCREMENT_ID,fireSmoke={'fire_window':4})
        model=FireSmokeDetector(); session=model.create_session(a)
        self.assertEqual(session.manager.rules['fire'],(4,.4))
        output=self.infer(model,session,0)
        self.assertEqual(output.increment_id,INCREMENT_ID)
        self.assertEqual(model.load_count,1)
        self.infer(model,session,1)
        self.assertEqual(model.load_count,1)

    def test_sparse_camera_cadence_confirms(self):
        model=self.detector(); session=model.create_session()
        for i in range(5):
            model.infer(np.zeros((100,100,3),np.uint8),task_id='a',camera_id='b',frame_id=i,timestamp_ms=i*1000,session=session)
        self.assertEqual(session.manager.total_alarms,1)


if __name__=='__main__': unittest.main()
