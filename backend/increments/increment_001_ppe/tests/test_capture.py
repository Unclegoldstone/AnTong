import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from increments.increment_001_ppe.capture import PredictionTrace
from increments.increment_001_ppe.tests.test_snapshot import detector, HELMET, NO_HELMET, NO_VEST, VEST


class SamplingPredictionTests(unittest.TestCase):
    def setUp(self):
        self.model = detector()
        self.frame = np.zeros((400, 400, 3), dtype=np.uint8)
        self.session = self.model.create_session()
        self.session.capture_enabled = True

    def infer(self, now=0, *, roi=None, session=None):
        session = session or self.session
        out = self.model.infer(self.frame, task_id='task', camera_id='cam', frame_id=session.last_frame + 1,
                               timestamp_ms=now, session=session, roi=roi, threshold=.33)
        data = session.capture_prediction
        if data is not None:
            self.assertEqual(data, json.loads(json.dumps(data, allow_nan=False)))
        return out, data

    def test_disabled_by_default_and_reset_between_actual_frames(self):
        other = self.model.create_session()
        self.assertFalse(other.capture_enabled)
        self.assertIsNone(self.infer(session=other)[1])
        self.assertIsNotNone(self.infer()[1])
        self.assertIsNone(self.infer(40)[1])
        self.assertIsNotNone(self.infer(200)[1])
        self.session.capture_enabled = False
        self.assertIsNone(self.infer(400)[1])
        self.assertEqual(len(self.model._person_model.inputs), 4)

    def test_only_actual_samples_including_empty_and_incomplete_rounds(self):
        self.model._person_model.people = []
        for now, slot in ((0, 0), (100, None), (400, 2), (2800, 14), (3000, None),
                          (45000, None), (60000, 0), (63000, None)):
            output, data = self.infer(now)
            self.assertFalse(output.sampled)
            if slot is None:
                self.assertIsNone(data)
            else:
                self.assertEqual(data['width'], 400)
                self.assertEqual(data['height'], 400)
                self.assertEqual(data['roi_px'], [0,0,400,400])
                self.assertEqual(data['people'], [])
                self.assertEqual(data['inspection']['slot'], slot)
                self.assertEqual(data['inspection']['status'], 'incomplete' if slot == 14 else 'collecting')
        self.assertEqual(len(self.model._person_model.inputs),4)
        self.assertFalse(self.model._model.inputs)

    def test_two_stage_coordinates_confidences_and_votes(self):
        self.model._model.ppe_rows = [NO_HELMET, VEST]
        previous = None
        for n in range(15):
            out, data = self.infer(n*200, roi=(.251,.201,.749,.799))
            self.assertEqual(data['roi_px'], [100,80,300,320])
            self.assertEqual(data['model']['ppe_confidence'],.33)
            self.assertEqual(data['model']['person_confidence'],.6)
            self.assertFalse(data['model']['vest_review'])
            row, = data['people']
            self.assertEqual(row['track_id'], 1)
            self.assertEqual(row['confidence'], .95)
            self.assertEqual(row['box_px'], [120,100,200,260])
            self.assertEqual(row['ppe'][0], dict(box_px=[132,104,162,129], class_name='NO-Hardhat',
                                                 confidence=.95, eligible=True, used=True))
            self.assertEqual(row['ppe'][1]['box_px'], [127,144,177,204])
            self.assertIs(row['helmet'], False)
            self.assertIs(row['vest'], True)
            self.assertEqual(row['decision']['helmet_votes'], n+1)
            self.assertEqual(row['decision']['helmet_no'], n+1)
            self.assertEqual(row['decision']['vest_no'], 0)
            self.assertIs(row['decision']['helmet'], False if n>=7 else None)
            if n == 0:
                previous = row
        self.assertEqual(previous['decision']['helmet_votes'], 1)
        self.assertTrue(out.sampled)
        self.assertEqual(data['inspection']['status'], 'completed')
        self.assertIsNone(self.infer(2880)[1])
        self.assertIsNone(self.infer(59999)[1])

    def test_preserves_rejected_and_conflicting_candidates(self):
        self.model._model.ppe_rows = [NO_HELMET, HELMET, ([1,1,5,2],.85,2)]
        _, data = self.infer()
        row, = data['people']
        self.assertEqual([p['eligible'] for p in row['ppe']], [True, True, False])
        self.assertFalse(any(p['used'] for p in row['ppe']))
        self.assertIsNone(row['helmet'])
        self.assertTrue(row['blocked_helmet'])
        self.assertEqual(row['decision']['helmet_votes'],0)

    def test_overlapping_and_small_detections_are_kept(self):
        self.model._person_model.people = [[20,20,100,180], [25,26,95,180], [180,10,220,78]]
        _, data = self.infer()
        self.assertEqual(len(data['people']),3)
        self.assertEqual(data['people'][0]['occluded'],['helmet','vest'])
        self.assertFalse(data['people'][0]['small_or_clipped'])
        self.assertTrue(data['people'][2]['small_or_clipped'])
        self.assertEqual(data['people'][2]['ppe'],[])

    def test_review_records_raw_margin_and_rejected_ppe_box(self):
        self.model._model.ppe_rows = [NO_VEST]
        self.session.source_matches = True
        for n, margin in enumerate((np.float32(.85), np.float32(-.1), np.float32('nan'))):
            self.model._vest = SimpleNamespace(threshold=np.float32(.8), scores=lambda crops: [margin])
            _, data = self.infer(n*200)
            self.assertTrue(data['model']['vest_review'])
            row, = data['people']
            self.assertTrue(row['vest_reviewed'])
            self.assertEqual(row['vest_margin'], None if np.isnan(margin) else float(margin))
            self.assertFalse(row['ppe'][0]['used'])
            self.assertIs(row['vest'], True if not n else None)

    def test_diagnostic_failure_still_publishes_frame_and_preserves_inference(self):
        self.model._model.ppe_rows = [NO_HELMET]
        with patch.object(PredictionTrace, '_people', side_effect=RuntimeError('unexpected')):
            out, data = self.infer()
        self.assertIsNone(data['people'])
        self.assertEqual(data['prediction_error'], self.session.capture_error)
        self.assertEqual(len(self.model._person_model.inputs), 1)
        self.assertEqual(len(self.model._model.inputs), 1)
        self.assertIsNone(self.infer(100)[1])
        self.assertIsNone(self.session.capture_error)
        for n in range(1, 15):
            out, data = self.infer(n*200)
        self.assertEqual(out.annotations[0].attributes['helmet'],False)
        self.assertEqual(data['people'][0]['decision']['helmet_votes'],15)
        self.model.finish_session(self.session, 2800, 'stopped')
        self.assertIsNone(self.session.capture_prediction)

    def test_no_change_in_business_output(self):
        other = self.model.create_session()
        self.model._model.ppe_rows = [NO_HELMET, NO_VEST]
        for t in range(0, 3100, 40):
            off, _ = self.infer(t, session=other)
            on, _ = self.infer(t)
            self.assertEqual(off.model_dump(), on.model_dump())
