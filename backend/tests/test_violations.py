import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import cv2
import numpy as np
from fastapi.testclient import TestClient
from common.schemas import AlarmRecord, Annotation, IncrementOutput, Metric, TaskRequest
from common.time_ocr import parse_overlay_time
from runtime.violation_store import ViolationStore
from runtime.manager import TaskManager
from main import app


TIME='2026-10-20T08:48:21'
SAVED='2026-10-22T09:00:00+08:00'

def ocr(value=TIME):
    model=Mock()
    model.read.return_value={'value':value,'source':'ocr' if value else 'unrecognized','ocr_text':'2026年10月20日 星期日 08:48:21' if value else '', 'confidence':.98,'roi':[0,0,1,.2],'error':None if value else '未识别'}
    return model


def output(improper=1,sampled=True,increment='increment_001_ppe'):
    return IncrementOutput(task_id='task',camera_id='camera',increment_id=increment,frame_id=0,timestamp_ms=0,sampled=sampled,
        statistics=[Metric(key='improper_attire',name='不规范着装人数',value=improper,unit='人')],
        annotations=[Annotation(id='a',coordinates=(.1,.2,.3,.4),label='不规范着装',class_name='improper_attire',confidence=.9,level='warning')] if improper else [])


def task(source_type='file'):
    return SimpleNamespace(request=TaskRequest(source_id='video',source_type=source_type,source_code='camera_001',source_name='入口',record_violations=True,settings={'incrementId':'increment_001_ppe'}),
        id='task',metadata={'name':'video.mp4'},cycle_index=1,segment_index=1,model_versions={'increment_001_ppe':'3.0.0'})


class ViolationTests(unittest.TestCase):
    def test_chinese_timestamp_formats_and_invalid_date(self):
        for text in ['2026年10月20日 星期日 08:48:21','2026-10-20 08:48:21','２０２６年１０月２０日　０８：４８：２１']:
            self.assertEqual(parse_overlay_time(text).isoformat(),TIME)
        for text in ['2026年2月30日 08:48:21','2026年10月20日 28:48:21','08:48:21','2026年10月20日']:
            self.assertIsNone(parse_overlay_time(text))

    def test_original_jpg_metadata_and_second_precision_collision_without_dedup(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=ViolationStore(tmp,ocr()); frame=np.full((80,120,3),77,np.uint8)
            first=store.save(task(),frame,[output()],1000,SAVED)[0]
            second=store.save(task(),frame,[output()],6000,SAVED)[0]
            self.assertNotEqual(first,second);self.assertEqual(store.query()['total'],2)
            record,path=store.get(first);other,otherpath=store.get(second)
            self.assertEqual(path.parent,Path(tmp)/'camera_001'/'2026-10-20'/'increment_001_ppe')
            self.assertEqual(path.name,'08-48-21_[1].json')
            self.assertEqual(otherpath.name,'08-48-21_[1]_2.json')
            png=cv2.imdecode(np.fromfile(store.contained(record['image_path']),np.uint8),cv2.IMREAD_COLOR)
            self.assertEqual(png.shape,frame.shape)
            self.assertLessEqual(float(np.abs(png.astype(float)-frame.astype(float)).max()),3)
            self.assertEqual(record['image_format'],'jpg');self.assertEqual(record['image_quality'],90)
            self.assertEqual(store.contained(record['image_path']).suffix,'.jpg')
            self.assertTrue(store.contained(record['image_path']).read_bytes().startswith(b'\xff\xd8'))
            self.assertEqual(record['output']['annotations'][0]['coordinates'],[.1,.2,.3,.4])
            self.assertEqual(record['categories'],['improper_attire'])
            self.assertEqual(record['non_violation_boxes'],[])
            self.assertEqual([(m['key'],m['value']) for m in record['output']['statistics']],[('improper_attire',1)])
            self.assertEqual([a['class_name'] for a in record['output']['annotations']],['improper_attire'])
            self.assertEqual(record['timestamp']['source'],'ocr')
            self.assertNotIn('review',json.loads(path.read_text(encoding='utf-8')))

    def test_no_records_for_compliant_cached_or_fire_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            reader=ocr();store=ViolationStore(tmp,reader)
            compliant=output(0)
            compliant.annotations.append(Annotation(id='green',coordinates=(.3,.1,.6,.8),label='',
                class_name='compliant_attire',confidence=.8,level='normal'))
            records=store.save(task(),np.zeros((80,120,3),np.uint8),[compliant,output(sampled=False),output(increment='increment_002_fire_smoke')],0,SAVED)
            self.assertEqual(records,[]);reader.read.assert_not_called();self.assertEqual(store.query()['total'],0)

    def test_legacy_single_item_metrics_do_not_trigger_new_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            reader=ocr();store=ViolationStore(tmp,reader)
            legacy=output().model_copy(update={'statistics':[
                Metric(key='person',name='当前人数',value=1),
                Metric(key='no_hardhat',name='未戴安全帽人数',value=1),
                Metric(key='no_safety_vest',name='未穿安全服人数',value=1),
            ]})
            self.assertEqual(store.save(task(),np.zeros((80,120,3),np.uint8),[legacy],0,SAVED),[])
            reader.read.assert_not_called()

    def test_new_evidence_contains_only_improper_people_without_mutating_live_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=ViolationStore(tmp,ocr());frame=np.zeros((80,120,3),np.uint8)
            mixed=output()
            mixed.statistics.append(Metric(key='person',name='调试人数',value=2,display=False))
            mixed.annotations.append(Annotation(id='normal',coordinates=(.5,.2,.7,.8),label='人员',class_name='Person',confidence=.9,level='normal'))
            mixed.annotations.append(Annotation(id='helmet',coordinates=(.5,.2,.6,.3),label='已戴安全帽',class_name='Hardhat',confidence=.9,level='normal'))
            rid=store.save(task(),frame,[mixed],0,SAVED)[0]
            record,_=store.get(rid)
            self.assertEqual(len(record['output']['statistics']),1)
            self.assertEqual(record['output']['statistics'][0]['key'],'improper_attire')
            self.assertEqual([a['id'] for a in record['output']['annotations']],['a'])
            self.assertEqual(record['non_violation_boxes'],[[.5,.2,.7,.8]])
            self.assertEqual(len(mixed.statistics),2)
            self.assertEqual(len(mixed.annotations),3)

    def test_historical_ppe_records_keep_original_categories_counts_and_boxes(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=ViolationStore(tmp,ocr());frame=np.zeros((80,120,3),np.uint8)
            rid=store.save(task(),frame,[output()],0,SAVED)[0]
            legacy,path=store.get(rid)
            legacy.pop('non_violation_boxes')
            legacy['categories']=['no_hardhat']
            legacy['tag']='1-1-0'
            legacy['model_version']='2.1.0'
            legacy['output']['statistics']=[Metric(key='person',name='当前人数',value=1).model_dump(),Metric(key='no_hardhat',name='未戴安全帽人数',value=1).model_dump()]
            legacy['output']['annotations'][0]['class_name']='Person'
            store.atomic_json(path,legacy)
            original=path.read_bytes()
            with store.connect() as db:db.execute('DELETE FROM records')
            fresh=ViolationStore(tmp,ocr())
            self.assertEqual(fresh.query(category='no_hardhat')['total'],1)
            self.assertEqual(fresh.query(category='improper_attire')['total'],0)
            self.assertEqual(fresh.get(rid)[0],legacy)
            self.assertEqual(path.read_bytes(),original)

    def test_danger_area_recording_keeps_its_counts_boxes_and_category(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=ViolationStore(tmp,ocr());frame=np.zeros((80,120,3),np.uint8)
            source=task()
            source.request=TaskRequest(source_id='video',source_code='camera_001',settings={'incrementId':'increment_003_danger_area'})
            intrusion=IncrementOutput(task_id='task',camera_id='camera',increment_id='increment_003_danger_area',frame_id=0,timestamp_ms=0,
                statistics=[Metric(key='person',name='当前人数',value=2),Metric(key='intrusion_person',name='入侵人数',value=1)],
                annotations=[Annotation(id='intruder',coordinates=(.1,.2,.3,.4),label='入侵',class_name='intrusion_person',confidence=.9,level='warning')],
                alarms=[AlarmRecord(id='alarm',kind='intrusion',event_id=1,timestamp_ms=0,first_detected_ms=0)])
            intrusion.annotations.extend([
                Annotation(id='normal', coordinates=(.4,.3,.6,.9), label='人员', class_name='danger_person', confidence=.8, level='normal'),
                Annotation(id='zone', type='polygon', coordinates=(0,0,1,1), label='区域', class_name='danger_zone', confidence=1, level='warning')])
            rid=store.save(source,frame,[intrusion],0,SAVED)[0]
            record,path=store.get(rid)
            self.assertEqual(record['categories'],['intrusion'])
            self.assertEqual(record['tag'],'2-1')
            self.assertEqual(path.name,'08-48-21_[2-1].json')
            self.assertEqual([box['id'] for box in record['output']['annotations']], ['intruder'])
            self.assertEqual(len(intrusion.annotations),3)
            self.assertEqual(record['non_violation_boxes'], [[.4,.3,.6,.9]])
            with patch('api.violations.manager',SimpleNamespace(evidence=store)),TestClient(app) as client:
                listed=client.get('/api/v1/violations').json()['items'][0]
                detail=client.get(f'/api/v1/violations/{rid}').json()
                for result in (listed,detail):
                    self.assertEqual(result['non_violation_boxes'], [[.4,.3,.6,.9]])
                    self.assertEqual([box['id'] for box in result['output']['annotations']], ['intruder'])
                record.pop('non_violation_boxes')
                record['output']['annotations']=intrusion.model_dump(mode='json')['annotations']
                store.atomic_json(path,record)
                before=path.read_bytes()
                self.assertEqual(store.get(rid)[0],detail)
                self.assertEqual(path.read_bytes(),before)
                response=client.get(f'/api/v1/violations/{rid}/people/0')
                self.assertEqual(response.headers['content-type'],'image/jpeg')
                crop=cv2.imdecode(np.frombuffer(response.content,np.uint8),cv2.IMREAD_COLOR)
                self.assertEqual(crop.shape,(16,24,3))
                self.assertEqual(client.get(f'/api/v1/violations/{rid}/people/1').status_code,404)
                record['image_path']='../outside.jpg'
                store.atomic_json(path,record)
                for route in ['image','people/0']:
                    self.assertEqual(client.get(f'/api/v1/violations/{rid}/{route}').status_code,404)

    def test_ocr_failure_does_not_invent_recording_date_for_video(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=ViolationStore(tmp,ocr(None));frame=np.zeros((80,120,3),np.uint8)
            rid=store.save(task(),frame,[output()],30000,SAVED)[0]
            record,path=store.get(rid)
            self.assertEqual(record['date'],'unknown_date');self.assertEqual(path.name,'video-00-00-30_[1].json')
            self.assertIsNone(record['timestamp']['value']);self.assertEqual(record['video_seconds'],30)
            rid=store.save(task('camera'),frame,[output()],30000,SAVED)[0]
            record,path=store.get(rid)
            self.assertEqual(record['date'],'2026-10-22');self.assertEqual(record['timestamp']['source'],'system_fallback')

    def test_legacy_review_is_ignored_without_changing_json_or_old_index_schema(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=ViolationStore(tmp,ocr())
            frame=np.zeros((80,120,3),np.uint8)
            rid,=store.save(task(),frame,[output()],0,SAVED)
            record,path=store.get(rid)
            record['review']={'status':'false_positive','revision':1,'note':'人工备注'}
            record.pop('non_violation_boxes')
            normal=dict(record['output']['annotations'][0], id='normal', class_name='Person', level='normal',
                        coordinates=[.45,.2,.8,.9])
            record['output']['annotations'].extend([
                normal, dict(normal,id='helmet',class_name='Hardhat'), dict(normal,id='zone',type='polygon'),
                dict(normal,id='invalid',coordinates=[.4,.2,None,.9]), dict(normal,id='outside',coordinates=[-.2,0,.8,.9]),
                dict(normal,id='flat',coordinates=[.5,0,.5,1])])
            store.atomic_json(path,record)
            before=path.read_bytes()
            with store.connect() as db:
                db.execute('ALTER TABLE records ADD COLUMN status TEXT')
                db.execute('DELETE FROM records')
            fresh=ViolationStore(tmp,ocr())
            self.assertEqual(fresh.query()['total'],1)
            self.assertNotIn('review', fresh.query()['items'][0])
            self.assertEqual(fresh.query()['items'][0]['non_violation_boxes'], [[.45,.2,.8,.9]])
            self.assertEqual([b['id'] for b in fresh.get(rid)[0]['output']['annotations']], ['a'])
            fresh.save(task(),frame,[output()],1000,SAVED)
            with patch('api.violations.manager',SimpleNamespace(evidence=fresh)),TestClient(app) as client:
                self.assertEqual(client.get('/api/v1/violations',params={'status':'confirmed'}).json()['total'],2)
                self.assertNotIn('review',client.get(f'/api/v1/violations/{rid}/metadata').json())
                self.assertNotIn('review',client.get(f'/api/v1/violations/{rid}').json())
                self.assertEqual(client.get(f'/api/v1/violations/{rid}/people/1').status_code,404)
            self.assertEqual(path.read_bytes(),before)

    def test_query_filters_path_safety_and_failed_json_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=ViolationStore(tmp,ocr());frame=np.zeros((80,120,3),np.uint8)
            rid=store.save(task(),frame,[output(1)],0,SAVED)[0]
            self.assertEqual(store.query(source='camera_001',date='2026-10-20',increment='increment_001_ppe',category='improper_attire')['total'],1)
            self.assertEqual(store.query(category='no_hardhat')['total'],0)
            self.assertEqual(store.query(source="' OR 1=1 --")['total'],0)
            with self.assertRaises(ValueError):store.contained('../outside')
            with self.assertRaises(KeyError):store.get('../outside')
            record,_=store.get(rid);png=store.contained(record['image_path']).read_bytes()
            with patch.object(store,'atomic_json',side_effect=OSError('disk full')):
                with self.assertRaises(OSError):store.save(task(),frame,[output()],0,SAVED)
            self.assertEqual(len(list(Path(tmp).rglob('*.jpg'))),1)
            self.assertEqual(store.contained(record['image_path']).read_bytes(),png)

    def test_records_api_images_and_metadata_are_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=ViolationStore(tmp,ocr());rid=store.save(task(),np.zeros((80,120,3),np.uint8),[output()],0,SAVED)[0]
            with patch('api.violations.manager',SimpleNamespace(evidence=store)),TestClient(app) as client:
                self.assertEqual(client.get('/api/v1/violations').json()['total'],1)
                self.assertEqual(client.get('/api/v1/violations/options').json()['sources'][0]['source_code'],'camera_001')
                self.assertEqual(client.get(f'/api/v1/violations/{rid}/image').headers['content-type'],'image/jpeg')
                self.assertEqual(client.get(f'/api/v1/violations/{rid}/metadata').json()['id'],rid)
                response=client.post(f'/api/v1/violations/{rid}/review',json={'status':'confirmed','note':'已核实','revision':0})
                self.assertEqual(response.status_code,404)
                self.assertNotIn('review',client.get(f'/api/v1/violations/{rid}').json())
                self.assertEqual(client.get('/api/v1/violations',params={'page_size':101}).status_code,422)
                self.assertEqual(client.get('/api/v1/violations/'+'f'*32).status_code,404)

    def test_legacy_png_still_readable_and_new_jpg_does_not_overwrite_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=ViolationStore(tmp,ocr());frame=np.full((80,120,3),77,np.uint8)
            rid=store.save(task(),frame,[output()],0,SAVED)[0]
            record,path=store.get(rid)
            legacy=store.contained(record['image_path']).with_suffix('.png')
            cv2.imencode('.png',frame)[1].tofile(legacy)
            record['image_path']=str(legacy.relative_to(store.root));record.pop('image_format');record.pop('image_quality')
            store.atomic_json(path,record);store.rebuild_index()
            original=legacy.read_bytes()
            with patch('api.violations.manager',SimpleNamespace(evidence=store)),TestClient(app) as client:
                response=client.get(f'/api/v1/violations/{rid}/image')
                self.assertEqual(response.headers['content-type'],'image/png');self.assertEqual(response.content,original)
            new_id=store.save(task(),frame,[output()],5000,SAVED)[0]
            new_record,new_path=store.get(new_id)
            self.assertEqual(new_path.name,'08-48-21_[1]_2.json')
            self.assertTrue(new_record['image_path'].endswith('_2.jpg'))
            self.assertEqual(legacy.read_bytes(),original)
            self.assertEqual(store.get(rid)[0]['image_path'],record['image_path'])

    def test_runtime_saves_only_actual_ppe_samples_and_surfaces_failures(self):
        from test_snapshot_runtime import SnapshotRuntimeTests
        with tempfile.TemporaryDirectory() as tmp:
            manager,model=SnapshotRuntimeTests().manager(Path(tmp));manager.evidence.ocr=ocr()
            model._model.ppe_rows=[([20,20,50,45],.95,1)]
            # 摄像头来源无需为该调度测试上传文件。
            request=TaskRequest(source_id='local-test',source_type='camera',source_code='runtime',record_violations=True,settings={'incrementId':'increment_001_ppe','snapshotInterval':5})
            source=manager.create(request);frame=np.zeros((240,320,3),np.uint8)
            for t in range(0,3000,200):
                a=manager.process_frame(source,frame,t)
            b=manager.process_frame(source,frame,5000)
            for t in range(60000,63000,200):
                c=manager.process_frame(source,frame,t)
            self.assertEqual([p['violation_records'] for p in [a,b,c]],[1,1,2])
            self.assertEqual(manager.evidence.query()['total'],2)
            for t in range(120000,122800,200):
                manager.process_frame(source,frame,t)
            with patch.object(manager.evidence,'save',side_effect=OSError('disk full')):
                packet=manager.process_frame(source,frame,122800)
                self.assertIn('disk full',packet['recording_error'])
            manager.finish(source,'stopped')


if __name__=='__main__':unittest.main()
