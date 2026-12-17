"""按采样窗口记录统计，只有确认违规才保存证据。"""
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import cv2
from fastapi import HTTPException
import numpy as np
from starlette.routing import Match

from common.schemas import Annotation, Metric
from api import violations
from runtime.violation_store import ViolationStore
from test_violations import SAVED, ocr, output, task


def inspection(start=0, status='completed', violations=False):
    counts = dict(total_people=2, compliant=2, improper_attire=0,
                  no_helmet=0, no_vest=0, both_missing=0)
    boxes = []
    if violations:
        counts.update(total_people=4, improper_attire=2, no_helmet=2, no_vest=1, both_missing=1)
        for i, vest in enumerate((False, None)):
            boxes.append(Annotation(id=f'a{i}', target_id=f'p{i}', class_name='improper_attire',
                label='违规', confidence=.9, level='warning', attributes={'helmet':False, 'vest':vest},
                coordinates=(.5*i, .25, .5*i+.25, 1.)))
    return output(sampled=status == 'completed').model_copy(update={
        'timestamp_ms':start+1000, 'inspection':{'status':status, 'window_start_ms':start,
                                               'collected':5 if status=='completed' else 1, 'expected':5},
        'statistics':[Metric(key=k, name=k, value=v) for k,v in counts.items()], 'annotations':boxes})


class PPEStorageTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.reader = ocr()
        self.store = ViolationStore(root.name, self.reader)
        self.frame = np.full((80, 120, 3), 80, np.uint8)
        self.task = task()
        self.archive = self.store.root / 'camera_001' / SAVED[:10] / 'inspections' / 'history.jsonl'

    def store_sample(self, sample, saved_at=SAVED):
        return self.store.save(self.task, self.frame, [sample], sample.timestamp_ms, saved_at)

    def test_only_terminal_windows_are_persisted_and_incomplete_discards_cached_values(self):
        for state in ('waiting', 'collecting', 'snapshot'):
            self.assertEqual(self.store_sample(inspection(status=state, violations=True)), [])
        self.assertEqual(self.store_sample(inspection()), [])
        self.assertEqual(self.store_sample(inspection(60000, 'incomplete', True)), [])
        self.reader.read.assert_not_called()
        self.assertEqual(self.store.query()['total'], 0)
        self.assertFalse(list(self.store.root.rglob('*.json')))
        self.assertEqual(list(self.archive.parent.iterdir()), [self.archive])
        rows = [json.loads(line) for line in self.archive.read_bytes().splitlines()]
        self.assertEqual([row['inspection']['status'] for row in rows], ['completed', 'incomplete'])
        self.assertIsNone(rows[1]['statistics'])
        self.assertFalse(list(self.store.root.rglob('*.jpg')))
        result = self.store.inspections()
        self.assertEqual(result['totals'], dict(completed=1, incomplete=1, violating_inspections=0,
            pending_records=0, pending_people=0,
            total_people=2, compliant=2, improper_attire=0, no_helmet=0, no_vest=0, both_missing=0))
        skipped = next(x for x in result['items'] if x['inspection']['status']=='incomplete')
        self.assertIsNone(skipped['statistics'])
        self.assertIsNone(skipped['violation_id'])

    def test_daily_history_is_partitioned_by_source_and_save_date_without_duplicates(self):
        for start in (0, 60000, 120000, 60000):
            self.store_sample(inspection(start))
        self.store_sample(inspection(180000), '2026-10-23T00:00:00+08:00')
        self.task.request.source_code = 'camera_002'
        self.task.id = 'other-task'
        self.store_sample(inspection())
        files = {path.relative_to(self.store.root).as_posix(): len(path.read_bytes().splitlines())
                 for path in self.store.root.rglob('*.jsonl')}
        self.assertEqual(files, {
            'camera_001/2026-10-22/inspections/history.jsonl': 3,
            'camera_001/2026-10-23/inspections/history.jsonl': 1,
            'camera_002/2026-10-22/inspections/history.jsonl': 1,
        })
        self.assertFalse(list(self.store.root.rglob('*.json')))
        before = self.store.inspections()
        self.assertEqual(before['total'], 5)
        self.store.db.unlink()
        fresh = ViolationStore(self.store.root, self.reader)
        self.assertEqual(fresh.inspections(), before)
        self.assertEqual(fresh.inspections(source='camera_001', date=SAVED[:10])['total'], 3)

    def test_history_rebuild_skips_bad_lines_and_recovers_after_a_partial_write(self):
        self.store_sample(inspection())
        first_line = self.archive.read_bytes()
        with self.archive.open('ab') as stream:
            stream.write(first_line + b'\ninvalid\n{}\n{"source_name":"\xe5\x85')
        self.store_sample(inspection(60000, 'incomplete'))
        before = self.store.inspections()
        self.assertEqual(before['total'], 2)
        self.store.db.unlink()
        fresh = ViolationStore(self.store.root, self.reader)
        self.assertEqual(fresh.inspections(), before)

    def test_evidence_matches_people_survives_rebuild_and_preserves_original(self):
        self.store_sample(inspection())
        sample = inspection(60000, violations=True)
        sample.annotations.insert(0, Annotation(id='green', class_name='compliant_attire',
            label='', level='normal', confidence=.9, coordinates=(.1,.2,.4,.8)))
        sample.annotations.insert(2, Annotation(id='second', class_name='compliant_attire',
            label='', level='normal', confidence=0, coordinates=(.8,.2,1.,.8),
            attributes={'helmet':None,'vest':None}))
        rid, = self.store_sample(sample)
        self.assertEqual(len(sample.annotations), 4)
        record, path = self.store.get(rid)
        expected = [[.1,.2,.4,.8], [.8,.2,1.,.8]]
        saved = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(saved['non_violation_boxes'], expected)
        self.assertEqual([box['id'] for box in saved['output']['annotations']], ['a0','a1'])
        self.assertEqual(record, dict(saved, person_reviews=[None, None], pending_people=2))
        self.assertEqual(self.store_sample(sample), [])
        self.reader.read.assert_called_once()
        self.assertEqual(len(list(self.store.root.rglob('*.jpg'))), 4)
        self.assertEqual(len(self.archive.read_bytes().splitlines()), 1)
        self.assertTrue((self.frame == 80).all())
        self.assertEqual(record['inspection_summary']['violation_id'], rid)
        self.assertEqual(record['inspection_summary']['date'], SAVED[:10])
        self.assertEqual(record['date'], '2026-10-20')  # 文件名仍按画面 OCR。
        self.assertEqual({m['key']:m['value'] for m in record['output']['statistics']},
                         record['inspection_summary']['statistics'])
        self.assertNotIn('unknown', record['inspection_summary']['statistics'])
        self.assertEqual([x['target_id'] for x in record['person_images']], ['p0', 'p1'])
        self.assertEqual([x['vest'] for x in record['person_images']], [False, None])
        self.assertEqual([x['helmet'] for x in record['person_images']], [False, False])
        self.assertNotIn('review', record)
        before = self.store.inspections()
        self.store.db.unlink()
        fresh = ViolationStore(self.store.root, self.reader)
        self.assertEqual(fresh.query()['total'], 1)
        self.assertEqual(fresh.query()['items'][0]['non_violation_boxes'], expected)
        self.assertEqual(fresh.inspections(), before)
        self.assertEqual(fresh.inspections()['totals'], dict(completed=2, incomplete=0, violating_inspections=0,
            pending_records=1, pending_people=2, total_people=6, compliant=4, improper_attire=0,
            no_helmet=0, no_vest=0, both_missing=0))

    def test_legacy_counts_merge_in_existing_index_and_after_json_rebuild(self):
        rid, = self.store_sample(inspection(violations=True))
        # Recreate both original 4.1 formats, including a stale count on an interrupted window.
        self.archive.parent.mkdir(parents=True, exist_ok=True)
        for sample in (inspection(60000), inspection(120000, 'incomplete')):
            summary = self.store._inspection(self.task, sample, 'camera_001', sample.timestamp_ms, SAVED)
            self.store.atomic_json(self.archive.with_name(summary['id'] + '.json'), summary)
        originals = {}
        for path in self.store.root.rglob('*.json'):
            item = json.loads(path.read_text(encoding='utf-8'))
            summary = item.get('inspection_summary', item)
            if summary['inspection']['status'] == 'incomplete':
                summary['statistics'] = dict(total_people=9, compliant=2, improper_attire=1, unknown=6)
            else:
                summary['statistics'].update(compliant=1, unknown=1)
            if 'output' in item:
                metrics = item['output']['statistics']
                next(m for m in metrics if m['key']=='compliant')['value'] = 1
                metrics.append(dict(key='unknown', value=1, name='待确认人数'))
            self.store.atomic_json(path, item)
            originals[path] = path.read_bytes()
            with self.store.connect() as db:
                self.store._index_inspection(db, summary)
        self.store_sample(inspection(180000))

        for rebuild in (False, True):
            if rebuild:
                self.store.db.unlink()
                self.store = ViolationStore(self.store.root, self.reader)
            for page in range(1, 5):
                result = self.store.inspections(task_id='task', page_size=1, page=page)
                self.assertEqual(result['totals'], dict(completed=3, incomplete=1, violating_inspections=0,
                    pending_records=1, pending_people=2, total_people=8, compliant=6, improper_attire=0,
                    no_helmet=0, no_vest=0, both_missing=0))
                row, = result['items']
                if row['inspection']['status'] == 'completed':
                    self.assertEqual(row['statistics']['compliant'], 2)
                    self.assertNotIn('unknown', row['statistics'])
                else:
                    self.assertIsNone(row['statistics'])
            detail, _ = self.store.get(rid)
            counts = detail['inspection_summary']['statistics']
            self.assertEqual(counts['compliant'], 2)
            self.assertNotIn('unknown', counts)
            self.assertEqual({m['key']:m['value'] for m in detail['output']['statistics']}, counts)
            self.assertEqual([p['vest'] for p in detail['person_images']], [False, None])
            self.assertEqual(originals, {path:path.read_bytes() for path in originals})

    def test_legacy_output_saves_binary_counts_without_mutating_input(self):
        sample = inspection(violations=True)
        next(m for m in sample.statistics if m.key == 'compliant').value = 1
        sample.statistics.append(Metric(key='unknown', name='待确认人数', value=1))
        before = sample.model_dump()
        rid, = self.store_sample(sample)
        self.assertEqual(sample.model_dump(), before)
        _, path = self.store.get(rid)
        record = json.loads(path.read_text(encoding='utf-8'))
        counts = record['inspection_summary']['statistics']
        self.assertEqual(counts['compliant'], 2)
        self.assertNotIn('unknown', counts)
        self.assertEqual({m['key']:m['value'] for m in record['output']['statistics']}, counts)

    def test_history_filters_paging_and_image_routes(self):
        rid, = self.store_sample(inspection(0, violations=True))
        self.store_sample(inspection(60000))
        old, = self.store_sample(output())
        with patch('api.violations.manager', SimpleNamespace(evidence=self.store)):
            scope = {'type':'http', 'method':'GET', 'path':'/api/v1/violations/inspections'}
            route = next(r for r in violations.router.routes if r.matches(scope)[0] == Match.FULL)
            self.assertIs(route.endpoint, violations.inspections)
            result = route.endpoint(source='camera_001', task_id='task', date=SAVED[:10], page_size=1, page=2)
            self.assertEqual(result['total'], 2)
            self.assertEqual(len(result['items']), 1)
            self.assertEqual(result['totals']['total_people'], 6)
            for field in ('source', 'task_id', 'date'):
                empty = route.endpoint(page=1, page_size=1, **{field:'other'})
                self.assertEqual(empty['total'], 0)
                self.assertEqual(sum(empty['totals'].values()), 0)
            responses = {'image':violations.image(rid), 'overview':violations.overview(rid),
                         'people/0':violations.person_image(rid,0), 'people/1':violations.person_image(rid,1)}
            for suffix, response in responses.items():
                self.assertEqual(response.headers['content-type'], 'image/jpeg')
                img = cv2.imdecode(np.frombuffer(Path(response.path).read_bytes(), np.uint8), cv2.IMREAD_COLOR)
                self.assertEqual(img.shape, (60, 30, 3) if suffix.startswith('people') else self.frame.shape)
                if suffix == 'overview':
                    self.assertGreater(img[:, :, 2].max(), 155)
                else:
                    self.assertTrue((img == 80).all())
            fallback = violations.person_image(old, 0)
            crop = cv2.imdecode(np.frombuffer(fallback.body, np.uint8), cv2.IMREAD_COLOR)
            self.assertEqual(crop.shape, (16, 24, 3))
            self.store.contained(self.store.get(rid)[0]['person_images'][0]['image_path']).unlink()
            fallback = violations.person_image(rid, 0)
            crop = cv2.imdecode(np.frombuffer(fallback.body, np.uint8), cv2.IMREAD_COLOR)
            self.assertEqual(crop.shape, (60, 30, 3))
            for key, index in ((rid, -1), (rid, 2), (old, 1), (old, None)):
                with self.assertRaises(HTTPException) as exc:
                    if index is None:
                        violations.overview(key)
                    else:
                        violations.person_image(key, index)
                self.assertEqual(exc.exception.status_code, 404)

    def test_recording_switch_and_idempotency_by_task_cycle_segment(self):
        sample = inspection(violations=True)
        self.task.request.record_violations = False
        self.store_sample(sample)
        self.task.request.record_violations = True
        self.task.force_snapshot = True
        self.store_sample(sample)
        self.task.force_snapshot = False
        self.store_sample(sample.model_copy(update={'sampled':False}))
        self.assertEqual(self.store.inspections()['total'], 0)
        self.reader.read.assert_not_called()
        for name, cycle, segment in [('task',1,1), ('task',1,2), ('task',2,1), ('another',1,1)]:
            self.task.id, self.task.cycle_index, self.task.segment_index = name, cycle, segment
            self.assertEqual(len(self.store_sample(sample)), 1)
            self.assertEqual(self.store_sample(sample), [])
        self.assertEqual(self.store.inspections()['total'], 4)
        self.assertEqual(self.store.inspections(task_id='task')['total'], 3)
        self.assertEqual(self.store.query()['total'], 4)

    def test_partial_writes_and_inconsistent_evidence_leave_no_images(self):
        sample = inspection(violations=True)
        with patch.object(self.store, 'atomic_json', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.store_sample(sample)
        with self.assertRaises(ValueError):
            self.store_sample(sample.model_copy(update={'annotations':[]}))
        sample.statistics[0].value += 1
        with self.assertRaises(ValueError):
            self.store_sample(sample)
        self.assertFalse(list(self.store.root.rglob('*.jpg')))
        self.assertEqual(self.store.inspections()['total'], 0)
        self.assertEqual(self.store.query()['total'], 0)
