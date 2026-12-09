"""JPG原图和JSON证据是事实来源；SQLite仅提供检索，索引丢失可重建。"""
from datetime import datetime, timezone, timedelta
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
from uuid import uuid4
import cv2
from common.time_ocr import TimestampOCR, parse_overlay_time

TZ = timezone(timedelta(hours=8))
STATUSES = {'pending', 'confirmed', 'false_positive'}


def safe_code(value):
    code = re.sub(r'[^A-Za-z0-9_-]', '_', value)[:64].strip('_')
    if not code or code.upper() in {'CON','PRN','AUX','NUL',*[f'COM{i}' for i in range(1,10)],*[f'LPT{i}' for i in range(1,10)]}:
        code = 'source_' + hashlib.sha256(value.encode()).hexdigest()[:16]
    return code


def triggers(output):
    if not output.sampled:
        return []
    if output.increment_id == 'increment_003_danger_area':
        return ['intrusion'] if any(a.kind == 'intrusion' for a in output.alarms) else []
    values = {m.key: m.value for m in output.statistics}
    if output.increment_id == 'increment_001_ppe':
        return ['improper_attire'] if values.get('improper_attire', 0) > 0 else []
    return []


class ViolationStore:
    def __init__(self, root, ocr=None):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.ocr = ocr or TimestampOCR()
        self.lock = threading.RLock()
        self.db = self.root / '.records.sqlite3'
        with self.connect() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS records (
                id TEXT PRIMARY KEY, source_code TEXT, source_name TEXT, date TEXT, increment_id TEXT,
                status TEXT, saved_at TEXT, categories TEXT, metadata_path TEXT UNIQUE)''')
            db.execute('CREATE INDEX IF NOT EXISTS records_filter ON records(source_code,date,increment_id,status,saved_at)')
            empty = db.execute('SELECT COUNT(*) FROM records').fetchone()[0] == 0
        if empty:
            self.rebuild_index()

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.db, timeout=20)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def contained(self, relative):
        path = (self.root / relative).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError('记录路径超出证据目录')
        return path

    def index(self, db, record, path):
        db.execute('INSERT OR REPLACE INTO records VALUES (?,?,?,?,?,?,?,?,?)',
            (record['id'], record['source_code'], record['source_name'], record['date'], record['increment_id'],
             record['review']['status'], record['saved_at'], json.dumps(record['categories']), str(path.relative_to(self.root))))

    def rebuild_index(self):
        with self.lock, self.connect() as db:
            for path in self.root.glob('*/*/*/*.json'):
                try:
                    record = json.loads(path.read_text(encoding='utf-8'))
                    if self.contained(record['image_path']).is_file():
                        self.index(db, record, path)
                except (ValueError, KeyError, OSError):
                    continue

    @staticmethod
    def atomic_json(path, value):
        temporary = path.with_name(path.name + '.' + uuid4().hex + '.tmp')
        try:
            temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def save(self, task, frame, outputs, media_ms, occurred_at):
        candidates = [(out, triggers(out)) for out in outputs]
        candidates = [(out, kinds) for out, kinds in candidates if kinds]
        if not candidates:
            return []
        timestamp = self.ocr.read(frame, task.request.ocr_roi)
        overlay = parse_overlay_time(timestamp.get('value') or '')
        saved = datetime.fromisoformat(occurred_at)
        if overlay:
            date, clock = overlay.strftime('%Y-%m-%d'), overlay.strftime('%H-%M-%S')
        elif task.request.source_type == 'camera':
            date, clock = saved.strftime('%Y-%m-%d'), saved.strftime('%H-%M-%S')
            timestamp = {**timestamp, 'source': 'system_fallback', 'value': saved.isoformat(timespec='seconds')}
        else:
            date = 'unknown_date'
            seconds = max(0, int(media_ms / 1000))
            clock = f'video-{seconds//3600:02d}-{seconds//60%60:02d}-{seconds%60:02d}'
        source_code = safe_code(task.request.source_code or task.request.input_id or task.request.source_id)
        ok, encoded = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 90])
        if not ok:
            raise ValueError('违规原图JPG编码失败')
        records = []
        with self.lock, self.connect() as db:
            for output, kinds in candidates:
                # Keep only the current PPE policy's count and non-compliant
                # person boxes in new evidence. Old records remain unchanged.
                if output.increment_id == 'increment_001_ppe':
                    output = output.model_copy(update={
                        'statistics': [metric for metric in output.statistics if metric.key == 'improper_attire'],
                        'annotations': [box for box in output.annotations if box.class_name == 'improper_attire'],
                    })
                values = {m.key:m.value for m in output.statistics}
                keys = ('person','intrusion_person') if output.increment_id == 'increment_003_danger_area' else ('improper_attire',)
                tag = '-'.join(str(values.get(key,0)) for key in keys)
                folder = self.contained(f'{source_code}/{date}/{safe_code(output.increment_id)}')
                folder.mkdir(parents=True, exist_ok=True)
                stem = f'{clock}_[{tag}]'
                path = folder / (stem + '.jpg')
                suffix = 1
                while path.exists() or path.with_suffix('.json').exists():
                    suffix += 1; path = folder / f'{stem}_{suffix}.jpg'
                record = {'schema_version':1, 'id':uuid4().hex, 'record_type':'violation_snapshot',
                    'source_code':source_code, 'source_name':task.request.source_name or source_code,
                    'source_type':task.request.source_type, 'source_id':task.request.source_id, 'input_id':task.request.input_id,
                    'task_id':task.id, 'increment_id':output.increment_id, 'date':date, 'saved_at':occurred_at,
                    'timestamp':timestamp, 'video_seconds':media_ms/1000 if task.request.source_type=='file' else None,
                    'source_file':task.metadata.get('name'), 'cycle_index':task.cycle_index, 'segment_index':task.segment_index,
                    'frame_id':output.frame_id, 'width':frame.shape[1], 'height':frame.shape[0], 'tag':tag,
                    'categories':kinds, 'output':output.model_dump(mode='json'),
                    'settings':next(c.model_dump(mode='json') for c in task.request.selected_algorithms() if c.incrementId==output.increment_id),
                    'model_version':task.model_versions.get(output.increment_id),
                    'image_path':str(path.relative_to(self.root)), 'image_format':'jpg', 'image_quality':90,
                    'review':{'status':'pending','note':'','updated_at':None,'revision':0,'history':[]}}
                temporary = path.with_name(path.name+'.tmp')
                try:
                    temporary.write_bytes(encoded.tobytes()); os.replace(temporary,path)
                    self.atomic_json(path.with_suffix('.json'), record)
                    self.index(db, record, path.with_suffix('.json'))
                except Exception:
                    temporary.unlink(missing_ok=True)
                    if not path.with_suffix('.json').exists(): path.unlink(missing_ok=True)
                    raise
                records.append(record['id'])
        return records

    def get(self, record_id):
        if not re.fullmatch(r'[a-f0-9]{32}', record_id):
            raise KeyError('记录不存在')
        with self.lock, self.connect() as db:
            row = db.execute('SELECT metadata_path FROM records WHERE id=?',(record_id,)).fetchone()
            if not row: raise KeyError('记录不存在')
            path = self.contained(row['metadata_path'])
            return json.loads(path.read_text(encoding='utf-8')), path

    def query(self, source='', date='', increment='', status='', category='', page=1, page_size=30):
        clauses, params = [], []
        for column,value in [('source_code',source),('date',date),('increment_id',increment),('status',status)]:
            if value: clauses.append(column+'=?'); params.append(value)
        if category:
            clauses.append('EXISTS (SELECT 1 FROM json_each(records.categories) WHERE value=?)'); params.append(category)
        where = (' WHERE '+' AND '.join(clauses)) if clauses else ''
        with self.lock, self.connect() as db:
            total = db.execute('SELECT COUNT(*) FROM records'+where, params).fetchone()[0]
            rows = db.execute('SELECT id FROM records'+where+' ORDER BY saved_at DESC,id DESC LIMIT ? OFFSET ?',
                [*params,page_size,(page-1)*page_size]).fetchall()
            items = [self.get(row['id'])[0] for row in rows]
        return {'items':items,'total':total,'page':page,'page_size':page_size}

    def options(self):
        with self.lock, self.connect() as db:
            return {'sources':[dict(r) for r in db.execute('SELECT source_code,MAX(source_name) AS source_name FROM records GROUP BY source_code ORDER BY source_code')],
                    'dates':[r[0] for r in db.execute('SELECT DISTINCT date FROM records ORDER BY date DESC')],
                    'increments':[r[0] for r in db.execute('SELECT DISTINCT increment_id FROM records ORDER BY increment_id')]}

    def review(self, record_id, status, note, revision):
        if status not in STATUSES: raise ValueError('审阅状态无效')
        with self.lock, self.connect() as db:
            record,path = self.get(record_id)
            if record['review']['revision'] != revision:
                raise RuntimeError('记录已被其他窗口修改，请重新加载后审阅')
            now = datetime.now(TZ).isoformat(timespec='seconds')
            record['review']['history'].append({'from':record['review']['status'],'to':status,'note':note,'at':now})
            record['review'].update(status=status,note=note,updated_at=now,revision=revision+1)
            self.atomic_json(path,record)
            self.index(db,record,path)
            return record
