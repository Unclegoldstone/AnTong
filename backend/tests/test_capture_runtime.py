"""增量 1 训练采集的任务、配置和存储联调。使用合成画面，不访问现场设备。"""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np
from fastapi import HTTPException

from api.configuration import (GlobalSettings, InputsConfiguration, settings,
                               inputs, save_settings, save_inputs)
from common.schemas import TaskRequest, VideoExportRequest
from increments.increment_001_ppe.tests.test_snapshot import detector, NO_HELMET, VEST
from runtime.manager import TaskManager
from runtime.services import IncrementService
from test_snapshot_runtime import RoiProbe
from test_sources_services import video

PPE = 'increment_001_ppe'


class CaptureRuntimeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.manager = TaskManager(self.root, ocr=Mock())
        self.addCleanup(self.manager.shutdown)
        self.model = detector()
        self.manager.registry.get(PPE)._model = self.model
        self.model._model.ppe_rows = [NO_HELMET, VEST]
        self.frame = np.full((240, 320, 3), 127, np.uint8)

    def create(self, **kwargs):
        args = dict(source_id='local-demo', source_type='camera', source_code='gate',
                    settings={'incrementId': PPE}, collect_training_data=True)
        return self.manager.create(TaskRequest(**{**args, **kwargs}))

    def rows(self):
        return [json.loads(p.read_text(encoding='utf-8'))
                for p in self.manager.dataset_root.glob('*/*/predictions/*.json')]

    def test_old_configuration_and_independent_directories(self):
        old = dict(id='A', kind='camera', name='入口', taskDraft={'incrementId': PPE})
        with patch('api.configuration.manager', self.manager):
            self.assertEqual(settings()['dataset_directory'], str(self.root/'datasets'))
            target = self.root/'标注样本'
            evidence = self.manager.evidence.root
            save_inputs(InputsConfiguration(inputs=[old, dict(old,id='B',collectTrainingData=True)]))
            self.assertEqual([i['collectTrainingData'] for i in inputs()['inputs']], [False,True])
            for invalid in ('relative', str(evidence)):
                with self.assertRaises(HTTPException):
                    save_settings(GlobalSettings(evidence_directory=str(evidence),dataset_directory=invalid))
            save_settings(GlobalSettings(evidence_directory=str(evidence),dataset_directory=str(target)))
            save_settings(GlobalSettings(evidence_directory=str(evidence)))
            self.assertEqual(TaskManager(self.root).dataset_root, target)
            self.assertEqual(self.manager.evidence.root, evidence)
            task = self.create()
            with self.assertRaises(HTTPException) as err:
                save_settings(GlobalSettings(evidence_directory=str(evidence),dataset_directory=str(self.root/'other')))
            self.assertEqual(err.exception.status_code,409)
            self.manager.process_frame(task,self.frame,0)
            self.manager.stop_task(task)
            self.assertEqual(len(list(target.glob('gate/*/images/*.jpg'))),1)

    def test_disabled_no_ppe_and_export_ignore_collection(self):
        self.manager.registry.register(IncrementService({'id':'roi_probe'},RoiProbe))
        legacy = self.manager.create(TaskRequest(source_id='local-old',source_type='camera',settings={'incrementId': PPE}))
        probe = self.create(settings={'incrementId':'roi_probe'})
        request = VideoExportRequest(source_id=video(self.root),settings={'incrementId': PPE},collect_training_data=True)
        self.assertFalse(request.collect_training_data)
        export = self.manager.create(request.model_copy(update={'collect_training_data':True}),purpose='export')
        for task in (legacy,probe,export):
            packet = self.manager.process_frame(task,self.frame,0)
            self.assertFalse(packet['training_capture']['enabled'])
            self.manager.finish(task)
        self.assertFalse(self.manager.dataset_root.exists())

    def test_one_pair_per_sample_not_per_video_frame_or_completed_window(self):
        task = self.create(record_violations=False)
        for t in range(0, 3200, 100):
            packet = self.manager.process_frame(task,self.frame,t)
        self.assertTrue(packet['training_capture']['enabled'])
        self.assertFalse(packet['output']['sampled'])
        self.assertFalse(packet['output']['annotations'])
        self.assertEqual(len(self.model._person_model.inputs),15)
        self.model._person_model.people = []
        self.manager.process_frame(task,self.frame,60000)
        status = self.manager.stop_task(task)['training_capture']
        self.assertEqual((status['saved'],status['pending'],status['dropped']), (16,0,0))
        self.assertIsNone(status['error'])
        self.assertEqual(self.manager.evidence.inspections()['total'],0)
        by_time = {d['timestamp_ms']: d for d in self.rows()}
        self.assertEqual(sorted(by_time),[*range(0,3000,200),60000])
        self.assertEqual(by_time[60000]['people'],[])
        self.assertEqual(by_time[2800]['inspection']['status'],'completed')
        self.assertEqual(by_time[2800]['people'][0]['decision']['helmet_no'],15)
        self.assertEqual(by_time[0]['model_version'],'4.3.0')
        self.assertEqual(len(list(self.manager.dataset_root.rglob('*.jpg'))),16)
        summary = json.loads((self.root/'results'/task.id/'summary.json').read_text(encoding='utf-8'))
        self.assertEqual(summary['training_capture'],status)

    def test_full_resolution_unmarked_and_roi_coordinates_with_secondary_ppe(self):
        self.manager.registry.register(IncrementService({'id':'roi_probe'},RoiProbe))
        task = self.create(input_roi=(.25,.25,.75,.75),settings={'incrementId':'roi_probe'},
            algorithms=[{'incrementId':'roi_probe'},{'incrementId': PPE}])
        frame = np.full((720,1600,3),210,np.uint8)
        frame[180:540,400:1200] = 90
        packet = self.manager.process_frame(task,frame,0)
        self.assertEqual(packet['width'],1280)
        self.manager.finish(task)
        row, = self.rows()
        self.assertEqual(row['roi_px'], [400,180,1200,540])
        person, = row['people']
        self.assertEqual(person['box_px'],[420,200,500,360])
        self.assertEqual(person['confidence'],.95)
        self.assertEqual(person['ppe'][0]['class_name'],'NO-Hardhat')
        path, = self.manager.dataset_root.rglob('*.jpg')
        saved = cv2.imdecode(np.fromfile(path,dtype=np.uint8),1)
        self.assertEqual(saved.shape,frame.shape)
        self.assertLess(cv2.absdiff(saved,frame).mean(),.25)
        self.assertFalse(self.manager.evidence.inspections()['total'])

    def test_loop_and_seek_preserve_session_counts_and_video_index(self):
        task = self.manager.create(TaskRequest(source_id=video(self.root),loop=True,
            settings={'incrementId': PPE},collect_training_data=True))
        for _ in range(4):
            self.manager.next_frame(task)
        self.manager.seek(task,100,1)
        self.manager.next_frame(task)
        self.manager.finish(task)
        rows = sorted(self.rows(),key=lambda d:d['frame_id'])
        self.assertEqual([r['media_frame_index'] for r in rows], [0,2,0,1])
        self.assertEqual([r['cycle_index'] for r in rows], [1,1,2,2])
        self.assertEqual([r['segment_index'] for r in rows], [1,1,2,3])
        self.assertEqual([r['media_timestamp_ms'] for r in rows], [0,200,0,100])

    def test_bad_disk_stops_only_collection_and_normal_evidence_is_independent(self):
        self.manager.evidence.ocr.read.return_value = {'value':None, 'source':'unrecognized'}
        task = self.create(record_violations=True)
        task.training_capture.reserve_bytes = 2**62
        for t in range(0,3000,200):
            packet = self.manager.process_frame(task,self.frame,t)
        self.assertTrue(packet['output']['sampled'])
        self.assertEqual(packet['violation_records'],1)
        self.assertIsNone(packet['recording_error'])
        state = self.manager.stop_task(task)
        self.assertEqual(state['status'],'finished')
        self.assertTrue(state['training_capture']['stopped'])
        self.assertIn('磁盘空间不足',state['training_capture']['error'])
        self.assertEqual(self.rows(),[])

    def test_submit_exception_has_no_effect_on_other_inputs_or_inspection(self):
        first = self.create()
        other = self.create(source_code='second')
        with patch.object(first.training_capture,'submit',side_effect=RuntimeError):
            for t in range(0,3000,200):
                packet = self.manager.process_frame(first,self.frame,t)
        self.assertTrue(packet['output']['sampled'])
        self.assertTrue(packet['training_capture']['stopped'])
        self.assertEqual(packet['training_capture']['dropped'],1)
        self.assertEqual(first.task_retry_attempt,0)
        self.manager.process_frame(other,self.frame,0)
        self.assertEqual(self.manager.stop_task(other)['training_capture']['saved'],1)
        self.assertEqual(self.rows()[0]['source_code'],'second')

    def test_camera_url_excluded_and_prediction_failure_cannot_interrupt_analysis(self):
        task = self.create(source_id='network', stream_url='rtsp://operator:private_pass@camera.test/live',
                           source_name='入口', input_id='entrance')
        with patch('increments.increment_001_ppe.capture.PredictionTrace.prediction', side_effect=ValueError):
            packet = self.manager.process_frame(task,self.frame,0)
        self.assertIn('预标注',packet['training_capture']['error'])
        self.manager.finish(task)
        row, = self.rows()
        self.assertIsNone(row['people'])
        self.assertNotIn('private_pass',json.dumps(row))
        self.assertNotIn('camera.test',json.dumps(row))
        self.assertEqual(row['annotation_status'],'unverified')
