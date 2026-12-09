import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
from fastapi.testclient import TestClient
from common.schemas import AlarmRecord, IncrementOutput, Metric, Settings, SpeakerSettings, TaskRequest, VideoExportRequest
from runtime.manager import TaskManager
from runtime.speakers import SpeakerError, SpeakerService, violation_message
from main import app


def output(sampled=True, helmet=1, vest=0):
    return IncrementOutput(task_id='t',camera_id='c',increment_id='increment_001_ppe',frame_id=0,timestamp_ms=0,
        sampled=sampled,annotations=[],statistics=[Metric(key='no_hardhat',name='未戴帽',value=helmet),Metric(key='no_safety_vest',name='未穿服',value=vest)])


class FakeAudio:
    def __init__(self, blocking=False, failure=False):
        self.calls=[]
        self.release=threading.Event()
        self.started=threading.Event()
        self.failure=failure
        if not blocking: self.release.set()

    def catalog(self):
        return {'devices':[{'id':'a','name':'区域A'},{'id':'b','name':'区域B'}], 'voices':[]}

    def speak(self, device_id, text, volume, register):
        self.calls.append((device_id,text,volume))
        self.started.set()
        if not self.release.wait(3): raise RuntimeError('test wait timed out')
        if self.failure: raise SpeakerError('设备离线')


def wait_done(service, key):
    deadline=time.monotonic()+4
    while time.monotonic()<deadline:
        result=service.get(key)
        if result['status'] not in {'queued','speaking'}: return result
        time.sleep(.01)
    raise AssertionError('播报任务未完成')


class SpeakerTests(unittest.TestCase):
    def test_defaults_and_invalid_binding(self):
        self.assertFalse(TaskRequest(source_id='x',settings=Settings(incrementId='x')).speaker.enabled)
        for values in ({'enabled':True},{'volume':101},{'helmet_text':'  '}):
            with self.assertRaises(ValueError): SpeakerSettings(**values)

    def test_ppe_only_actual_samples_and_current_counts(self):
        settings=SpeakerSettings()
        self.assertEqual(violation_message([output(False)],settings),'')
        self.assertEqual(violation_message([output(helmet=0)],settings),'')
        self.assertIn(settings.helmet_text,violation_message([output(vest=1)],settings))
        self.assertIn(settings.vest_text,violation_message([output(vest=1)],settings))
        item=output();item.statistics[0].scope='task_total'
        self.assertEqual(violation_message([item],settings),'')

    def test_fire_uses_new_confirmation_not_accumulated_counts(self):
        item=output();item.increment_id='increment_002_fire_smoke'
        item.statistics=[Metric(key='fire_alarm_events',name='累计',value=10)]
        self.assertEqual(violation_message([item],SpeakerSettings()),'')
        item.alarms=[AlarmRecord(id='f',kind='fire',event_id=1,timestamp_ms=0,first_detected_ms=0)]
        self.assertEqual(violation_message([item],SpeakerSettings()),SpeakerSettings().fire_text)

    def test_per_device_serial_order_and_parallel_devices(self):
        driver=FakeAudio(blocking=True);service=SpeakerService(driver)
        try:
            a=SpeakerSettings(enabled=True,device_id='a',volume=20)
            first=service.submit(a,'a1','source1');self.assertTrue(driver.started.wait(1))
            second=service.submit(a,'a2','source2')
            b=service.submit(SpeakerSettings(enabled=True,device_id='b'),'b1','source3')
            deadline=time.monotonic()+1
            while len(driver.calls)<2 and time.monotonic()<deadline: time.sleep(.01)
            self.assertEqual({x[1] for x in driver.calls},{'a1','b1'})
            driver.release.set()
            for job in [first,second,b]: self.assertEqual(wait_done(service,job['id'])['status'],'completed')
            self.assertEqual([x[1] for x in driver.calls if x[0]=='a'],['a1','a2'])
            self.assertEqual(driver.calls[0][2],20)
        finally: driver.release.set();service.close()

    def test_cancel_only_target_task_and_queue_is_bounded(self):
        driver=FakeAudio(blocking=True);service=SpeakerService(driver,queue_limit=1)
        try:
            config=SpeakerSettings(enabled=True,device_id='a')
            active=service.submit(config,'active','one');self.assertTrue(driver.started.wait(1))
            pending=service.submit(config,'pending','two')
            with self.assertRaises(SpeakerError): service.submit(config,'overflow','three')
            service.cancel_task('two')
            driver.release.set()
            self.assertEqual(wait_done(service,active['id'])['status'],'completed')
            self.assertEqual(service.get(pending['id'])['status'],'cancelled')
            self.assertEqual(len(driver.calls),1)
        finally: driver.release.set();service.close()

    def test_offline_binding_and_play_failure_never_fall_back(self):
        driver=FakeAudio(failure=True);service=SpeakerService(driver)
        try:
            with self.assertRaises(SpeakerError): service.validate(SpeakerSettings(enabled=True,device_id='missing'))
            job=service.submit(SpeakerSettings(enabled=True,device_id='a'),'test')
            result=wait_done(service,job['id'])
            self.assertEqual(result['status'],'failed');self.assertIn('设备离线',result['error'])
            self.assertEqual(driver.calls[0][0],'a')
        finally: service.close()

    def test_runtime_dispatch_is_independent_of_evidence_and_export(self):
        driver=FakeAudio();service=SpeakerService(driver)
        try:
            with tempfile.TemporaryDirectory() as temp:
                manager=TaskManager(Path(temp),speaker_service=service)
                request=TaskRequest(source_id='local-test',source_type='camera',record_violations=False,
                    settings={'incrementId':'increment_001_ppe'},speaker={'enabled':True,'device_id':'a'})
                task=manager.create(request)
                with patch.object(manager.registry,'analyze',return_value=[output()]):
                    manager.analyze_frame(task,np.zeros((20,20,3),np.uint8),0)
                    self.assertEqual(wait_done(service,task.speaker_status['id'])['status'],'completed')
                    task.force_snapshot=True
                    manager.analyze_frame(task,np.zeros((20,20,3),np.uint8),1000)
                self.assertEqual(len(driver.calls),1)
                manager.finish(task,'stopped')
        finally: service.close()

    def test_export_schema_disables_audio(self):
        request=VideoExportRequest(source_id='x',settings={'incrementId':'x'},speaker={'enabled':True,'device_id':'a'})
        self.assertFalse(request.speaker.enabled)

    def test_api_enumeration_test_and_status(self):
        service=SpeakerService(FakeAudio())
        try:
            with patch('api.speakers.speakers',service),TestClient(app) as client:
                self.assertEqual(len(client.get('/api/v1/speakers').json()['devices']),2)
                self.assertEqual(client.post('/api/v1/speakers/test',json={'speaker':{'enabled':True}}).status_code,422)
                response=client.post('/api/v1/speakers/test',json={'speaker':{'enabled':True,'device_id':'a'},'text':'你好'})
                self.assertEqual(response.status_code,200,response.text)
                key=response.json()['id'];wait_done(service,key)
                self.assertEqual(client.get('/api/v1/speakers/jobs/'+key).json()['status'],'completed')
                self.assertEqual(client.get('/api/v1/speakers/jobs/missing').status_code,404)
                self.assertEqual(client.post('/api/v1/speakers/test',json={'speaker':{'enabled':True,'device_id':'missing'}}).status_code,503)
        finally: service.close()


if __name__=='__main__': unittest.main()
