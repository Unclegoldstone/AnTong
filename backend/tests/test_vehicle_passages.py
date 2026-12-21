"""通行存储、查询、清理和共享照片回归。"""
import csv
import json
from datetime import datetime
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import cv2
from fastapi.testclient import TestClient
import numpy as np

from common.schemas import TaskRequest, Settings
from increments.increment_004_vehicle_speed.inference import INCREMENT_ID, VehicleSpeedDetector
from runtime.manager import TaskManager
from runtime.violation_store import ViolationStore
from main import app


class PassageTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.manager = TaskManager(self.root, ocr=Mock(read=Mock(return_value={'value':'2026-12-16T11:30:00'})))
        self.store = self.manager.evidence
        self.archive = self.store.passages
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.addCleanup(self.manager.shutdown)
        for target in ['api.passages.manager','api.violations.manager']:
            mock = patch(target, self.manager)
            mock.start()
            self.addCleanup(mock.stop)
        self.url = '/api/v1/vehicle-passages'
        self.manager.video = lambda _: (Path(__file__),dict(name='road.mp4', frames=1000, fps=25,duration_s=40))
        self.detector = VehicleSpeedDetector()
        self.manager.registry.get(INCREMENT_ID)._model = self.detector

    def drive(self, mode='all', source='north', enabled=True, reference='test', reverse=False, speed=36):
        settings = Settings(incrementId=INCREMENT_ID,vehicleSpeed=dict(
            length=40,width=10,maxSpeed=30,captureMode=mode,imageQuality=84,
            points=[(.1,.9),(.9,.9),(.9,.1),(.1,.1)]))
        task = self.manager.create(TaskRequest(settings=settings, source_id='video',input_id=reference,
            source_name='=Station',source_code=source,record_violations=enabled))
        image = np.zeros((400,800,3),np.uint8)
        for i in range(66):
            y = 32-i*.5 if reverse else i*.5
            self.detector.predict = lambda *_: [(160,320-8*y,240,360-8*y,1,.86)]
            t = i*1800/speed
            self.manager.analyze_frame(task,image,t,t,i)
            task.frames += 1
        self.manager.finish(task)
        self.assertIsNone(task.recording_error)
        return task

    def test_both_directions_queries_csv_and_shared_file(self):
        self.assertEqual(self.drive(reverse=True,speed=30).violation_records,0)
        self.assertEqual(self.drive(source='south').violation_records,1)
        page = self.client.get(self.url,params={'page_size':1}).json()
        self.assertEqual(page['totals'],dict(total=2,normal=1,overspeed=1,average=33,maximum=36,rate=50))
        self.assertEqual(len(page['items']),1)
        self.assertEqual(page['items'][0]['record_no'],2)
        self.assertNotIn('target_id',page['items'][0])
        older = self.client.get(self.url,params={'page_size':1,'page':2}).json()
        self.assertEqual(older['items'][0]['record_no'],1)
        query = dict(start='2026-12-16T11:30',end='2026-12-16T11:31',source='north',
                     status='normal',direction='far_to_near')
        normal, = self.client.get(self.url,params=query).json()['items']
        self.assertEqual(normal['record_no'],1)
        self.assertEqual(normal['speed_kmh'],30)
        self.assertEqual(normal['photo_status'],'saved')
        self.assertLess(normal['video_seconds'],normal['confirmation_seconds'])
        response = self.client.get(self.url+'/'+normal['id']+'/image?download=true')
        self.assertIn('attachment',response.headers['content-disposition'])
        frame = cv2.imdecode(np.frombuffer(response.content,np.uint8),1)
        self.assertGreater(frame[:,:,1].max(),180)
        # JPEG 有色度子采样，验证绿框和文字区域中的主色，不按单个噪声像素判定。
        green = (frame[:,:,1].astype(int)-frame[:,:,2].astype(int)) > 70
        self.assertGreater(green.sum(), 200)
        violation, = self.store.query()['items']
        self.assertEqual(violation['image_quality'],84)
        self.assertEqual(violation['passage']['record_no'],2)
        self.assertEqual(violation['id'],page['items'][0]['id'])
        self.assertEqual(self.client.get('/api/v1/violations/'+violation['id']+'/image').content,
                         self.archive.image(violation['id']).read_bytes())
        self.assertEqual(len(list(self.root.rglob('*.jpg'))),4)
        for row,reverse in [(normal,True),(violation,False)]:
            images = []
            for gate,frame_id in [('entry',4),('exit',60)]:
                item = row['photos'][gate]
                self.assertEqual(item['status'],'saved')
                self.assertEqual(item['frame_id'],frame_id)
                url = self.url+'/'+row['id']+'/image?gate='+gate
                response = self.client.get(url+'&download=true')
                self.assertEqual(response.status_code,200)
                self.assertIn('_'+gate+'.jpg',response.headers['content-disposition'])
                images.append(response.content)
                if not reverse:
                    self.assertEqual(response.content,(self.store.root/item['image_path']).read_bytes())
                    self.assertIn('入口' if gate=='entry' else '出口',item['annotation']['label'])
            self.assertNotEqual(*images)
            self.assertLess(row['photos']['entry']['video_seconds'],row['photos']['exit']['video_seconds'])
        self.assertEqual(self.client.get(url.replace('gate=exit','gate=other')).status_code,422)
        csv_data = self.client.get(self.url+'/export.csv',params=query).content.decode('utf-8-sig')
        header,row = list(csv.reader(StringIO(csv_data)))
        self.assertEqual(row[0],normal['id'])
        self.assertNotIn('车辆ID',header)
        self.assertEqual(row[header.index('记录号')],'1')
        csv_data = self.client.get(self.url+'/export.csv',params={'status':'overspeed'}).content.decode('utf-8-sig')
        cols,over = list(csv.reader(StringIO(csv_data)))
        self.assertEqual(over[cols.index('记录号')],'2')
        self.assertIn('入口视频位置(秒)',header)
        self.assertAlmostEqual(float(row[-3]),.24)
        self.assertAlmostEqual(float(row[-1]),3.6)
        self.assertEqual(row[2],"'=Station")
        self.assertEqual(self.client.get(self.url,params=dict(start=query['end'],end=query['start'])).status_code,422)
        self.assertEqual(self.client.get(self.url,params=dict(direction='bad')).status_code,422)
        self.assertEqual(self.client.get(self.url+'/invalid/image').status_code,404)

    def test_number_migration_restart_cleanup_and_rebuild(self):
        # 模拟旧索引及没有记录号的旧版双图证据。两次任务使用相同的跟踪 ID。
        self.drive(source='north')
        self.drive(source='south')
        expected = {}
        originals = {}
        with self.store.connect() as db:
            for row in db.execute('SELECT id,source_code,metadata_path FROM passages').fetchall():
                path = self.store.root/row['metadata_path']
                data = json.loads(path.read_bytes())
                data['passage'].pop('record_no')
                number = 1 if row['source_code']=='south' else 2
                expected[row['id']] = number
                data['saved_at'] = f'2026-12-16T11:00:0{number}+08:00'
                self.store.atomic_json(path,data)
                originals[path] = path.read_bytes()
                db.execute("UPDATE passages SET saved_at=?,summary=json_remove(summary,'$.record_no') WHERE id=?",
                           (data['saved_at'],row['id']))
            db.execute('DROP INDEX passage_number')
            db.execute('ALTER TABLE passages DROP COLUMN record_no')

        def check(store):
            self.assertEqual({r['id']:r['record_no'] for r in store.passages.rows({})},expected)
            for ident,number in expected.items():
                self.assertEqual(store.get(ident)[0]['passage']['record_no'],number)

        migrated = ViolationStore(self.store.root)
        check(migrated)
        self.assertTrue(all(p.read_bytes()==data for p,data in originals.items()))
        self.drive('none')
        latest, = [r for r in self.archive.rows({}) if r['id'] not in expected]
        expected[latest['id']] = 3
        check(ViolationStore(self.store.root))
        migrated.passages.expire('north','test',datetime.fromisoformat('2099-01-01T00:00:00+08:00'))
        check(migrated)
        self.store.db.unlink()
        check(ViolationStore(self.store.root))

    def test_empty_browser_filters_and_clear(self):
        filters = {'start':'','end':'','status':'','direction':'','source':''}
        self.assertEqual(self.client.get(self.url,params=filters).json()['totals']['total'],0)
        self.assertEqual(self.client.get(self.url+'/export.csv',params=filters).status_code,200)
        self.assertEqual(self.client.get(self.url,params={'start':'invalid'}).status_code,422)

    def test_modes(self):
        self.drive('overspeed',speed=27)
        self.drive('overspeed')
        self.drive('none')
        self.drive(enabled=False)
        rows = self.archive.query({})['items']
        self.assertCountEqual([r['photo_status'] for r in rows],['disabled','saved','disabled'])
        self.assertEqual(len(list(self.root.rglob('*.jpg'))),2)
        self.assertEqual(self.store.query()['total'],2)

    def test_cleaner_runs_only_on_enabled_analysis(self):
        settings = Settings(incrementId=INCREMENT_ID, vehicleSpeed=dict(
            points=[(0,1),(1,1),(1,0),(0,0)], autoCleanup=True))
        with patch.object(self.archive, 'expire') as cleanup:
            for enabled, purpose in [(False,'analysis'), (True,'export'), (True,'analysis')]:
                req = TaskRequest(source_id='video',input_id='cameraA',source_code='north',
                                  record_violations=enabled,settings=settings)
                task = self.manager.create(req,purpose=purpose)
                self.manager.finish(task)
                if not enabled or purpose == 'export':
                    cleanup.assert_not_called()
            cleanup.assert_called_once()
            self.assertEqual(cleanup.call_args.args[:2],('north','cameraA'))

    def test_legacy_single_image_and_rebuild(self):
        self.drive()
        data, path = self.store.get(self.store.query()['items'][0]['id'])
        data['passage'].pop('record_no')
        photos = data.pop('photos')
        jpg = path.with_suffix('.jpg')
        (self.store.root/photos['entry']['image_path']).rename(jpg)
        (self.store.root/photos['exit']['image_path']).unlink()
        data.update(schema_version=1,image_path=str(jpg.relative_to(self.store.root)))
        self.store.atomic_json(path,data)
        self.store.db.unlink()
        rebuilt = ViolationStore(self.store.root)
        row, = rebuilt.passages.query({})['items']
        self.assertNotIn('photos',row)
        self.assertEqual(row['record_no'],1)
        self.assertEqual(rebuilt.get(row['id'])[0]['passage']['record_no'],1)
        self.assertEqual(rebuilt.passages.image(row['id']),jpg)
        self.manager.evidence = rebuilt
        url = self.url+'/'+row['id']+'/image'
        self.assertEqual(self.client.get(url).content,jpg.read_bytes())
        for gate in ('entry','exit'):
            self.assertEqual(self.client.get(url+'?gate='+gate).status_code,404)
        rebuilt.passages.expire('north','test',datetime.fromisoformat('2099-01-01T00:00:00+08:00'))
        self.assertFalse(jpg.exists())

    def test_partial_rebuild_preserves_remaining_gate(self):
        self.drive()
        row, = self.archive.query({})['items']
        self.archive.image(row['id'],'entry').unlink()
        self.store.db.unlink()
        rebuilt = ViolationStore(self.store.root)
        row, = rebuilt.passages.query({})['items']
        self.assertEqual(row['photos']['entry']['status'],'missing')
        self.assertEqual(row['photos']['exit']['status'],'saved')
        self.assertEqual(rebuilt.passages.image(row['id']),rebuilt.passages.image(row['id'],'exit'))

    def test_retention_and_rebuild(self):
        self.drive()
        self.drive(reference='other',speed=28)
        row, = self.archive.query(dict(status='overspeed'))['items']
        self.archive.expire('north','test',datetime.fromisoformat('2000-01-01T00:00:00+08:00'))
        self.assertTrue(self.archive.image(row['id']).exists())
        self.archive.expire('north','test',datetime.fromisoformat('2099-01-01T00:00:00+08:00'))
        self.assertEqual(len(list(self.root.rglob('*.jpg'))),2)
        self.assertEqual(self.client.get(self.url+'/'+row['id']+'/image').status_code,404)
        self.store.db.unlink()
        rebuilt = ViolationStore(self.store.root)
        self.assertEqual(rebuilt.passages.query({})['totals']['total'],2)
        self.assertEqual(rebuilt.query()['items'][0]['photo_status'],'expired')
        self.assertIsNone(rebuilt.query()['items'][0]['image_path'])
        self.assertTrue(all(p['status']=='expired' and p['image_path'] is None
                            for p in rebuilt.query()['items'][0]['photos'].values()))
