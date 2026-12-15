"""采集队列、成对落盘、故障隔离和磁盘预留。"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from runtime.training_capture import TrainingCapture


def info(frame_id=12, day='2026-12-15'):
    return dict(captured_at=f'{day}T08:30:00.200+08:00', frame_id=frame_id, cycle_index=1,
                segment_index=2, people=[dict(confidence=.7)], roi=[.25,.25,.75,.75])


class TrainingCaptureTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / '训练数据'
        self.frame = np.full((96,160,3), 80, np.uint8)
        self.frame[:, :24] = 200

    def capture(self, source='cam_03', task='task-a', **opts):
        opts.setdefault('reserve_bytes', 0)  # 普通测试不依赖工作盘是否拥有 5 GiB 空闲空间。
        writer = TrainingCapture(self.root, source, task, **opts)
        self.addCleanup(writer.close)
        return writer

    def test_open_and_close_without_samples_does_no_io(self):
        writer = self.capture()
        writer.close()
        writer.close()
        self.assertFalse(writer.submit(self.frame, info()))
        self.assertFalse(self.root.exists())
        self.assertEqual(writer.snapshot(), dict(enabled=True, stopped=False, saved=0,
            pending=0, dropped=0, bytes=0, error=None))

    def test_full_image_and_sidecar_are_cloned_before_return_and_counted_after_flush(self):
        writer = self.capture()
        meta = info()
        entered, release = Event(), Event()
        original = writer._save

        def slow_write(frame, metadata):
            entered.set()
            release.wait(5)
            return original(frame, metadata)

        with patch.object(writer, '_save', side_effect=slow_write):
            try:
                self.assertTrue(writer.submit(self.frame, meta))
                self.assertTrue(entered.wait(3))
                self.assertEqual(writer.snapshot()['pending'], 1)
                self.frame.fill(0)
                meta['people'].clear()
            finally:
                release.set()
            writer.close()
        folder = self.root / 'cam_03/2026-12-15'
        jpg, = (folder / 'images').glob('*.jpg')
        prediction, = (folder / 'predictions').glob('*.json')
        self.assertEqual(jpg.stem, '08-30-00-200_task-a_c1_s2_f12')
        self.assertEqual(prediction.stem, jpg.stem)
        image = cv2.imdecode(np.frombuffer(jpg.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(image.shape, (96,160,3))
        self.assertEqual(int(image[1,1,0]), 200)
        self.assertEqual(int(image[60,80,0]), 80)
        saved = json.loads(prediction.read_text(encoding='utf-8'))
        self.assertEqual(saved['people'], info()['people'])
        self.assertEqual(saved['roi'], meta['roi'])
        self.assertEqual((saved['width'], saved['height']), (160,96))
        self.assertEqual(folder / saved['image_path'], jpg)
        self.assertEqual(saved['source_code'], 'cam_03')
        self.assertEqual(saved['task_id'], 'task-a')
        self.assertNotIn('image_path', meta)
        self.assertEqual(writer.snapshot(), dict(enabled=True, stopped=False, saved=1, pending=0,
            dropped=0, bytes=jpg.stat().st_size+prediction.stat().st_size, error=None))
        self.assertTrue((folder / 'metadata.json').is_file())

    def test_empty_detections_and_same_frame_names_across_tasks_and_dates(self):
        a, b = self.capture(), self.capture(task='task-b')
        for writer in (a,b):
            for day in ('2026-12-15', '2026-12-15', '2026-12-16'):
                self.assertTrue(writer.submit(self.frame, {**info(day=day), 'people':[]}))
        for writer in (a,b):
            writer.close()
            self.assertEqual(writer.snapshot()['saved'], 3)
        for day, count in (('2026-12-15',4), ('2026-12-16',2)):
            folder = self.root / 'cam_03' / day
            images = {p.stem for p in (folder/'images').glob('*.jpg')}
            predictions = {p.stem for p in (folder/'predictions').glob('*.json')}
            self.assertEqual(len(images), count)
            self.assertEqual(images, predictions)
        self.assertFalse(list(self.root.rglob('*.tmp')))

    def test_full_queue_drops_only_excess_frame_and_keeps_running(self):
        writer = self.capture(queue_size=1)
        release, entered = Event(), Event()

        def slow_write(*args):
            entered.set()
            release.wait(5)
            return 20

        with patch.object(writer, '_save', side_effect=slow_write):
            try:
                self.assertTrue(writer.submit(self.frame, info(1)))
                self.assertTrue(entered.wait(3))
                self.assertTrue(writer.submit(self.frame, info(2)))
                self.assertFalse(writer.submit(self.frame, info(3)))
                self.assertEqual(writer.snapshot()['pending'], 2)
            finally:
                release.set()
            writer.close()
        self.assertFalse(writer.stopped)
        stats = writer.snapshot()
        self.assertEqual((stats['saved'],stats['dropped'],stats['pending']), (2,1,0))
        self.assertIn('队列已满',stats['error'])

    def test_large_frames_respect_byte_limit_without_blocking_new_samples(self):
        writer = self.capture()
        with patch('runtime.training_capture.MAX_QUEUE_BYTES', self.frame.nbytes-1):
            self.assertFalse(writer.submit(self.frame, info(1)))
        self.assertTrue(writer.submit(self.frame, info(2)))
        writer.close()
        self.assertEqual(writer.snapshot()['saved'],1)
        self.assertEqual(writer.snapshot()['dropped'],1)

    def test_low_space_includes_size_of_pair_and_keeps_other_writer_usable(self):
        writer = TrainingCapture(self.root, 'cam_03', 'task-a')
        self.addCleanup(writer.close)
        with patch('runtime.training_capture.shutil.disk_usage',
                   return_value=SimpleNamespace(free=5*1024**3+1)):
            self.assertTrue(writer.submit(self.frame, info()))
            writer.close()
        stats = writer.snapshot()
        self.assertTrue(writer.stopped)
        self.assertIn('5 GiB', stats['error'])
        self.assertFalse(writer.submit(self.frame, info(13)))
        self.assertEqual((stats['saved'],stats['pending'],stats['dropped']), (0,0,1))
        self.assertFalse(list(self.root.rglob('*.jpg')))
        self.assertFalse(list(self.root.rglob('*.json')))
        other = self.capture(source='camera2')
        other.submit(self.frame, info())
        other.close()
        self.assertEqual(other.snapshot()['saved'], 1)

    def test_capture_start_failure_keeps_status_available(self):
        writer = self.capture()
        with patch('runtime.training_capture.threading.Thread.start', side_effect=RuntimeError()):
            self.assertFalse(writer.submit(self.frame, info()))
        writer.close()
        self.assertTrue(writer.stopped)
        self.assertEqual(writer.snapshot()['dropped'], 1)
        self.assertFalse(self.root.exists())

    def test_prediction_write_failure_removes_only_new_image_and_counts_all_pending(self):
        first = self.capture()
        first.submit(self.frame, info())
        first.close()
        before = {p:p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        writer = self.capture()
        entered, release = Event(), Event()
        original = Path.rename

        def fail_prediction(path, dest):
            if dest.parent.name == 'predictions':
                entered.set()
                release.wait(5)
                raise OSError('write failed')
            return original(path, dest)

        with patch.object(Path, 'rename', fail_prediction):
            try:
                self.assertTrue(writer.submit(self.frame, info()))
                self.assertTrue(entered.wait(3))
                self.assertTrue(writer.submit(self.frame, info(13)))
            finally:
                release.set()
            writer.close()
        stats = writer.snapshot()
        self.assertTrue(stats['stopped'])
        self.assertEqual((stats['pending'],stats['saved'],stats['dropped'],stats['bytes']), (0,0,2,0))
        self.assertEqual({p:p.read_bytes() for p in self.root.rglob('*') if p.is_file()}, before)

    def test_untrusted_identifiers_and_bad_directory_do_not_escape_or_raise(self):
        writer = self.capture(source='../cam', task='../task')
        writer.submit(self.frame, info())
        writer.close()
        self.assertEqual(writer.snapshot()['saved'], 1)
        self.assertEqual(len(list(self.root.rglob('*.jpg'))), 1)
        self.assertFalse((self.root.parent/'cam').exists())
        (self.root/'blocked').write_bytes(b'keep')
        writer = self.capture(source='blocked')
        writer.submit(self.frame, info())
        writer.close()
        self.assertTrue(writer.stopped)
        self.assertIsNotNone(writer.snapshot()['error'])
        self.assertEqual((self.root/'blocked').read_bytes(), b'keep')


if __name__ == '__main__':
    unittest.main()
