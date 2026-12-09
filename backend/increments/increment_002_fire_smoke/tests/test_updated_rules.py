import unittest
from unittest.mock import Mock
from types import SimpleNamespace
import numpy as np
from common.schemas import Settings, VideoDisplaySettings
from runtime.video_export import AnnotationRenderer
from increments.increment_002_fire_smoke.inference import FireSmokeDetector, INCREMENT_ID


class UpdatedRulesTests(unittest.TestCase):
    def detector(self, rows):
        model=FireSmokeDetector(); model._model=Mock(); model.device='cpu'; model.mapping={0:'fire',1:'smoke'}
        data=Mock(); data.detach.return_value.cpu.return_value.tolist.return_value=rows
        model._model.predict.return_value=[SimpleNamespace(boxes=SimpleNamespace(data=data))]
        return model

    def infer(self, model, session, i=0, threshold=.25):
        return model.infer(np.zeros((100,100,3),np.uint8),task_id='test',camera_id='source',frame_id=i,timestamp_ms=i*200,session=session,threshold=threshold)

    def test_fast_fire_and_smoke_have_separate_rules_and_colors(self):
        model=self.detector([[10,10,50,50,.5,0],[10,10,50,50,.99,1]])
        session=model.create_session()
        first=self.infer(model,session)
        self.assertEqual([(a.kind,a.timestamp_ms) for a in first.alarms],[('fire',0)])
        annotations={a.class_name:a for a in first.annotations}
        self.assertEqual(annotations['fire'].color,'#ff0000')
        self.assertEqual(annotations['smoke'].color,'#c8c8c8')
        self.assertEqual(annotations['smoke'].level,'info')
        self.assertEqual(annotations['smoke'].confidence,.99)
        records=list(first.alarms)
        for i in range(1,17):
            output=self.infer(model,session,i); records.extend(output.alarms)
        self.assertEqual([a.kind for a in records],['fire','smoke'])
        self.assertEqual(next(a.color for a in output.annotations if a.class_name=='smoke'),'#ffff00')

    def test_per_class_detection_thresholds_do_not_filter_each_other(self):
        model=self.detector([[10,10,50,50,.3,0],[10,10,50,50,.3,1]])
        output=self.infer(model,model.create_session())
        self.assertEqual([a.class_name for a in output.annotations],['fire'])
        model=self.detector([[10,10,50,50,.6,0],[10,10,50,50,.4,1]])
        output=self.infer(model,model.create_session(),threshold=.7)
        self.assertEqual([a.class_name for a in output.annotations],['smoke'])
        self.assertEqual(model._model.predict.call_args.kwargs['conf'],.35)

    def test_fast_threshold_is_per_source_and_low_fire_uses_window(self):
        model=self.detector([[10,10,50,50,.6,0]])
        a=model.create_session(Settings(incrementId=INCREMENT_ID))
        b=model.create_session(Settings(incrementId=INCREMENT_ID,fireSmoke={'fire_fast_confidence':.8}))
        self.assertEqual(len(self.infer(model,a).alarms),1)
        self.assertEqual(self.infer(model,b).alarms,[])
        for i in range(1,11): output=self.infer(model,b,i)
        self.assertEqual([(r.kind,r.timestamp_ms) for r in output.alarms],[('fire',2000)])

    def test_video_renderer_uses_same_class_colors(self):
        model=self.detector([[10,10,30,30,.5,0],[60,60,90,90,.99,1]])
        session=model.create_session()
        output=self.infer(model,session)
        renderer=AnnotationRenderer(VideoDisplaySettings(labels=False,lineWidth=1))
        drawn=renderer.render(np.zeros((100,100,3),np.uint8),[output])
        self.assertEqual(drawn[10,10].tolist(),[0,0,255])
        self.assertEqual(drawn[60,60].tolist(),[200,200,200])
        for i in range(1,16): output=self.infer(model,session,i)
        drawn=renderer.render(np.zeros((100,100,3),np.uint8),[output])
        self.assertEqual(drawn[60,60].tolist(),[0,255,255])


if __name__=='__main__': unittest.main()
