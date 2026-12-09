from task_test_support import ppe_registry
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import cv2
import numpy as np
from fastapi.testclient import TestClient
from common.schemas import Settings
from main import app
from runtime.manager import TaskManager


class ApiTests(unittest.TestCase):
    def test_reject_invalid_settings(self):
        with self.assertRaises(ValueError):
            Settings(incrementId="increment_001_ppe", threshold=2)
        with self.assertRaises(ValueError):
            Settings(incrementId="increment_001_ppe", roi=[.8, 0, .2, 1])

    def test_invalid_upload_does_not_leave_files(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            manager = TaskManager(tmp)
            with patch("api.routes.DATA", Path(tmp)), patch("api.routes.manager", manager), TestClient(app) as client:
                response = client.post("/api/v1/videos", files={"file": ("invalid.mp4", b"not a video", "video/mp4")})
                self.assertEqual(response.status_code, 400)
                self.assertEqual(list((Path(tmp) / "videos").iterdir()), [])
                self.assertEqual(client.post("/api/v1/tasks", json={"source_id": "../../bad", "source_type": "file", "settings": {"incrementId": "increment_001_ppe", "snapshotInterval": 0}}).status_code, 404)

    def test_uploaded_video_analyzes_all_frames_with_latest_frame_observer(self):
        # 动态生成 6 帧录像，不把媒体样例复制到增量内。
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            root = Path(tmp)
            video = root / "six.avi"
            writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*"MJPG"), 10, (320, 240))
            self.assertTrue(writer.isOpened())
            for i in range(6):
                writer.write(np.full((240, 320, 3), i * 10, np.uint8))
            writer.release()
            manager = TaskManager(root, ppe_registry())
            with patch("api.routes.DATA", root), patch("api.routes.manager", manager), TestClient(app) as client:
                with video.open("rb") as file:
                    response = client.post("/api/v1/videos", files={"file": ("six.avi", file, "video/avi")})
                self.assertEqual(response.status_code, 200, response.text)
                source_id = response.json()["id"]
                response = client.post("/api/v1/tasks", json={"source_id": source_id, "source_type": "file", "settings": {"incrementId": "increment_001_ppe", "snapshotInterval": 0, "sampleFps": 25}})
                task_id = response.json()["id"]
                seen = []
                with client.websocket_connect(f"/api/v1/tasks/{task_id}/stream") as socket:
                    while True:
                        packet = socket.receive_json()
                        if packet["type"] == "task":
                            continue
                        if packet["type"] != "frame":
                            self.assertEqual(packet["type"], "complete", packet)
                            self.assertEqual(packet["reason"], "eof")
                            break
                        seen.append(packet["frame_id"])
                        self.assertTrue(packet["image_base64"])
                        self.assertEqual(packet["output"]["frame_id"], packet["frame_id"])
                        self.assertIn("statistics", packet["output"])
                        self.assertIn("annotations", packet["output"])
                        stats = packet["output"]["statistics"]
                        self.assertEqual({m["key"] for m in stats if m["display"]}, {"person", "no_hardhat", "no_safety_vest"})
                        self.assertFalse(any(m["scope"] == "task_total" for m in stats))
                        socket.send_json({"type": "ack", "frame_id": packet["frame_id"]})
                self.assertTrue(seen)
                self.assertEqual(seen, sorted(set(seen)))
                self.assertTrue(set(seen).issubset(set(range(6))))
                snapshot = client.get(f"/api/v1/tasks/{task_id}/result").json()
                self.assertEqual(snapshot["processed_frames"], 6)
                self.assertEqual(manager.model().load_count, 1)
                self.assertIsNone(manager.get(task_id).tracking_session)
                summary = {m["key"]: m["value"] for m in snapshot["last_output"]["statistics"]}
                self.assertEqual(summary["person"], 0)
                self.assertEqual(summary["no_hardhat"], 0)

    def test_stop_before_stream(self):
        from runtime.manager import Task
        from common.schemas import TaskRequest
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            manager = TaskManager(tmp)
            task = Task(TaskRequest(source_id="test", settings={"incrementId": "increment_001_ppe", "snapshotInterval": 0}), Path(tmp) / "unused.mp4", {"frames": 2, "duration_s": 1})
            manager.tasks[task.id] = task
            with patch("api.routes.manager", manager), TestClient(app) as client:
                self.assertTrue(client.post(f"/api/v1/tasks/{task.id}/stop").json()["ok"])
                self.assertEqual(task.status, "finished")


if __name__ == "__main__":
    unittest.main()
