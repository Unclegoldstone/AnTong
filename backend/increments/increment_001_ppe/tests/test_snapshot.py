import unittest
from pathlib import Path
from threading import Lock
from types import SimpleNamespace

import numpy as np

from increments.increment_001_ppe.inference import PPEDetector, owner_of


class Values:
    def __init__(self, value): self.value=value
    def cpu(self): return self
    def tolist(self): return self.value


def boxes(coords=(), conf=(), classes=()):
    return SimpleNamespace(xyxy=Values(list(coords)),conf=Values(list(conf)),cls=Values(list(classes)))


class FakeYOLO:
    """Synthetic detections only; no weights, CUDA or real inference."""
    def __init__(self, person=False):
        self.person=person
        self.names={0:'person'} if person else {0:'Hardhat',1:'NO-Hardhat',2:'Safety Vest',3:'NO-Safety Vest'}
        self.inputs=[]
        self.ppe_rows=[]
        self.people=[[20,20,100,180]]
        self.last_kwargs=None

    def predict(self, frames, **kwargs):
        self.last_kwargs=kwargs
        if self.person:
            self.inputs.append(frames.copy())
            return [SimpleNamespace(boxes=boxes(self.people,[.95]*len(self.people)))]
        self.inputs.extend(frame.copy() for frame in frames)
        return [SimpleNamespace(boxes=boxes([r[0] for r in self.ppe_rows],
                    [r[1] for r in self.ppe_rows],[r[2] for r in self.ppe_rows]),names=self.names) for _ in frames]


def detector(loaded=True):
    model=PPEDetector.__new__(PPEDetector)
    model.config={'device':'auto','person_image_size':960,'ppe_image_size':640,
        'person_confidence':.1,'padding':.1,'batch_size':8,'min_person_height':120,'max_part_overlap':.4,'min_votes':8,'vote_ratio':.9,'strong_conflict':.75,'vest_negative_margin':-.18}
    model.person_weights=Path('person.pt'); model.weights=Path('ppe.pt')
    model._lock=Lock(); model.load_count=0; model.device='cpu'
    model._person_model=FakeYOLO(True) if loaded else None
    model._model=FakeYOLO() if loaded else None
    model.person_classes=[0]; model.ppe_classes=[0,1,2,3]
    return model


HELMET=([20,20,50,45],.95,0)
NO_HELMET=([20,20,50,45],.95,1)
VEST=([15,60,65,120],.95,2)
NO_VEST=([15,60,65,120],.95,3)


class SnapshotTests(unittest.TestCase):
    def inspect(self, model, rows, *, frame=None, roi=None, review='base'):
        from common.schemas import Settings
        session = model.create_session(Settings(incrementId='increment_001_ppe', vestReview=review))
        model._model.ppe_rows = rows
        if frame is None:
            frame = np.zeros((240,320,3),np.uint8)
        for i in range(15):
            output = model.infer(frame, task_id='a', camera_id='b', frame_id=i,
                                 timestamp_ms=i*200, threshold=.4, session=session, roi=roi)
            self.assertEqual(output.sampled, i == 14)
            if i != 14:
                self.assertFalse(output.annotations)
        return output, {m.key:m.value for m in output.statistics}

    def test_each_confirmed_missing_item_counts_once(self):
        # Cover all nine combinations of positive, negative and missing evidence.
        cases = [([],None,None), ([NO_HELMET],False,None), ([NO_VEST],None,False),
                 ([NO_HELMET,NO_VEST],False,False), ([HELMET],True,None), ([VEST],None,True),
                 ([HELMET,VEST],True,True), ([HELMET,NO_VEST],True,False), ([NO_HELMET,VEST],False,True)]
        for rows, helmet, vest in cases:
            h, v = int(helmet is False), int(vest is False)
            with self.subTest(rows=rows):
                model = detector()
                out, stats = self.inspect(model, rows)
                self.assertEqual(model._model.last_kwargs['conf'], .4)
                self.assertEqual(stats, dict(total_people=1, compliant=1-max(h,v),
                    improper_attire=max(h,v), no_helmet=h, no_vest=v, both_missing=h*v))
                a, = out.annotations
                self.assertEqual(a.attributes, {'helmet': helmet, 'vest': vest})
                if h or v:
                    self.assertEqual((a.class_name, a.level, a.target_id), ('improper_attire','warning','1'))
                else:
                    self.assertEqual((a.class_name, a.level, a.color), ('compliant_attire','normal','#16a34a'))
                    self.assertEqual((a.label, a.target_id), ('', None))
                    if helmet is None or vest is None:
                        self.assertEqual(a.confidence, 0)

    def test_conflict_and_wrong_owner_are_not_negative_votes(self):
        for rows in ([HELMET,NO_HELMET], [VEST,NO_VEST], [([170,20,200,40],.95,1)]):
            out, stats = self.inspect(detector(),rows)
            self.assertEqual((stats['compliant'], stats['improper_attire']), (1, 0))
            self.assertEqual([a.class_name for a in out.annotations], ['compliant_attire'])
        self.assertIsNone(owner_of([170,20,200,40], [[20,20,100,180]], 'helmet'))

    def test_small_or_clipped_people_still_count_but_cannot_trigger(self):
        for box in ([20,20,60,90],[20,0,100,180],[20,20,100,239],[0,30,90,200]):
            model = detector()
            model._person_model.people = [box]
            out, stats = self.inspect(model,[NO_HELMET,NO_VEST])
            self.assertEqual((stats['compliant'], stats['improper_attire']), (1, 0))
            self.assertEqual([a.class_name for a in out.annotations], ['compliant_attire'])
            self.assertEqual(model._model.inputs, [])

    def test_roi_cropped_for_both_models_and_person_box_mapped_back(self):
        model = detector()
        frame = np.full((400,400,3),255,np.uint8)
        frame[80:320,100:300] = 10
        out, _ = self.inspect(model,[NO_HELMET],frame=frame,roi=(.25,.2,.75,.8))
        self.assertEqual(model._person_model.inputs[0].shape,(240,200,3))
        self.assertTrue(all(np.all(image==10) for image in model._person_model.inputs+model._model.inputs))
        np.testing.assert_allclose(out.annotations[0].coordinates,(.3,.25,.5,.65))

    def test_mixed_attire_maps_every_person_to_full_frame(self):
        from unittest.mock import patch
        from increments.increment_001_ppe.inspection import Observation
        model = detector()
        observations = [
            Observation((20,20,100,180), True, True, .95, .92),
            Observation((112,20,162,180), False, True, .9, .96),
            Observation((170,20,190,180), None, True, 0., .92),
        ]
        with patch.object(model, '_observe', return_value=observations):
            out, stats = self.inspect(model, [], frame=np.zeros((400,400,3),np.uint8), roi=(.25,.2,.75,.8))
        self.assertEqual((stats['total_people'], stats['compliant'], stats['improper_attire']), (3, 2, 1))
        self.assertEqual([a.class_name for a in out.annotations],
                         ['compliant_attire', 'improper_attire', 'compliant_attire'])
        self.assertEqual(out.annotations[2].attributes, {'helmet': None, 'vest': True})
        np.testing.assert_allclose(out.annotations[2].coordinates, (.675,.25,.725,.65))
        np.testing.assert_allclose(out.annotations[0].coordinates, (.3,.25,.5,.65))
        np.testing.assert_allclose(out.annotations[1].coordinates, (.53,.25,.655,.65))

    def test_vest_review_can_veto_but_never_create_violation(self):
        for margin, rows, count in ((-.1,[NO_VEST],0),(-1,[],0),(.9,[NO_VEST],0),(-1,[NO_VEST],1)):
            model = detector()
            model._vest = SimpleNamespace(threshold=.8, scores=lambda crops:[margin]*len(crops))
            out, stats = self.inspect(model, rows, review='review')
            self.assertEqual(stats['improper_attire'], count)
            self.assertEqual([a.class_name for a in out.annotations],
                             ['improper_attire' if count else 'compliant_attire'])

    def test_vest_ownership_uses_torso_instead_of_head(self):
        people = [[20,20,100,180],[80,20,160,180]]
        self.assertEqual(owner_of([35,70,65,120],people,'vest'),0)
        self.assertIsNone(owner_of([35,70,65,120],people,'helmet'))
        self.assertIsNone(owner_of([35,20,65,35],people,'vest'))

    def test_empty_frame_emits_zero_and_no_boxes(self):
        model = detector()
        model._person_model.people = []
        out, stats = self.inspect(model, [])
        self.assertFalse(any(stats.values()) or out.annotations or model._model.inputs)


if __name__ == '__main__': unittest.main()
