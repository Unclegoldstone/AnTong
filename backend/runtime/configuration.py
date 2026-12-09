"""Versioned JSON configuration, written atomically under backend/data."""
import json
import os
import threading
from pathlib import Path
from uuid import uuid4


class ConfigurationStore:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()

    def read(self, name, default):
        with self.lock:
            path = self.root / name
            if not path.exists():
                return default
            value = json.loads(path.read_text(encoding='utf-8'))
            if value.get('version') != 1:
                raise ValueError('配置文件版本不支持')
            return value

    def write(self, name, value):
        with self.lock:
            path = self.root / name
            temporary = path.with_name(path.name + '.' + uuid4().hex + '.tmp')
            try:
                temporary.write_text(json.dumps({'version': 1, **value}, ensure_ascii=False, indent=2), encoding='utf-8')
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
