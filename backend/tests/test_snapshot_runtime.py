import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import cv2
import numpy as np
from common.schemas import Annotation,IncrementOutput,Metric,TaskRequest,Settings
from runtime.manager import TaskManager
from runtime.services import IncrementService,ServiceRegistry
from test_sources_services import video
from increments.increment_001_ppe.tests.test_snapshot import detector


class RoiProbe:
    def create_session(self,settings): return {'shapes':[],'means':[]}
    def infer(self,frame,*,session,**meta):
        session['shapes'].append(frame.shape); session['means'].append(frame.mean())
        return IncrementOutput(increment_id='roi_probe',statistics=[],annotations=[Annotation(id='a',class_name='test',label='test',confidence=.9,level='info',coordinates=(.1,.2,.9,.8))],**meta)
    def finish_session(self,*args): return {}


class SnapshotRuntimeTests(unittest.TestCase):
    def manager(self,root):
        manager=TaskManager(root); model=detector()
        manager.registry.get('increment_001_ppe')._model=model
        return manager,model

    def test_preview_sampling_and_no_old_boxes_on_mixed_frames(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager,model=self.manager(Path(tmp)); key=video(Path(tmp))
            task=manager.create(TaskRequest(source_id=key,settings={'incrementId':'increment_001_ppe'}))
            first=manager.process_frame(task,np.zeros((240,320,3),np.uint8),0,0)
            second=manager.process_frame(task,np.zeros((240,320,3),np.uint8),1000,1000)
            third=manager.process_frame(task,np.zeros((240,320,3),np.uint8),5000,5000)
            self.assertTrue(first['output']['sampled']); self.assertFalse(second['output']['sampled'])
            self.assertEqual(second['output']['annotations'],[])
            self.assertEqual(second['output']['sample_media_timestamp_ms'],0)
            self.assertTrue(third['output']['sampled']); self.assertEqual(len(model._person_model.inputs),2)
            task.force_snapshot=True
            manager.process_frame(task,np.zeros((240,320,3),np.uint8),5040,5040)
            self.assertEqual(len(model._person_model.inputs),3)
            manager.finish(task,'stopped')

    def test_file_continuous_frames_sparse_inference_and_seek_resets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); manager,model=self.manager(root); key=video(root)
            task=manager.create(TaskRequest(source_id=key,settings={'incrementId':'increment_001_ppe','snapshotInterval':.2}))
            a=manager.next_frame(task); b=manager.next_frame(task); c=manager.next_frame(task)
            self.assertEqual([p["media_frame_index"] for p in [a,b,c]],[0,1,2])
            self.assertEqual([p["media_timestamp_ms"] for p in [a,b,c]],[0,100,200])
            self.assertEqual([p["output"]["sampled"] for p in [a,b,c]],[True,False,True])
            self.assertEqual(b["output"]["annotations"],[])
            self.assertEqual(len(model._person_model.inputs),2)
            self.assertIsNone(manager.next_frame(task))
            manager.seek(task,100,1)
            c=manager.next_frame(task)
            self.assertEqual(c['media_frame_index'],1); self.assertTrue(c['output']['sampled'])
            manager.finish(task,'stopped')

    def test_input_roi_for_all_increments_and_isolated_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); manager,_=self.manager(root)
            manager.registry.register(IncrementService({'id':'roi_probe'},RoiProbe))
            key=video(root)
            request=TaskRequest(source_id=key,input_roi=(.25,.25,.75,.75),settings={'incrementId':'roi_probe'},algorithms=[{'incrementId':'roi_probe'},{'incrementId':'increment_001_ppe'}])
            self.assertTrue(all(c.roi==(.25,.25,.75,.75) for c in request.selected_algorithms()))
            task=manager.create(request)
            packet=manager.process_frame(task,np.zeros((200,400,3),np.uint8),0)
            self.assertEqual(task.sessions['roi_probe']['shapes'],[(100,200,3)])
            annotation=packet['outputs'][0]['annotations'][0]
            np.testing.assert_allclose(annotation['coordinates'],(.3,.35,.7,.65))
            other=manager.create(TaskRequest(source_id=key,settings={'incrementId':'roi_probe'}))
            manager.process_frame(other,np.zeros((200,400,3),np.uint8),0)
            self.assertEqual(other.sessions['roi_probe']['shapes'],[(200,400,3)])
            manager.finish(task,'stopped');manager.finish(other,'stopped')


if __name__=='__main__': unittest.main()
