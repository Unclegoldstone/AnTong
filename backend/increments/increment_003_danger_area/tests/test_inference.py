import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock
import cv2
import numpy as np
from common.schemas import Settings, TaskRequest, VideoDisplaySettings
from increments.increment_003_danger_area.inference import DangerAreaDetector, INCREMENT_ID
from runtime.services import IncrementService, ServiceRegistry
from runtime.violation_store import ViolationStore, triggers
from runtime.video_export import AnnotationRenderer


def settings(**kwargs):
    return Settings(incrementId=INCREMENT_ID, dangerArea={
        'regions':[{'name':'禁入区','points':[(.4,.2),(.9,.2),(.9,.9),(.4,.9)]}], **kwargs})


class DangerTests(unittest.TestCase):
    def setUp(self):
        self.model= DangerAreaDetector()
        self.config=settings()
        self.session=self.model.create_session(self.config)
        self.frame=np.zeros((100,200,3),np.uint8)
        self.rows=np.array([[100,20,140,80,1,.9,0,0]],np.float32)
        self.model.predict=Mock(side_effect=lambda *args:self.rows)

    def infer(self, i, ms, session=None):
        return self.model.infer(self.frame, task_id='task', camera_id='one', frame_id=i,
            timestamp_ms=ms, session=session or self.session)

    def test_confirm_recover_cooldown_and_isolation(self):
        self.assertFalse(self.infer(0,0).alarms)
        first=self.infer(1,500)
        self.assertEqual(len(first.alarms),1)
        self.assertEqual(first.alarms[0].region_name,'禁入区')
        self.assertEqual(triggers(first),['intrusion'])
        self.assertEqual(first.statistics[1].value,1)
        self.assertFalse(self.infer(2,600).alarms)
        other=self.model.create_session(self.config)
        self.assertFalse(self.infer(0,600,other).alarms)
        self.assertIsNot(self.session.tracker,other.tracker)
        self.rows=np.array([[0,0,20,20,1,.9,0,0]],np.float32)
        self.infer(3,700); recovered=self.infer(4,1700)
        self.assertEqual(recovered.statistics[1].value,0)
        self.rows=np.array([[100,20,140,80,1,.9,0,0]],np.float32)
        self.infer(5,1800)
        self.assertFalse(self.infer(6,2300).alarms)  # 同区冷却仍保持报警状态。
        self.assertEqual(self.infer(7,2400).statistics[1].value,1)
        self.model.finish_session(self.session,2400,'stop')
        with self.assertRaises(ValueError):self.infer(8,2500)

    def test_roi_maps_foot_and_boxes_to_full_frame(self):
        config=settings(confirm=0);config.roi=(.5,0,1,1)
        session=self.model.create_session(config)
        self.rows=np.array([[0,20,40,80,1,.9,0,0]],np.float32)
        out=self.infer(0,0,session)
        self.assertEqual(out.statistics[1].value,1)
        np.testing.assert_allclose(out.annotations[-1].coordinates,(.5,.2,.7,.8))
        self.assertEqual(out.annotations[0].points,config.dangerArea.regions[0].points)
        self.assertEqual(self.model.predict.call_args.args[0].shape,(100,100,3))

    def test_jpg_json_only_on_new_alarm(self):
        self.infer(0,0);out=self.infer(1,500)
        request=TaskRequest(source_id='local-test',source_type='camera',settings=self.config,record_violations=True,source_code='source_003')
        task=SimpleNamespace(request=request,id='task',metadata={},cycle_index=1,segment_index=1,model_versions={INCREMENT_ID:'1.0.0'})
        with tempfile.TemporaryDirectory(dir=__import__("pathlib").Path(__file__).parent) as folder:
            store=ViolationStore(folder,Mock(read=Mock(return_value={'value':None})))
            ids=store.save(task,self.frame,[out],500,'2026-11-05T10:00:00+08:00')
            self.assertEqual(len(ids),1)
            record,_=store.get(ids[0])
            self.assertEqual(record['tag'],'1-1')
            self.assertEqual(record['categories'],['intrusion'])
            self.assertEqual([box['class_name'] for box in record['output']['annotations']], ['intrusion_person'])
            self.assertEqual(out.annotations[0].type, 'polygon')
            self.assertTrue(store.contained(record['image_path']).read_bytes().startswith(b'\xff\xd8'))
            self.assertEqual(store.save(task,self.frame,[self.infer(2,600)],600,'2026-11-05T10:00:01+08:00'),[])
            self.assertNotIn('review', record)
            rendered=AnnotationRenderer(VideoDisplaySettings()).render(self.frame,[out])
            self.assertGreater(np.count_nonzero(rendered),0)

    def test_invalid_regions_rejected(self):
        for points in [[(0,0),(1,1),(1,0),(0,1)],[(0,0),(1,0),(2,1)]]:
            with self.assertRaises(ValueError): Settings(incrementId=INCREMENT_ID,dangerArea={'regions':[{'name':'x','points':points}]})
        with self.assertRaises(ValueError):self.model.create_session(Settings(incrementId=INCREMENT_ID))


class RealInferenceTests(unittest.TestCase):
    def test_nonempty_bytetrack_and_second_source_does_not_reset_first(self):
        from ultralytics.engine.results import Boxes
        model=DangerAreaDetector()
        boxes=Boxes(np.array([[100,20,140,80,.9,0]],np.float32),(100,200))
        yolo=Mock(predict=Mock(return_value=[SimpleNamespace(boxes=boxes)]))
        model.models['yolo11m']=(yolo,'cpu',[0])
        a=model.create_session(settings())
        frame=np.zeros((100,200,3),np.uint8)
        def infer(session,i,ms):
            return model.infer(frame,task_id='t',camera_id='c',frame_id=i,timestamp_ms=ms,session=session)
        self.assertEqual(infer(a,0,0).statistics[0].value,1)
        b=model.create_session(settings())
        self.assertEqual(infer(b,0,0).statistics[0].value,1)
        out=infer(a,1,500)
        self.assertEqual(out.statistics[1].value,1)
        self.assertEqual(len(out.alarms),1)

    def test_both_real_weights_shared_with_independent_trackers(self):
        model=DangerAreaDetector()
        for name in ('yolo11m','yolov8n'):
            a,b=[model.create_session(settings(model=name)) for _ in range(2)]
            for session in (a,b):
                out=model.infer(np.zeros((128,192,3),np.uint8),task_id='test',camera_id='one',
                    frame_id=0,timestamp_ms=0,session=session)
                self.assertEqual(out.increment_id,INCREMENT_ID)
                self.assertEqual(out.statistics[0].value,0)
            self.assertIsNot(a.tracker,b.tracker)
        self.assertEqual(len(model.models),2)


if __name__=='__main__':unittest.main()

