import unittest
from increments.increment_002_fire_smoke.temporal_alarm import AlarmManager

FIRE = ("fire", (100, 100, 160, 160), 0.4)
SMOKE = ("smoke", (90, 70, 180, 170), 0.8)


class AlarmTests(unittest.TestCase):
    def sequence(self, manager, count, detect, start=0):
        messages = []
        for i in range(start, start+count):
            messages.extend(manager.update(i/5, detect(i)))
        return messages

    def test_single_false_detection_dismissed(self):
        m = AlarmManager()
        self.sequence(m, 31, lambda i: [FIRE] if i == 0 else [])
        self.assertEqual(m.total_alarms, 0)
        self.assertEqual(m.events, [])

    def test_full_window_and_one_alarm_despite_short_gap(self):
        m = AlarmManager()
        self.sequence(m, 10, lambda i: [FIRE])
        self.assertEqual(m.total_alarms, 0)
        messages = self.sequence(m, 31, lambda i: [] if 15 <= i <= 18 else [FIRE], 10)
        self.assertEqual(sum(action == "ALARM" for action, _ in messages), 1)
        self.assertEqual(m.total_alarms, 1)
        self.sequence(m, 26, lambda i: [], 41)
        self.assertEqual(m.events, [])
        self.sequence(m, 16, lambda i: [FIRE], 67)
        self.assertEqual(m.total_alarms, 2)

    def test_smoke_alone_and_combined_no_duplicate(self):
        m = AlarmManager()
        self.sequence(m, 15, lambda i: [SMOKE])
        self.assertEqual(m.total_alarms, 0)
        self.sequence(m, 10, lambda i: [SMOKE], 15)
        self.assertEqual(m.total_alarms, 1)
        self.sequence(m, 21, lambda i: [FIRE, SMOKE], 25)
        self.assertEqual(m.total_alarms, 1)
        self.assertEqual(m.events[0].confirmed, {"fire", "smoke"})

    def test_fire_fast_path(self):
        m = AlarmManager()
        m.update(0, [("fire", (100, 100, 160, 160), .50)])
        self.assertEqual(m.total_alarms, 1)
        self.assertEqual(m.events[0].alarm_time, 0)
        m.update(.2, [("fire", (100, 100, 160, 160), .95)])
        self.assertEqual(m.total_alarms, 1)

    def test_smoke_no_fast_path(self):
        m = AlarmManager()
        m.update(0, [("smoke", (100, 100, 160, 160), .99)])
        self.assertEqual(m.total_alarms, 0)

    def test_two_distant_regions(self):
        m = AlarmManager()
        other = ("fire", (800, 800, 860, 860), 0.4)
        self.sequence(m, 21, lambda i: [FIRE, other])
        self.assertEqual(m.total_alarms, 2)

    def test_sparse_hits_do_not_alarm(self):
        m = AlarmManager()
        self.sequence(m, 60, lambda i: [FIRE] if i % 4 == 0 else [])
        self.assertEqual(m.total_alarms, 0)

    def test_expanding_box_keeps_event(self):
        m = AlarmManager()
        self.sequence(m, 21, lambda i: [("smoke", (100-i, 100-i, 160+i, 160+i), .8)])
        self.assertEqual(m.total_alarms, 1)
        self.assertEqual(len(m.events), 1)


if __name__ == "__main__":
    unittest.main()
