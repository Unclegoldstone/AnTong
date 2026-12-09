import unittest
from types import SimpleNamespace
import numpy as np
from increments.increment_001_ppe.inference import PPEDetector, decide, owner_of


class Values:
    def __init__(self,value): self.value=value
    def cpu(self): return self
    def tolist(self): return self.value


def boxes(coords=(),conf=(),classes=()):
    return SimpleNamespace(xyxy=Values(list(coords)),conf=Values(list(conf)),cls=Values(list(classes)))


class FakeYOLO:
    def __init__(self,person=False):
        self.person=person; self.inputs=[]; self.helmet_rows=[([20,20,50,45],.9,1)]
        self.people=[[20,20,100,180]]; self.last_kwargs=None
    def predict(self,frames,**kwargs):
        self.last_kwargs=kwargs
        if self.person:
            self.inputs.append(frames.copy())
            return [SimpleNamespace(boxes=boxes(self.people,[.95]*len(self.people)))]
        self.inputs.extend(frame.copy() for frame in frames)
        return [SimpleNamespace(boxes=boxes([r[0] for r in self.helmet_rows],[r[1] for r in self.helmet_rows],[r[2] for r in self.helmet_rows]),names={0:'Hardhat',1:'NO-Hardhat',2:'Safety Vest',3:'NO-Safety Vest'}) for _ in frames]


def detector():
    model=PPEDetector()
    model._person_model=FakeYOLO(True); model._model=FakeYOLO()
    model.device='cpu'; model.person_classes=[0]; model.ppe_classes=[0,1,2,3]
    return model


class SnapshotTests(unittest.TestCase):
    def infer(self,model,session,i=0,roi=None,frame=None):
        return model.infer(np.zeros((240,320,3),np.uint8) if frame is None else frame,
            task_id='a',camera_id='camera-a',frame_id=i,timestamp_ms=i*5000,session=session,roi=roi)

    def test_single_frame_counts_no_tracking(self):
        model=detector(); session=model.create_session(); output=self.infer(model,session)
        self.assertFalse(hasattr(session,'tracker')); self.assertFalse(hasattr(session,'state'))
        self.assertEqual({m.key:m.value for m in output.statistics if m.display},{'person':1,'no_hardhat':1,'no_safety_vest':0})
        self.assertTrue(all(a.target_id is None for a in output.annotations))
        self.assertEqual(model._model.last_kwargs['classes'],[0,1,2,3])
        model._model.helmet_rows=[([20,20,50,45],.95,0)]
        output=self.infer(model,session,1)
        self.assertEqual(next(m.value for m in output.statistics if m.key=='no_hardhat'),0)
        self.assertIs(next(a for a in output.annotations if a.class_name=='Person').attributes['helmet'],True)

    def test_missing_conflicting_small_and_clipped_heads_are_unknown(self):
        for rows,person in [([], [20,20,100,180]),
                            ([([20,20,50,45],.85,0),([20,20,50,45],.82,1)],[20,20,100,180]),
                            ([([20,20,50,45],.9,1)],[20,20,60,60]),
                            ([([20,20,50,45],.9,1)],[20,0,100,180])]:
            model=detector(); model._model.helmet_rows=rows; model._person_model.people=[person]
            output=self.infer(model,model.create_session())
            counts={m.key:m.value for m in output.statistics}
            self.assertEqual(counts['person'],1); self.assertEqual(counts['no_hardhat'],0)
            self.assertEqual(counts['helmet_unknown'],1)

    def test_roi_is_cropped_before_both_models_and_boxes_mapped_back(self):
        model=detector(); model._person_model.people=[[10,10,70,110]]
        model._model.helmet_rows=[([15,15,35,30],.9,1)]
        frame=np.full((200,400,3),255,np.uint8); frame[40:160,100:300]=10
        output=self.infer(model,model.create_session(),roi=(.25,.2,.75,.8),frame=frame)
        self.assertEqual(model._person_model.inputs[0].shape,(120,200,3))
        self.assertTrue(all(np.all(image==10) for image in model._person_model.inputs+model._model.inputs))
        annotation=next(a for a in output.annotations if a.class_name=='Person')
        np.testing.assert_allclose(annotation.coordinates,(.275,.25,.425,.75))
        self.assertEqual(next(m.value for m in output.statistics if m.key=='no_hardhat'),1)

    def test_helmet_and_vest_states_are_independent_in_each_snapshot(self):
        model=detector(); session=model.create_session()
        for i,(helmet_class,vest_class) in enumerate([(0,2),(0,3),(1,2),(1,3)]):
            model._model.helmet_rows=[([20,20,50,45],.95,helmet_class),([15,60,65,120],.95,vest_class)]
            output=self.infer(model,session,i)
            counts={m.key:m.value for m in output.statistics}
            self.assertEqual(counts['no_hardhat'],int(helmet_class==1))
            self.assertEqual(counts['no_safety_vest'],int(vest_class==3))
            self.assertEqual(counts['hardhat']+counts['no_hardhat']+counts['helmet_unknown'],1)
            self.assertEqual(counts['safety_vest']+counts['no_safety_vest']+counts['vest_unknown'],1)
            person=next(a for a in output.annotations if a.class_name=='Person')
            self.assertEqual(person.attributes,{'helmet':helmet_class==0,'vest':vest_class==2})
            self.assertEqual(len(output.annotations),3)
            self.assertEqual(len({a.id for a in output.annotations}),3)

    def test_vest_unknown_conflict_and_clipping_do_not_mark_as_missing(self):
        cases=[([], [20,20,100,180]),
            ([([15,60,65,120],.90,2),([15,60,65,120],.87,3)],[20,20,100,180]),
            ([([15,60,65,120],.95,3)],[20,20,100,239])]
        for rows,person in cases:
            model=detector();model._person_model.people=[person];model._model.helmet_rows=rows
            output=self.infer(model,model.create_session())
            counts={m.key:m.value for m in output.statistics}
            self.assertEqual(counts['no_safety_vest'],0);self.assertEqual(counts['vest_unknown'],1)
        model=detector();model._person_model.people=[[20,0,100,180]]
        model._model.helmet_rows=[([15,60,65,120],.95,3)]
        output=self.infer(model,model.create_session())
        person=next(a for a in output.annotations if a.class_name=='Person')
        self.assertIsNone(person.attributes['helmet']);self.assertIs(person.attributes['vest'],False)

    def test_vest_ownership_uses_torso_instead_of_head(self):
        people=[[20,20,100,180],[80,20,160,180]]
        self.assertEqual(owner_of([35,70,65,120],people,'vest'),0)
        self.assertIsNone(owner_of([35,70,65,120],people,'helmet'))
        self.assertIsNone(owner_of([35,20,65,35],people,'vest'))

    def test_unique_head_owner_and_empty_frame(self):
        people=[[20,20,100,180],[40,20,120,180]]
        self.assertIn(owner_of([50,25,70,45],people),(0,1))
        model=detector(); model._person_model.people=[]
        output=self.infer(model,model.create_session())
        self.assertTrue(all(m.value==0 for m in output.statistics)); self.assertEqual(output.annotations,[])
        self.assertEqual(model._model.inputs,[])


if __name__=='__main__': unittest.main()
