import unittest
from unittest.mock import patch
import numpy as np
from common.schemas import Annotation, IncrementOutput, VideoDisplaySettings
from runtime.video_export import AnnotationRenderer


class DisplayTests(unittest.TestCase):
    def setUp(self):
        self.frame=np.zeros((200,300,3),np.uint8)
        self.out=IncrementOutput(task_id='t',camera_id='c',increment_id='increment_003_danger_area',frame_id=0,timestamp_ms=0,statistics=[],annotations=[
            Annotation(id='zone',type='polygon',points=[(.1,.1),(.9,.1),(.9,.9),(.1,.9)],coordinates=(.1,.1,.9,.9),label='危险区',class_name='danger_zone',confidence=1,level='warning',color='#ff0000'),
            Annotation(id='person',coordinates=(.4,.4,.6,.8),label='人员',class_name='danger_person',confidence=.9,level='normal',target_id='1')])

    def test_master_and_class_disable_all_parts(self):
        for config in [dict(enabled=False),dict(classes={'danger_zone':{'enabled':False},'danger_person':{'enabled':False}})]:
            renderer=AnnotationRenderer(VideoDisplaySettings(**config))
            np.testing.assert_array_equal(renderer.render(self.frame,[self.out]),self.frame)

    def test_fill_independent_from_outline_and_text(self):
        renderer=AnnotationRenderer(VideoDisplaySettings(labels=False,boxes=False,confidence=False,ids=False,fills=True,classes={'danger_person':{'enabled':False}}))
        rendered=renderer.render(self.frame,[self.out])
        self.assertGreater(int(rendered[60,60,2]),0)
        renderer.settings.fills=False
        np.testing.assert_array_equal(renderer.render(self.frame,[self.out]),self.frame)

    def test_compliant_attire_exports_only_a_switchable_green_outline(self):
        person = Annotation(id='ok', coordinates=(.2,.1,.6,.8), class_name='compliant_attire',
                            confidence=.92, level='normal', color='#16a34a', label='合规', target_id='42')
        out = self.out.model_copy(update={'annotations':[person], 'increment_id':'increment_001_ppe'})
        renderer = AnnotationRenderer(VideoDisplaySettings(labels=True, ids=True, confidence=True))
        with patch.object(renderer, 'text') as draw_text:
            marked = renderer.render(self.frame, [out])
            draw_text.assert_not_called()
        np.testing.assert_array_equal(marked[20,60], [74,163,22])
        np.testing.assert_array_equal(marked[80,80], [0,0,0])
        for settings in (VideoDisplaySettings(boxes=False),
                         VideoDisplaySettings(classes={'compliant_attire':{'boxes':False}}),
                         VideoDisplaySettings(classes={'compliant_attire':{'enabled':False}})):
            np.testing.assert_array_equal(AnnotationRenderer(settings).render(self.frame, [out]), self.frame)

    def test_id_and_confidence_independent_of_label(self):
        renderer=AnnotationRenderer(VideoDisplaySettings(labels=False,boxes=False,fills=False,confidence=True,ids=True))
        with patch.object(renderer,'text') as text:
            renderer.render(self.frame,[self.out])
            self.assertEqual([call.args[1] for call in text.call_args_list],['90%','ID 1'])
        renderer.settings.confidence=False;renderer.settings.ids=False
        np.testing.assert_array_equal(renderer.render(self.frame,[self.out]),self.frame)


if __name__=='__main__':unittest.main()
