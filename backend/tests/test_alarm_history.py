import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
import cv2
import numpy as np
from common.schemas import TaskRequest
from runtime.manager import TaskManager
from increments.increment_002_fire_smoke.inference import FireSmokeDetector

FIRE='increment_002_fire_smoke'


def detector():
    model=FireSmokeDetector()
    model._model=Mock(); model.device='cpu'; model.mapping={0:'fire',1:'smoke'}
    data=Mock()
    data.detach.return_value.cpu.return_value.tolist.return_value=[[10,10,50,50,.4,0],[10,10,50,50,.8,1]]
    model._model.predict.return_value=[SimpleNamespace(boxes=SimpleNamespace(data=data))]
    return model


class AlarmHistoryTests(unittest.TestCase):
    def task(self, root, *, source_type='file', loop=False, start=0):
        manager=TaskManager(root)
        manager.registry.get(FIRE)._model=detector()
        source='a'*32
        if source_type=='file':
            folder=root/'videos'/source; folder.mkdir()
            writer=cv2.VideoWriter(str(folder/'source.avi'),cv2.VideoWriter_fourcc(*'MJPG'),5,(100,100))
            self.assertTrue(writer.isOpened())
            for _ in range(25): writer.write(np.zeros((100,100,3),np.uint8))
            writer.release()
            (folder/'metadata.json').write_text(json.dumps(dict(stored_name='source.avi',fps=5,frames=25,duration_s=5)),encoding='utf-8')
        else: source='local-test'
        task=manager.create(TaskRequest(source_id=source,source_type=source_type,input_id='input-a',loop=loop,
            start_position_ms=start,settings={'incrementId':FIRE}))
        return manager,task

    def test_separate_confirmation_times_and_no_duplicate_per_frame(self):
        with tempfile.TemporaryDirectory() as tmp:
            model=detector(); session=model.create_session()
            deltas=[]
            for i in range(21):
                output=model.infer(np.zeros((100,100,3),np.uint8),task_id='a',camera_id='b',frame_id=i,timestamp_ms=i*200,session=session)
                deltas.extend(output.alarms)
                if i==10:
                    self.assertEqual({a.class_name:a.level for a in output.annotations},{'fire':'warning','smoke':'info'})
            self.assertEqual([(a.kind,a.timestamp_ms) for a in deltas],[('fire',2000),('smoke',3000)])
            counts={m.key:m.value for m in output.statistics}
            self.assertEqual((counts['fire_alarm_events'],counts['smoke_alarm_events']),(1,1))
            self.assertEqual(counts['alarm_events'],1) # 同区域旧合并计数仅保留兼容。

    def test_video_offset_seek_persistence_and_task_totals(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); manager,task=self.task(root,start=1000)
            for _ in range(20): manager.next_frame(task)
            self.assertEqual([a['video_seconds'] for a in task.alarm_records],[3,4])
            self.assertTrue(all(a['occurred_at'] is None for a in task.alarm_records))
            manager.seek(task,0,1)
            for _ in range(17): packet=manager.next_frame(task)
            self.assertEqual(task.alarm_counts,{'fire':2,'smoke':2})
            self.assertEqual(len({a['id'] for a in task.alarm_records}),4)
            metrics={m['key']:m for m in packet['output']['statistics']}
            self.assertEqual(metrics['smoke_alarm_events']['value'],2)
            self.assertEqual(metrics['smoke_alarm_events']['scope'],'task_total')
            manager.finish(task,'stopped')
            records=[json.loads(line) for line in (root/'results'/task.id/'alarms.jsonl').read_text(encoding='utf-8').splitlines()]
            self.assertEqual(records,task.snapshot()['alarm_records'])
            self.assertEqual([a['segment_index'] for a in records],[1,1,2,2])
            saved=json.loads((root/'results'/task.id/'summary.json').read_text(encoding='utf-8'))
            self.assertEqual(saved['alarm_counts'],{'fire':2,'smoke':2})

    def test_fire_recurs_while_smoke_remains_same_region(self):
        model=detector(); session=model.create_session(); records=[]
        data=model._model.predict.return_value[0].boxes.data
        for i in range(71):
            rows=[[10,10,50,50,.8,1]]
            if i <= 20 or i >= 55: rows.append([10,10,50,50,.4,0])
            data.detach.return_value.cpu.return_value.tolist.return_value=rows
            output=model.infer(np.zeros((100,100,3),np.uint8),task_id='a',camera_id='b',frame_id=i,timestamp_ms=i*200,session=session)
            records.extend(output.alarms)
        self.assertEqual([(a.kind,a.occurrence) for a in records],[('fire',1),('smoke',1),('fire',2)])
        self.assertEqual(len({a.event_id for a in records}),1)
        counts={m.key:m.value for m in output.statistics}
        self.assertEqual((counts['fire_alarm_events'],counts['smoke_alarm_events']),(2,1))

    def test_loop_retains_totals_and_new_task_starts_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); manager,task=self.task(root,loop=True)
            for _ in range(42): packet=manager.next_frame(task)
            self.assertEqual(task.alarm_counts,{'fire':2,'smoke':2})
            self.assertEqual([a['cycle_index'] for a in task.alarm_records],[1,1,2,2])
            self.assertEqual(next(m['scope'] for m in packet['output']['statistics'] if m['key']=='fire_alarm_events'),'task_total')
            # 未停止的同一输入源会复用当前后台任务，停止后才建立独立任务。
            self.assertIs(manager.create(task.request), task)
            manager.finish(task,'stopped')
            other=manager.create(task.request)
            self.assertNotEqual(other.id, task.id)
            self.assertEqual(other.alarm_counts,{'fire':0,'smoke':0})
            self.assertEqual(other.alarm_records,[])
            manager.finish(other,'stopped')

    def test_camera_uses_wall_clock_and_independent_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); manager,task=self.task(root,source_type='camera')
            before=datetime.now(timezone.utc)
            for i in range(17): manager.process_frame(task,np.zeros((100,100,3),np.uint8),i*200)
            after=datetime.now(timezone.utc)
            self.assertEqual(task.alarm_counts,{'fire':1,'smoke':1})
            for record in task.alarm_records:
                self.assertEqual(record['source_type'],'camera')
                self.assertIsNone(record['video_seconds'])
                when=datetime.fromisoformat(record['occurred_at'])
                self.assertLessEqual(before,when)
                self.assertLessEqual(when,after)
                self.assertEqual(when.utcoffset().total_seconds(),8*3600)
            manager.finish(task,'stopped')

    def test_stop_during_frame_encoding_keeps_record_and_final_totals(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); manager,task=self.task(root)
            for _ in range(10): manager.next_frame(task)
            encode=cv2.imencode
            def stop_and_encode(*args,**kwargs):
                task.stop.set()
                return encode(*args,**kwargs)
            with patch('runtime.manager.cv2.imencode',side_effect=stop_and_encode):
                self.assertIsNone(manager.next_frame(task))
            manager.finish(task,'stopped')
            self.assertEqual(len(task.alarm_records),1)
            self.assertEqual(next(m['value'] for m in task.snapshot()['last_output']['statistics'] if m['key']=='fire_alarm_events'),1)


if __name__=='__main__': unittest.main()
