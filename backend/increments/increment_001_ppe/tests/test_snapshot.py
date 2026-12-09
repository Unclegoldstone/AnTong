import unittest
from pathlib import Path
from threading import Lock
from types import SimpleNamespace

import numpy as np

from increments.increment_001_ppe.inference import PPEDetector, build_output, owner_of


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
        'person_confidence':.1,'padding':.1,'batch_size':8,'min_person_height':64,'conflict_margin':.1}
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
    def infer(self, model, session=None, i=0, roi=None, frame=None, threshold=.25):
        return model.infer(np.zeros((240,320,3),np.uint8) if frame is None else frame,
            task_id='a',camera_id='camera-a',frame_id=i,timestamp_ms=i*5000,
            session=session or model.create_session(),roi=roi,threshold=threshold)

    def assert_improper(self, output, count):
        self.assertEqual([(m.key,m.name,m.value,m.unit,m.display) for m in output.statistics],
                         [('improper_attire','不规范着装人数',count,'人',True)])
        self.assertEqual(len(output.annotations),count)
        for annotation in output.annotations:
            self.assertEqual(annotation.class_name,'improper_attire')
            self.assertEqual(annotation.label,'不规范着装')
            self.assertEqual(annotation.level,'warning')
            self.assertEqual(annotation.type,'bbox')
            self.assertIsNone(annotation.target_id)

    def test_only_both_positive_classes_missing_is_improper(self):
        cases=[([],1),([NO_HELMET],1),([NO_VEST],1),([NO_HELMET,NO_VEST],1),
               ([HELMET],0),([VEST],0),([HELMET,VEST],0),
               ([HELMET,NO_VEST],0),([NO_HELMET,VEST],0)]
        for rows,expected in cases:
            with self.subTest(classes=[row[2] for row in rows]):
                model=detector(); model._model.ppe_rows=rows
                self.assert_improper(self.infer(model),expected)

    def test_positive_evidence_wins_even_when_negative_is_stronger_or_conflicting(self):
        cases=[([([20,20,50,45],.6,0),NO_HELMET],0),
               ([([20,20,50,45],.85,0),([20,20,50,45],.82,1)],0),
               ([([15,60,65,120],.6,2),NO_VEST],0)]
        for rows,expected in cases:
            model=detector(); model._model.ppe_rows=rows
            self.assert_improper(self.infer(model),expected)

    def test_unknown_small_and_edge_people_follow_missing_positive_rule(self):
        for person in ([20,20,100,180],[20,20,60,60],[20,0,100,180],[20,20,100,239]):
            with self.subTest(person=person):
                model=detector(); model._person_model.people=[person]
                output=self.infer(model)
                self.assert_improper(output,1)
                np.testing.assert_allclose(output.annotations[0].coordinates,
                    np.array(person)/np.array([320,240,320,240]))
                if person[3]-person[1]<64:
                    self.assertEqual(model._model.inputs,[])

    def test_positive_detection_at_clipped_edge_still_excludes_person(self):
        model=detector(); model._person_model.people=[[20,0,100,180]]
        model._model.ppe_rows=[([20,0,50,30],.95,0)]
        self.assert_improper(self.infer(model),0)

    def test_only_improper_people_get_full_person_boxes(self):
        people=[[20,20,100,180],[180,20,260,180]]
        evidence=[{'helmet':{True:(.9,[30,25,50,45],'Hardhat')},'vest':{}},
                  {'helmet':{},'vest':{False:(.9,[190,70,240,120],'NO-Safety Vest')}}]
        output=build_output(people=people,scores=[.95,.85],evidence=evidence,width=320,height=240,
            task_id='a',camera_id='camera-a',frame_id=4,timestamp_ms=20000,min_height=64,margin=.1)
        self.assert_improper(output,1)
        np.testing.assert_allclose(output.annotations[0].coordinates,(180/320,20/240,260/320,180/240))
        self.assertEqual(output.annotations[0].confidence,.85)
        self.assertEqual(output.annotations[0].attributes,{'helmet':False,'vest':False})

    def test_roi_is_cropped_before_both_models_and_person_box_mapped_back(self):
        model=detector(); model._person_model.people=[[10,10,70,110]]
        model._model.ppe_rows=[([15,15,35,30],.9,1)]
        frame=np.full((200,400,3),255,np.uint8); frame[40:160,100:300]=10
        output=self.infer(model,roi=(.25,.2,.75,.8),frame=frame)
        self.assertEqual(model._person_model.inputs[0].shape,(120,200,3))
        self.assertTrue(all(np.all(image==10) for image in model._person_model.inputs+model._model.inputs))
        self.assert_improper(output,1)
        np.testing.assert_allclose(output.annotations[0].coordinates,(.275,.25,.425,.75))

    def test_positive_detection_must_belong_to_person(self):
        model=detector(); model._model.ppe_rows=[([170,20,200,40],.95,0)]
        self.assert_improper(self.infer(model),1)
        self.assertIsNone(owner_of([170,20,200,40],model._person_model.people,'helmet'))

    def test_threshold_is_forwarded_and_each_snapshot_is_independent(self):
        model=detector(); session=model.create_session()
        self.assert_improper(self.infer(model,session,threshold=.4),1)
        self.assertEqual(model._model.last_kwargs['conf'],.4)
        model._model.ppe_rows=[HELMET]
        self.assert_improper(self.infer(model,session,i=1),0)
        model._model.ppe_rows=[]
        self.assert_improper(self.infer(model,session,i=2),1)
        self.assertFalse(hasattr(session,'tracker'))
        self.assertFalse(hasattr(session,'state'))

    def test_vest_ownership_uses_torso_instead_of_head(self):
        people=[[20,20,100,180],[80,20,160,180]]
        self.assertEqual(owner_of([35,70,65,120],people,'vest'),0)
        self.assertIsNone(owner_of([35,70,65,120],people,'helmet'))
        self.assertIsNone(owner_of([35,20,65,35],people,'vest'))

    def test_empty_frame_emits_zero_and_no_boxes(self):
        model=detector(); model._person_model.people=[]
        self.assert_improper(self.infer(model),0)
        self.assertEqual(model._model.inputs,[])


if __name__=='__main__': unittest.main()
