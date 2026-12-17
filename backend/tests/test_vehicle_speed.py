"""增量4：模拟真实检测框轨迹，验证标定、判定和落盘证据。"""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np

from common.schemas import Settings, TaskRequest
from increments.increment_004_vehicle_speed.inference import GREEN, RED, INCREMENT_ID, VehicleSpeedDetector
from runtime.violation_store import ViolationStore


class VehicleSpeedTests(unittest.TestCase):
    def setUp(self):
        self.config = Settings(incrementId=INCREMENT_ID, threshold=.1, vehicleSpeed=dict(
            points=[(.1,.9),(.9,.9),(.9,.1),(.1,.1)], length=40, width=10, maxSpeed=30))
        self.detector = VehicleSpeedDetector()
        self.s = self.detector.create_session(self.config)
        self.frame = np.zeros((400, 800, 3), np.uint8)

    def observe(self, index, ms, *positions):
        # y=2、30 米对应两条计时线。每个位置指定一辆车的真实接地点。
        rows = [(160+300*i, 320-8*y, 240+300*i, 360-8*y, i+1, .88)
                for i,y in enumerate(positions)]
        self.detector.predict = lambda *args: rows
        self.frame.fill(index % 200)
        return self.detector.infer(self.frame, task_id='test', camera_id='test',
            session=self.s, frame_id=index, timestamp_ms=ms)

    def test_equal_limit_and_reverse_direction(self):
        for i in range(76):
            out = self.observe(i, i*60, 32-i*.5)
            self.assertFalse(out.alarms)
            if i == 63:
                self.assertEqual(out.annotations[-1].color, GREEN)
                self.assertIn('区间 30.00', out.annotations[-1].label)
        self.assertEqual((self.s.count, self.s.total), (1, 0))

    def test_spike_only(self):
        peak = 0
        for i in range(101):
            y = i*.6 if i < 30 else 18 + (i-30)*.20
            out = self.observe(i, i*50, y)
            self.assertFalse(out.alarms)
            self.assertEqual(out.annotations[-1].color, GREEN)
            if out.annotations[-1].label.startswith('估速'):
                peak = max(peak, float(out.annotations[-1].label.split()[1]))
        self.assertGreater(peak, 30)
        self.assertEqual(self.s.count, 1)
        self.assertFalse(self.s.captures)

    def test_simultaneous_cars_two_gate_photos_each(self):
        events = []
        for i in range(66):
            out = self.observe(i, i*50, i*.5, i*.5)
            if out.alarms:
                events.append(out)
        self.assertEqual(len(events), 1)
        out, = events
        self.assertEqual(len(out.alarms), 2)
        self.assertNotIn('_captures', out.model_dump(mode='json'))
        for alarm in out.alarms:
            self.assertEqual((alarm.section_speed_kmh, alarm.excess_kmh), (36., 6.))
            pair = out._captures[alarm.target_id]
            self.assertEqual(set(pair), {'entry','exit'})
            self.assertAlmostEqual(pair['entry'].timestamp_ms, alarm.first_detected_ms, delta=.01)
            self.assertAlmostEqual(pair['exit'].timestamp_ms, alarm.first_detected_ms + 1000*alarm.section_time_s, delta=.01)
            self.assertEqual((pair['entry'].frame_id,pair['exit'].frame_id), (4,60))
        task = SimpleNamespace(request=TaskRequest(source_id='road', settings=self.config,
            record_violations=True), metadata={}, id='test', cycle_index=1, segment_index=1,
            model_versions={INCREMENT_ID:'1.0.0'})
        with tempfile.TemporaryDirectory() as root:
            store = ViolationStore(Path(root), ocr=Mock(read=Mock(return_value={})))
            store.save(task, self.frame, [out], out.timestamp_ms, '2026-12-16T12:00:00+08:00')
            records = store.query(increment=INCREMENT_ID, category='overspeed')['items']
            self.assertEqual(len(records), 2)
            self.assertEqual({r['output']['annotations'][0]['target_id'] for r in records}, {'1','2'})
            for record in records:
                mark, = record['output']['annotations']
                self.assertEqual(mark['color'], RED)
                self.assertIn('超 6.00', mark['label'])
                self.assertLess(record['frame_id'], out.frame_id)
                self.assertAlmostEqual(record['video_seconds'], record['frame_id']*.05)
                image = cv2.imdecode(np.fromfile(store.root / record['image_path'], np.uint8), 1)
                self.assertAlmostEqual(int(image[0,0,0]), record['frame_id'], delta=2)
                self.assertGreater(image[:,:,2].max(), 200)
                for gate,expected_frame in [('entry',4),('exit',60)]:
                    info = record['photos'][gate]
                    self.assertEqual(info['status'],'saved')
                    self.assertEqual(info['frame_id'], expected_frame)
                    self.assertEqual(info['annotation']['target_id'],mark['target_id'])
                    self.assertEqual(info['annotation']['color'],RED)
                    self.assertIn('36.00 km/h',info['annotation']['label'])
                    img = cv2.imdecode(np.fromfile(store.root/info['image_path'], np.uint8),1)
                    self.assertAlmostEqual(int(img[0,0,0]),expected_frame,delta=2)

    def test_short_gap_uses_real_frames_on_inside_of_both_gates(self):
        for i in range(65):
            out = self.observe(i,i*50,*(() if i in (4,60) else (i*.5,)))
            if out._passages:
                pair = out._captures['1']
                self.assertEqual((pair['entry'].frame_id, pair['exit'].frame_id),(5,59))
                break
        else:
            self.fail('未完成区间测速')

    def test_no_vehicle_frame_near_entry_keeps_only_exit(self):
        for i,y in enumerate([0,1,12,20,27,31,33]):
            out = self.observe(i,i*100,y)
            if out._passages:
                pair = out._captures['1']
                self.assertEqual(set(pair), {'exit'})
                self.assertEqual(pair['exit'].frame_id, 4)
                return
        self.fail('未完成区间测速')

    def test_reentry_discards_earlier_entry(self):
        positions = [0,1,2.5,3,2.5,1,0,1,2,3] + list(range(4,33))
        for i,y in enumerate(positions):
            out = self.observe(i,i*100,y)
            if out._passages:
                self.assertEqual(out._captures['1']['entry'].frame_id, 8)
                return
        self.fail('重新进入时未取得过线照片')

    def test_partial_pass_and_gap_fill(self):
        first = self.observe(0, 0, 12)
        gap = self.observe(1, 50)
        self.assertEqual(gap.annotations[-1].color, first.annotations[-1].color)
        self.assertEqual(len(self.s.tracks[1].history), 1)
        for i in range(2,45):
            self.assertFalse(self.observe(i, i*50, 12+i*.5).alarms)
        self.assertEqual(self.s.count, 0)
        self.detector.finish_session(self.s, 2400, 'seek')
        self.assertFalse(self.s.captures)

    def test_recording_disabled(self):
        self.s.record = False
        for i in range(66):
            out = self.observe(i, i*50, i*.5)
            self.assertFalse(out._captures or self.s.captures)
        self.assertEqual(self.s.total, 1)

    def test_api_defaults(self):
        self.assertEqual(Settings(incrementId=INCREMENT_ID).threshold, .1)
        self.assertEqual(Settings(incrementId=INCREMENT_ID, threshold=.35).threshold, .35)
        self.assertEqual(Settings(incrementId='increment_001_ppe').threshold, .25)

    def test_invalid_calibration(self):
        for points in [[(0,0)]*4, [(0,1),(1,0),(1,1),(0,0)], [(0,1),(1,1),(1,0)]]:
            with self.assertRaises(ValueError):
                Settings(incrementId=INCREMENT_ID, vehicleSpeed={'points':points})

