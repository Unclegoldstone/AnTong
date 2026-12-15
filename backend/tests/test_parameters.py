import hashlib
import json
import unittest
from unittest.mock import patch
import numpy as np
from common.schemas import Settings
from runtime.services import default_registry


class ParameterTests(unittest.TestCase):
    def test_inspection_defaults_validation_and_legacy_payload(self):
        defaults=Settings(incrementId='increment_001_ppe')
        self.assertEqual((defaults.inspectionInterval, defaults.inspectionWindow,
                          defaults.inspectionSamples, defaults.vestReview), (60, 3, 15, 'auto'))
        for value in [-1,3601,float('nan')]:
            with self.assertRaises(ValueError): Settings(incrementId='increment_001_ppe',snapshotInterval=value)
        for value in [float('nan'),1.1]:
            with self.assertRaises(ValueError): Settings(incrementId='increment_001_ppe',personConfidence=value)
        legacy=Settings(incrementId='increment_001_ppe',snapshotInterval=0,
                        tracker={'track_buffer':17},confirmation={'window':2})
        self.assertEqual((legacy.inspectionInterval, legacy.inspectionWindow, legacy.inspectionSamples), (60,3,15))

    def test_inspection_bounds_and_related_fields(self):
        for values in (
            {'inspectionInterval':3, 'inspectionWindow':3, 'inspectionSamples':45, 'vestReview':'base'},
            {'inspectionInterval':3600, 'inspectionWindow':15, 'inspectionSamples':60, 'vestReview':'review'},
            {'inspectionInterval':3, 'inspectionWindow':1, 'inspectionSamples':8, 'vestReview':'auto'},
        ):
            with self.subTest(valid=values):
                actual=Settings(incrementId='increment_001_ppe', **values)
                self.assertEqual({k:getattr(actual, k) for k in values}, values)
        for values in (
            {'inspectionInterval':2}, {'inspectionInterval':3601}, {'inspectionInterval':float('nan')},
            {'inspectionWindow':0}, {'inspectionWindow':16}, {'inspectionInterval':3, 'inspectionWindow':4},
            {'inspectionSamples':7}, {'inspectionSamples':61, 'inspectionWindow':15},
            {'inspectionWindow':1, 'inspectionSamples':16}, {'inspectionSamples':10.5},
            {'vestReview':'invalid'},
        ):
            with self.subTest(invalid=values), self.assertRaises(ValueError):
                Settings(incrementId='increment_001_ppe', **values)

    def test_availability_checks_the_active_weights_not_the_backup(self):
        service = default_registry().get('increment_001_ppe')
        model = service.model()
        for missing, expected in ((model.person_weights, False), (model.weights, False),
                                  (model.root/'weights/yolo11s.pt', True)):
            with self.subTest(missing=missing.name), patch('pathlib.Path.is_file', lambda path: path != missing):
                self.assertEqual(service.available(), expected)

    def test_parameters_are_isolated_and_drive_real_person_model(self):
        service = default_registry().get('increment_001_ppe')
        model = service.model()
        manifest = json.loads((model.root/'weights/manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(service.descriptor['version'], manifest['integration_version'])
        person = next(w for w in manifest['weights'] if w.get('role') == 'person')
        self.assertEqual(model.person_weights.name, 'antong_person_1215.pt')
        self.assertEqual(model.person_weights.name, person['file'])
        self.assertEqual(hashlib.sha256(model.person_weights.read_bytes()).hexdigest(), person['sha256'])
        self.assertEqual(model.weights.name, 'best.pt')
        self.assertEqual(model.config['person_confidence'], .6)
        self.assertEqual(model.create_session().config['person_confidence'], .6)
        a=model.create_session(Settings(incrementId='increment_001_ppe',personConfidence=.07))
        b=model.create_session(Settings(incrementId='increment_001_ppe'))
        self.assertEqual(a.config['person_confidence'],.07)
        self.assertEqual(b.config['person_confidence'],.6)
        model._load()
        self.assertEqual(model._person_model.names, {0: 'person'})
        with patch.object(model._person_model,'predict',wraps=model._person_model.predict) as predict:
            for session,threshold in [(a,.07),(b,.6)]:
                model.infer(np.zeros((240,320,3),np.uint8),task_id='a',camera_id='b',frame_id=0,timestamp_ms=0,session=session)
                self.assertEqual(predict.call_args.kwargs['conf'],threshold)
        self.assertEqual(model.load_count,1)
