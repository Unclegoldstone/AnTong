import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
import numpy as np
from common.schemas import Annotation,IncrementOutput,TaskRequest
from runtime.manager import TaskManager
from runtime.services import IncrementService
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

    def inspection_task(self, root, **settings):
        manager,model=self.manager(root)
        manager.evidence.ocr=Mock()
        manager.evidence.ocr.read.return_value={'value':None, 'source':'unrecognized'}
        model._model.ppe_rows=[([20,20,50,45],.95,1), ([15,60,65,120],.95,2)]
        task=manager.create(TaskRequest(
            source_id='local-test', source_type='camera', source_code='runtime', record_violations=True,
            settings={'incrementId':'increment_001_ppe', 'vestReview':'base', **settings}))
        return manager, model, task

    def test_only_completed_window_reports_boxes_and_waiting_retains_last_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager,model,task=self.inspection_task(Path(tmp), snapshotInterval=0)
            frame=np.zeros((240,320,3),np.uint8)
            outputs=[manager.process_frame(task,frame,t,10000+t)['output'] for t in range(0,3000,100)]
            self.assertEqual([i for i,r in enumerate(outputs) if r['sampled']], [28])
            self.assertEqual(len(model._person_model.inputs),15)
            self.assertTrue(all(not r['annotations'] for r in outputs if not r['sampled']))
            result=outputs[28]
            self.assertEqual(result['inspection']['status'],'completed')
            self.assertEqual(result['inspection']['collected'],15)
            self.assertEqual(len(result['annotations']),1)
            self.assertFalse(result['annotations'][0]['attributes']['helmet'])
            self.assertEqual({m['key']:m['value'] for m in result['statistics']},
                dict(total_people=1, compliant=0, improper_attire=1,
                     no_helmet=1, no_vest=0, both_missing=0))
            for t in (3000, 5000, 59999):
                waiting=manager.process_frame(task,frame,t,10000+t)['output']
                self.assertFalse(waiting['sampled'])
                self.assertEqual(waiting['inspection']['status'],'waiting')
                self.assertEqual(waiting['annotations'],[])
                self.assertEqual(waiting['sample_media_timestamp_ms'],12800)
                self.assertEqual(waiting['statistics'],result['statistics'])
            self.assertEqual(len(model._person_model.inputs),15)
            self.assertEqual(manager.evidence.inspections()['total'],1)
            self.assertEqual(manager.evidence.query()['total'],1)
            manager.evidence.ocr.read.assert_called_once()
            model._model.ppe_rows=[]  # 无证据不延续前一轮的未戴结论。
            for t in range(60000,63000,200):
                packet=manager.process_frame(task,frame,t,10000+t)
            self.assertEqual(len(model._person_model.inputs),30)
            self.assertTrue(packet['output']['sampled'])
            green, = packet['output']['annotations']
            self.assertEqual((green['class_name'],green['label'],green['color']), ('compliant_attire','','#16a34a'))
            self.assertEqual(green['attributes'], {'helmet':None, 'vest':None})
            self.assertEqual(packet['violation_records'],1)
            self.assertEqual(manager.evidence.query()['total'],1)
            self.assertIsNone(packet['recording_error'])
            totals=manager.evidence.inspections()['totals']
            self.assertNotIn('unknown', totals)
            self.assertEqual((totals['completed'],totals['total_people'],totals['compliant'],
                              totals['improper_attire'],totals['pending_people']), (2,2,1,0,1))
            manager.evidence.ocr.read.assert_called_once()
            manager.finish(task,'stopped')

    def test_incomplete_when_final_slot_missing_or_fewer_than_eight_samples(self):
        for timestamps in (list(range(0,2800,200)), [0,200,400,600,800,1000,2800]):
            with self.subTest(timestamps=timestamps), tempfile.TemporaryDirectory() as tmp:
                manager,model,task=self.inspection_task(Path(tmp))
                frame=np.zeros((240,320,3),np.uint8)
                rows=[manager.process_frame(task,frame,t)['output'] for t in timestamps+[3000,3100,5000]]
                self.assertFalse(any(row['sampled'] or row['annotations'] for row in rows))
                self.assertEqual(sum(row['inspection']['status']=='incomplete' for row in rows),1)
                self.assertEqual(len(model._person_model.inputs),len(timestamps))
                totals=manager.evidence.inspections()['totals']
                self.assertEqual((totals['incomplete'], totals['completed'], totals['total_people']), (1,0,0))
                self.assertEqual(manager.evidence.query()['total'],0)
                manager.evidence.ocr.read.assert_not_called()
                manager.finish(task,'stopped')

    def test_eight_distinct_slots_including_last_are_sufficient(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager,model,task=self.inspection_task(Path(tmp))
            frame=np.zeros((240,320,3),np.uint8)
            for t in (0,40,400,800,1200,1600,2000,2400,2850):
                packet=manager.process_frame(task,frame,t)
            self.assertEqual(len(model._person_model.inputs),8)
            self.assertTrue(packet['output']['sampled'])
            self.assertEqual(packet['output']['inspection']['collected'],8)
            self.assertEqual(manager.evidence.inspections()['totals']['completed'],1)
            manager.finish(task,'stopped')

    def test_export_uses_configured_schedule_without_saving_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager,model,task=self.inspection_task(Path(tmp),
                inspectionInterval=3,inspectionWindow=1,inspectionSamples=8)
            frame=np.zeros((240,320,3),np.uint8)
            task.force_snapshot=True
            rows=[manager.process_frame(task,frame,t)['output'] for t in range(0,4000,125)]
            self.assertEqual([r['timestamp_ms'] for r in rows if r['sampled']],[875,3875])
            self.assertEqual(len(model._person_model.inputs),16)
            self.assertEqual(manager.evidence.inspections()['total'],0)
            self.assertEqual(manager.evidence.query()['total'],0)
            manager.evidence.ocr.read.assert_not_called()
            manager.finish(task,'stopped')

    def test_file_continuous_frames_sparse_inference_and_seek_resets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); manager,model=self.manager(root); key=video(root)
            task=manager.create(TaskRequest(source_id=key,settings={'incrementId':'increment_001_ppe','snapshotInterval':5}))
            a=manager.next_frame(task); b=manager.next_frame(task); c=manager.next_frame(task)
            self.assertEqual([p["media_frame_index"] for p in [a,b,c]],[0,1,2])
            self.assertEqual([p["media_timestamp_ms"] for p in [a,b,c]],[0,100,200])
            self.assertEqual([p["output"]["sampled"] for p in [a,b,c]],[False,False,False])
            self.assertEqual([p['output']['inspection']['collected'] for p in [a,b,c]],[1,1,2])
            self.assertEqual(b["output"]["annotations"],[])
            self.assertEqual(len(model._person_model.inputs),2)
            self.assertIsNone(manager.next_frame(task))
            manager.seek(task,100,1)
            c=manager.next_frame(task)
            self.assertEqual(c['media_frame_index'],1)
            self.assertFalse(c['output']['sampled'])
            self.assertEqual(c['output']['inspection']['collected'],1)
            self.assertEqual(len(model._person_model.inputs),3)
            manager.finish(task,'stopped')

    def test_finish_and_gap_record_partial_rounds_once_without_false_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager, model, task = self.inspection_task(Path(tmp))
            frame = np.zeros((240, 320, 3), np.uint8)
            for t in (0, 200, 60000, 60200):
                packet = manager.process_frame(task, frame, t)
            self.assertEqual(packet['output']['inspection']['collected'], 2)
            manager.finish(task, 'stopped')
            manager.finish(task, 'stopped')
            rows = manager.evidence.inspections()
            self.assertEqual(task.last['inspection']['status'], 'incomplete')
            self.assertEqual(rows['totals']['incomplete'], 2)
            self.assertEqual({r['inspection']['window_start_ms'] for r in rows['items']}, {0, 60000})
            self.assertTrue(all(r['statistics'] is None for r in rows['items']))
            manager.evidence.ocr.read.assert_not_called()

    def test_subscriber_receives_missed_completion_separately(self):
        from api import routes
        from unittest.mock import patch
        from test_background_tasks import FakeObserver, inline_wait, run_immediate
        with tempfile.TemporaryDirectory() as tmp:
            manager, model, task = self.inspection_task(Path(tmp))
            frame = np.zeros((240, 320, 3), np.uint8)
            for t in range(0,3000,200):
                done = manager.process_frame(task, frame, t)
            task.latest_inspection = dict(output=done['output'], width=320, height=240,
                                          image_base64=done['image_base64'])
            task.latest_packet = manager.process_frame(task, frame+255, 3600)
            viewer = FakeObserver()
            with patch('api.routes.asyncio.wait_for', inline_wait):
                run_immediate(routes.observe_background(viewer, task))
            packet = viewer.messages[1]
            self.assertFalse(packet['output']['annotations'])
            self.assertEqual(packet['inspection_snapshot']['output']['timestamp_ms'], 2800)
            self.assertNotEqual(packet['image_base64'],packet['inspection_snapshot']['image_base64'])
            self.assertNotIn('inspection_snapshot', task.latest_packet)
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
