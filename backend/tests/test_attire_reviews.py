"""复核按人保存，待审对象不计入合规或确认违规，原始证据可追溯。"""
import json
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import violations
from common.schemas import AlarmRecord, TaskRequest
from runtime.violation_store import ViolationStore
from test_ppe_storage import inspection
from test_violations import SAVED, TIME, ocr, output, task


BASE = '/api/v1/violations'


class AttireReviewTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.store = ViolationStore(root.name, ocr())
        self.frame = np.full((80, 120, 3), 80, np.uint8)

    def save(self, start=0, source='camera_001'):
        source_task = task()
        source_task.id = source + '-task'
        source_task.request.source_code = source
        rid, = self.store.save(source_task, self.frame, [inspection(start, violations=True)], start, SAVED)
        return rid

    def client(self):
        app = FastAPI()
        app.include_router(violations.router)
        manager = patch.object(violations, 'manager', SimpleNamespace(evidence=self.store))
        manager.start()
        self.addCleanup(manager.stop)
        return TestClient(app)

    def test_pending_partial_dual_violation_and_correction_recompute_history(self):
        rid = self.save()
        _, path = self.store.get(rid)
        original = path.read_bytes()

        def check(compliant, improper, helmet, vest, both, pending):
            history = self.store.inspections()
            row, = history['items']
            expected = dict(total_people=4, compliant=compliant, improper_attire=improper,
                            no_helmet=helmet, no_vest=vest, both_missing=both, pending_people=pending)
            self.assertEqual(row['statistics'], expected)
            self.assertEqual(history['totals'], dict(expected, completed=1, incomplete=0,
                violating_inspections=int(improper > 0), pending_records=int(pending > 0)))

        check(2, 0, 0, 0, 0, 2)
        result = self.store.review_person(rid, 1, ['no_helmet', 'no_vest'], 0)
        self.assertIsNone(result['person_reviews'][0])
        self.assertEqual(result['pending_people'], 1)
        check(2, 1, 1, 1, 1, 1)
        self.store.review_person(rid, 0, ['no_vest'], 0)
        check(2, 2, 1, 2, 1, 0)
        self.store.review_person(rid, 1, ['compliant'], 1)
        check(3, 1, 0, 1, 0, 0)
        self.store.review_person(rid, 0, ['compliant'], 1)
        check(4, 0, 0, 0, 0, 0)
        self.assertEqual(self.store.query(pending_only=True)['total'], 0)
        self.assertEqual(self.store.query()['total'], 1)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(self.store.get(rid)[0]['output'], json.loads(original)['output'])

    def test_api_revision_conflict_and_rebuild_preserve_person_decisions(self):
        rid = self.save()
        url = f'{BASE}/{rid}/people/0/review'
        with self.client() as client:
            response = client.put(url, json={'labels': ['no_helmet'], 'revision': 0})
            self.assertEqual(response.status_code, 200, response.text)
            review, second = response.json()['person_reviews']
            self.assertIsNone(second)
            self.assertEqual(review['labels'], ['no_helmet'])
            self.assertEqual(review['revision'], 1)
            self.assertTrue(review['reviewed_at'])
            self.assertEqual(client.put(url, json={'labels': ['compliant'], 'revision': 0}).status_code, 409)
            self.assertEqual(client.get(f'{BASE}/{rid}').json()['person_reviews'], [review, None])
            history = client.get(BASE + '/inspections').json()
            self.assertEqual(history['totals']['no_helmet'], 1)
            self.assertEqual(history['totals']['pending_people'], 1)
        self.store.db.unlink()
        fresh = ViolationStore(self.store.root, ocr())
        self.assertEqual(fresh.inspections(), history)
        self.assertEqual(fresh.query()['items'][0]['person_reviews'], [review, None])
        changed = fresh.review_person(rid, 0, ['compliant'], 1)
        self.assertEqual(changed['person_reviews'][0]['revision'], 2)

    def test_filtered_pending_counts_cover_all_pages_and_use_the_right_dates(self):
        first, second = self.save(), self.save(60000)
        self.save(120000)
        self.save(source='camera_002')
        self.store.review_person(first, 0, ['compliant'], 0)
        self.store.review_person(first, 1, ['no_vest'], 0)
        self.store.review_person(second, 1, ['no_helmet'], 0)
        with self.client() as client:
            filters = dict(source='camera_001', date=TIME[:10], page_size=1, page=2)
            for pending, total in [(False, 3), (True, 2)]:
                page = client.get(BASE, params=dict(filters, pending_only=pending)).json()
                self.assertEqual((page['total'], page['pending_records'], page['pending_people']), (total, 2, 3))
                self.assertEqual(len(page['items']), 1)
                if pending:
                    self.assertNotEqual(page['items'][0]['id'], first)
            filters.update(date=SAVED[:10], task_id='camera_001-task')
            totals = client.get(BASE + '/inspections', params=filters).json()['totals']
            self.assertEqual((totals['pending_records'], totals['pending_people']), (2, 3))
            self.assertEqual((totals['compliant'], totals['improper_attire']), (7, 2))
            self.assertEqual(totals['violating_inspections'], 2)
        self.assertEqual(self.store.query()['pending_people'], 5)

    def test_existing_index_upgrades_without_recreating_evidence_or_losing_legacy_columns(self):
        rid = self.save()
        _, path = self.store.get(rid)
        before = path.read_bytes()
        with self.store.connect() as db:
            db.execute('''CREATE TABLE legacy AS SELECT id,source_code,source_name,date,increment_id,
                          saved_at,categories,metadata_path,'confirmed' AS status FROM records''')
            db.execute('DROP TABLE records')
            db.execute('ALTER TABLE legacy RENAME TO records')
        fresh = ViolationStore(self.store.root, ocr())
        self.assertEqual(fresh.query(pending_only=True)['pending_people'], 2)
        fresh.review_person(rid, 1, ['compliant'], 0)
        with fresh.connect() as db:
            self.assertEqual(db.execute('SELECT status FROM records WHERE id=?', (rid,)).fetchone()[0], 'confirmed')
        self.assertEqual(path.read_bytes(), before)
        restored = ViolationStore(self.store.root, ocr())
        self.assertEqual(restored.query()['pending_people'], 1)
        self.assertEqual(restored.inspections()['totals']['compliant'], 3)

    def test_invalid_submissions_cannot_change_pending_state(self):
        rid = self.save()
        valid = {'labels': ['compliant'], 'revision': 0}
        invalid = [dict(valid, labels=labels) for labels in (
            [], ['no_helmet', 'no_helmet'], ['compliant', 'no_vest'], ['no_helmet', 'compliant'],
            ['unknown'], 'no_vest', [True], None)]
        invalid.extend(dict(valid, revision=rev) for rev in (-1, '0', False, 0.5, None))
        invalid.extend([{'labels': ['compliant']}, {'revision': 0}, dict(valid, extra=True)])
        with self.client() as client:
            for body in invalid:
                with self.subTest(body=body):
                    response = client.put(f'{BASE}/{rid}/people/0/review', json=body)
                    self.assertEqual(response.status_code, 422, response.text)
            for key, index in [(rid, 2), (rid, -1), ('f' * 32, 0)]:
                self.assertEqual(client.put(f'{BASE}/{key}/people/{index}/review', json=valid).status_code, 404)
        self.assertEqual(self.store.query()['pending_people'], 2)

    def test_old_records_match_the_filtered_person_order_without_creating_extra_history(self):
        rid, = self.store.save(task(), self.frame, [output()], 0, SAVED)
        _, path = self.store.get(rid)
        legacy = json.loads(path.read_bytes())
        legacy['review'] = {'status': 'false_positive', 'revision': 3}
        warning = dict(legacy['output']['annotations'][0], class_name='Person')
        legacy['output']['annotations'] = [dict(warning, id='normal', level='normal'),
                                           dict(warning, id='helmet', class_name='Hardhat'), warning]
        self.store.atomic_json(path, legacy)
        original = path.read_bytes()
        self.store.db.unlink()
        fresh = ViolationStore(self.store.root, ocr())
        self.assertEqual(fresh.query()['pending_people'], 1)
        record = fresh.review_person(rid, 0, ['compliant'], 0)
        self.assertEqual([box['id'] for box in record['output']['annotations']], ['a'])
        self.assertEqual(record['person_reviews'][0]['labels'], ['compliant'])
        self.assertEqual(fresh.query()['pending_people'], 0)
        self.assertEqual(fresh.inspections()['total'], 0)
        self.assertEqual(path.read_bytes(), original)

    def test_intrusion_is_excluded_from_attire_review(self):
        key = 'increment_003_danger_area'
        source = task()
        source.request = TaskRequest(source_id='video', source_code='camera_001', record_violations=True,
                                     settings={'incrementId': key})
        sample = output(increment=key)
        sample.annotations[0].class_name = 'intrusion_person'
        sample.alarms = [AlarmRecord(id='a', kind='intrusion', event_id=1, timestamp_ms=0, first_detected_ms=0)]
        rid, = self.store.save(source, self.frame, [sample], 0, SAVED)
        with self.client() as client:
            response = client.put(f'{BASE}/{rid}/people/0/review', json={'labels': ['compliant'], 'revision': 0})
            self.assertIn(response.status_code, (400, 404, 422))
        self.assertEqual(self.store.query()['pending_people'], 0)
        self.assertEqual(self.store.query(pending_only=True)['total'], 0)

    def test_review_navigation_crosses_pages_and_breaks_equal_times_by_id(self):
        # All five records share SAVED. A partial review qualifies in both directions.
        first, done, partial, untouched, last = sorted((self.save(i * 60000) for i in range(5)), reverse=True)
        for index in (0, 1):
            self.store.review_person(done, index, ['compliant'], 0)
        self.store.review_person(partial, 0, ['no_vest'], 0)
        with self.client() as client:
            for anchor, move, expected in [
                (first, 'next_pending', partial), (last, 'previous_reviewed', partial),
                (partial, 'next_pending', untouched), (partial, 'previous_reviewed', done),
                (first, 'previous_reviewed', None), (last, 'next_pending', None),
            ]:
                with self.subTest(anchor=anchor, move=move):
                    result = client.get(BASE, params=dict(anchor_id=anchor, move=move, page_size=1)).json()
                    self.assertEqual((result['total'], result['pending_records'], result['pending_people']), (5, 4, 7))
                    if expected is None:
                        self.assertIsNone(result['selected'])
                    else:
                        self.assertEqual(result['selected']['id'], expected)
                        self.assertEqual(result['items'], [result['selected']])
                        self.assertEqual(result['page'], [first, done, partial, untouched, last].index(expected) + 1)

    def test_pending_navigation_can_revisit_a_hidden_review_and_preserves_filters(self):
        def save_at(seconds, source='camera_001', timestamp=TIME):
            entry = task()
            entry.request.source_code = source
            self.store.ocr = ocr(timestamp)
            rid, = self.store.save(entry, self.frame, [inspection(seconds * 1000, violations=True)],
                                   0, SAVED.replace('09:00:00', f'09:00:{seconds:02d}'))
            return rid

        done = save_at(4)
        for index in (0, 1):
            self.store.review_person(done, index, ['compliant'], 0)
        # Both intervening records would qualify but are outside the active filters.
        for other in (save_at(3, 'camera_002'), save_at(2, timestamp='2026-10-21T08:48:21')):
            self.store.review_person(other, 0, ['no_helmet'], 0)
        pending = save_at(1)
        filters = dict(source='camera_001', date=TIME[:10], category='improper_attire',
                       increment='increment_001_ppe', pending_only=True)
        with self.client() as client:
            for anchor, move, target in [(done, 'next_pending', pending), (pending, 'previous_reviewed', done)]:
                result = client.get(BASE, params=dict(filters, anchor_id=anchor, move=move)).json()
                self.assertEqual(result['selected'], self.store.get(target)[0])
                self.assertEqual([item['id'] for item in result['items']], [pending])
                self.assertEqual((result['total'], result['pending_people']), (1, 2))
            for index in (0, 1):
                self.store.review_person(pending, index, ['no_vest'], 0)
            empty = client.get(BASE, params=dict(filters, anchor_id=pending, move='previous_reviewed')).json()
            self.assertEqual(empty['items'], [])
            self.assertEqual(empty['selected']['id'], done)

    def test_history_navigation_uses_detection_date_task_and_inspection_order(self):
        ids = [self.save(i*60000) for i in range(3)]
        self.save(source='camera_002')
        history = self.store.inspections(source='camera_001')
        first, middle, last = [row['violation_id'] for row in history['items']]
        self.assertCountEqual(ids, [first, middle, last])
        for i in (0, 1):
            self.store.review_person(middle, i, ['compliant'], 0)
        path = BASE + '/inspections/neighbor'
        with self.client() as client:
            q = dict(anchor_id=first, move='next_pending', source='camera_001',
                     date=SAVED[:10], task_id='camera_001-task')
            self.assertEqual(client.get(path, params=q).json()['id'], last)
            self.assertIsNone(client.get(path, params=dict(q, date=TIME[:10])).json())
            self.assertIsNone(client.get(path, params=dict(q, task_id='other')).json())
            q.update(anchor_id=last, move='previous_reviewed')
            self.assertEqual(client.get(path, params=q).json()['id'], middle)
            for invalid in [dict(move='next_pending'), dict(anchor_id=first), dict(q, move='unknown')]:
                self.assertEqual(client.get(BASE, params=invalid).status_code, 422)
