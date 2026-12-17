"""单轮着装检测中的投票、人员关联与失配回归，无需模型、GPU 或录像。"""
import unittest

from increments.increment_001_ppe.inspection import Inspection, Observation


def person(x=10, helmet=False, vest=True, **kwargs):
    return Observation((x, 20, x+70, 190), helmet, vest, **kwargs)


class VoteTests(unittest.TestCase):
    def sample(self, rows, **kwargs):
        engine = Inspection(**kwargs)
        return [engine.update(i * 200, [p])[0] for i, p in enumerate(rows)]

    def test_eight_votes_per_slot_and_unknowns_not_negative(self):
        rows = [person(vest=None)] * 8 + [person(helmet=None, vest=None)] * 7
        result = self.sample(rows)
        self.assertIsNone(result[6].helmet)
        for r in result[7:]:
            self.assertIs(r.helmet, False)
            self.assertEqual((r.helmet_votes, r.helmet_no), (8, 8))
            self.assertIsNone(r.vest)
            self.assertEqual((r.vest_votes, r.vest_no), (0, 0))

    def test_conflicting_weak_and_strong_positive(self):
        negative = person(helmet_conf=.6, vest_conf=.92)
        mild = person(helmet=True, helmet_conf=.55, vest_conf=.92)
        strong = person(helmet=True, helmet_conf=.75)
        # 9/10 正好 90%，少一张不达标。强正类证据或末次相反票均拦截违规。
        r = self.sample([mild] + [negative] * 9)
        self.assertIsNone(r[8].helmet)
        self.assertIs(r[9].helmet, False)
        self.assertAlmostEqual(r[9].helmet_conf, .6)
        self.assertAlmostEqual(r[9].vest_conf, .92)
        self.assertIsNone(self.sample([strong] + [negative]*14)[-1].helmet)
        self.assertIsNone(self.sample([negative] * 14 + [mild])[-1].helmet)
        self.assertIsNone(self.sample([negative]*13 + [mild, person(helmet=None)])[-1].helmet)

    def test_blocked_slot_is_independent_and_cannot_create_votes(self):
        blocked = person(vest=False, blocked_helmet=True)
        clear = person(vest=False)
        result = self.sample([blocked]*7 + [clear]*8 + [blocked])
        self.assertEqual((result[7].helmet_votes, result[7].vest_votes), (1, 8))
        self.assertIsNone(result[13].helmet)
        self.assertIs(result[14].helmet, False)
        self.assertIsNone(result[15].helmet)
        self.assertEqual(result[15].helmet_votes, 8)
        self.assertIs(result[15].vest, False)

    def test_conflict_in_one_slot_does_not_relabel_the_other(self):
        rows = [person(helmet=True, vest=False, vest_conf=.96)] + [person(helmet=True)] * 14
        r = self.sample(rows)[-1]
        self.assertIs(r.helmet, True)
        self.assertIsNone(r.vest)

    def test_all_invisible_and_tiny_remain_unconfirmed(self):
        last = self.sample([person(blocked_helmet=True, blocked_vest=True)] * 15)[-1]
        self.assertEqual((last.helmet, last.vest, last.helmet_votes, last.vest_votes), (None,None,0,0))


class AssociationTests(unittest.TestCase):
    def test_last_frame_order_and_only_people_present(self):
        engine = Inspection()
        for i in range(14):
            left, right = person(x=100+i, vest=False), person(x=330-i, helmet=True)
            engine.update(i*200, [left, right] if i % 2 == 0 else [right, left])
        got = engine.update(2800, [right, left, person(x=500)])
        self.assertEqual([(r.track_id, r.helmet, r.vest) for r in got],
                         [(2, True, True), (1, False, False), (3, None, None)])
        self.assertEqual(len(engine.update(3000, [right])), 1)
        self.assertEqual(engine.update(3200, []), [])

    def test_intersection_starts_clean_tracks_when_ambiguous(self):
        for final in ([person(50)], [person(50), person(50)]):
            with self.subTest(final=len(final)):
                engine = Inspection()
                for i in range(8):
                    engine.update(i*200, [person(20), person(80, True)])
                got = engine.update(1600, final)
                self.assertEqual(len(set(r.track_id for r in got)), len(final))
                for r in got:
                    self.assertNotIn(r.track_id, (1,2))
                    self.assertEqual(r.helmet_votes, 1)
                    self.assertIsNone(r.helmet)

    def test_split_detection_does_not_copy_votes_to_two_people(self):
        engine = Inspection()
        for i in range(8):
            engine.update(i*200, [person(50)])
        got = engine.update(1600, [person(45), person(55)])
        self.assertEqual([r.helmet_votes for r in got], [1,1])

    def test_fast_motion_and_variable_sample_spacing(self):
        engine = Inspection()
        for ms in (0, 200, 400, 640, 800, 1020, 1200, 1400):
            got = engine.update(ms, [person(x=.15 * ms)])
        self.assertIs(got[0].helmet, False)
        self.assertEqual(got[0].track_id, 1)
        jumped = engine.update(1600, [person(x=500)])
        self.assertEqual(jumped[0].helmet_votes, 1)
        self.assertIsNone(jumped[0].helmet)

    def test_empty_frame_and_long_gap_break_inheritance(self):
        engine = Inspection(interval_ms=1875.)
        for i in range(8):
            r = engine.update(i*1875, [person()])[0]
        self.assertIs(r.helmet, False)
        self.assertEqual(engine.update(8*1875, []), [])
        self.assertEqual(engine.update(9*1875, [person()])[0].track_id, 2)
        self.assertEqual(engine.update(12*1875, [person()])[0].track_id, 3)

    def test_new_window_and_concurrent_window_are_independent(self):
        engine, other = Inspection(), Inspection()
        for i in range(8):
            x = engine.update(i*200, [person()])[0]
            y = other.update(i*200, [person(helmet=True)])[0]
        self.assertEqual((x.track_id, y.track_id), (1,1))
        self.assertIs(x.helmet, False)
        self.assertIs(y.helmet, True)
        self.assertIsNone(Inspection().update(2000, [person()])[0].helmet)

    def test_invalid_sampling_does_not_mutate_votes(self):
        engine = Inspection()
        engine.update(0, [person()])
        for t, obs in ((0, person()), (-1, person()), (float("nan"), person()),
                       (200, person(helmet_conf=float("nan"))), (200, Observation((0,0,0,40)))):
            with self.assertRaises(ValueError):
                engine.update(t, [obs])
        self.assertEqual(engine.update(200, [person()])[0].helmet_votes, 2)
        for config in ({"interval_ms": 0}, {"min_votes": 0}, {"ratio": .5}, {"strong_conflict": 2}):
            with self.assertRaises(ValueError):
                Inspection(**config)


if __name__ == "__main__":
    unittest.main()
