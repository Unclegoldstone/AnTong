"""路径均基于项目目录，避免依赖启动时的工作目录。"""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get("ANTONG_DATA_DIR", ROOT / "data"))
INCREMENT = ROOT / "increments" / "increment_001_ppe"
UPLOAD_LIMIT = 1024 * 1024 * 1024  # 单个视频上限 1 GiB，分块写入磁盘。
ORIGINS = ["http://127.0.0.1:5173", "http://localhost:5173", "http://127.0.0.1:4173", "http://localhost:4173", "http://127.0.0.1:5174", "http://localhost:5174", "http://127.0.0.1:5175", "http://localhost:5175", "http://127.0.0.1:8080", "http://localhost:8080"]
