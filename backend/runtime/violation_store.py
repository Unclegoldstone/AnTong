"""从违规证据 JSON、按日保存的着装检测记录 JSONL 和旧版着装检测 JSON 重建 SQLite 检索索引。"""
from datetime import datetime
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import threading
from uuid import uuid4
import cv2
from increments.increment_004_vehicle_speed.inference import INCREMENT_ID as SPEED
from runtime.passages import PassageArchive, PassageWriter
from common.time_ocr import TimestampOCR, parse_overlay_time

PPE = 'increment_001_ppe'
DANGER = 'increment_003_danger_area'
COUNTS = ('total_people', 'compliant', 'improper_attire', 'no_helmet', 'no_vest', 'both_missing')


def _merge_unknown(counts):
    """按两类口径读取旧统计，保持原始 JSON 和 SQLite 历史索引不变。"""
    if counts is not None and 'unknown' in counts:
        counts['compliant'] += counts.pop('unknown')


def _inspection_view(summary):
    if summary['inspection']['status'] == 'completed':
        _merge_unknown(summary['statistics'])
    else:
        summary['statistics'] = None
    return summary


def safe_code(value):
    code = re.sub(r'[^A-Za-z0-9_-]', '_', value)[:64].strip('_')
    if not code or code.upper() in {'CON','PRN','AUX','NUL',*[f'COM{i}' for i in range(1,10)],*[f'LPT{i}' for i in range(1,10)]}:
        code = 'source_' + hashlib.sha256(value.encode()).hexdigest()[:16]
    return code


def triggers(output):
    if not output.sampled:
        return []
    if output.increment_id == SPEED:
        return ['overspeed'] if any(a.kind == 'overspeed' for a in output.alarms) else []
    if output.increment_id == DANGER:
        return ['intrusion'] if any(a.kind == 'intrusion' for a in output.alarms) else []
    values = {m.key: m.value for m in output.statistics}
    if output.increment_id == PPE:
        inspection = getattr(output, 'inspection', None)
        if inspection and inspection.get('status') != 'completed':
            return []
        return ['improper_attire'] if values.get('improper_attire', 0) > 0 else []
    return []


def _violation_box(increment, box):
    if box.get('type', 'bbox') != 'bbox':
        return False
    kind = box.get('class_name')
    if increment == SPEED:
        return kind == 'overspeed_vehicle'
    if increment == DANGER:
        return kind == 'intrusion_person'
    if increment != PPE:
        return False
    # 旧版人员、装备分开标框。复用当时判定，不能把普通人员或装备框当作违规对象。
    return kind == 'improper_attire' or (kind == 'Person' and box.get('level') == 'warning')


def _non_violation_boxes(increment, annotations):
    """非违规人员仅保存整帧叠加所需的归一化坐标，不参与证据编号或裁剪。"""
    classes = {PPE: ('compliant_attire', 'Person'), DANGER: ('danger_person',)}.get(increment, ())
    boxes = []
    for box in annotations:
        if (box.get('type', 'bbox') != 'bbox' or box.get('level') != 'normal'
                or box.get('class_name') not in classes):
            continue
        coords = box.get('coordinates')
        if not isinstance(coords, (list, tuple)) or len(coords) != 4:
            continue
        if not all(type(v) in (int, float) for v in coords):
            continue
        x1, y1, x2, y2 = coords
        if 0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1:
            boxes.append(list(coords))
    return boxes


def crop_bounds(coordinates, shape):
    h, w = shape[:2]
    x, y, r, b = coordinates
    if not all(math.isfinite(v) for v in coordinates) or not x < r or not y < b:
        raise ValueError('违规人员裁剪框无效')
    left, top = max(0, math.floor(x*w)), max(0, math.floor(y*h))
    right, bottom = min(w, math.ceil(r*w)), min(h, math.ceil(b*h))
    if left >= right or top >= bottom:
        raise ValueError('违规人员裁剪框无效')
    return left, top, right, bottom


class ReviewConflict(Exception):
    pass


# 以证据 ID 关联复核结论。同一人两项均缺时，违规人数只增加一人。
_REVIEW_SUMMARY = '''(
    SELECT record_id, COUNT(*) AS reviewed,
           SUM(no_helmet OR no_vest) AS confirmed,
           SUM(no_helmet) AS helmets, SUM(no_vest) AS vests,
           SUM(no_helmet AND no_vest) AS both
    FROM feedback.person_reviews GROUP BY record_id
) AS decisions'''


class ViolationStore:
    def __init__(self, root, ocr=None):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.ocr = ocr or TimestampOCR()
        self.lock = threading.RLock()
        self.db = self.root / '.records.sqlite3'
        self.review_db = self.contained('.attire-reviews.sqlite3')
        with self.connect(reviews=True) as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('''CREATE TABLE IF NOT EXISTS feedback.person_reviews (
                record_id TEXT NOT NULL, person_index INTEGER NOT NULL,
                no_helmet INTEGER NOT NULL CHECK(no_helmet IN (0,1)),
                no_vest INTEGER NOT NULL CHECK(no_vest IN (0,1)),
                revision INTEGER NOT NULL, reviewed_at TEXT NOT NULL,
                PRIMARY KEY(record_id, person_index))''')
            db.execute('''CREATE TABLE IF NOT EXISTS records (
                id TEXT PRIMARY KEY, source_code TEXT, source_name TEXT, date TEXT, increment_id TEXT,
                saved_at TEXT, categories TEXT, metadata_path TEXT UNIQUE, ppe_people INTEGER NOT NULL DEFAULT 0)''')
            if 'ppe_people' not in {col['name'] for col in db.execute('PRAGMA table_info(records)')}:
                # 升级已有索引。只在首次升级时读取旧着装证据，不改写 JSON。
                db.execute('ALTER TABLE records ADD COLUMN ppe_people INTEGER NOT NULL DEFAULT 0')
                rows = db.execute('SELECT id,metadata_path FROM records WHERE increment_id=?', (PPE,))
                for row in rows:
                    try:
                        record = json.loads(self.contained(row['metadata_path']).read_text(encoding='utf-8'))
                        count = self._ppe_people(record)
                    except (OSError, ValueError, TypeError, KeyError):
                        continue
                    db.execute('UPDATE records SET ppe_people=? WHERE id=?', (count, row['id']))
            db.execute('CREATE INDEX IF NOT EXISTS records_filter ON records(source_code,date,increment_id,saved_at)')
            db.execute('''CREATE TABLE IF NOT EXISTS inspections (
                id TEXT PRIMARY KEY, source_code TEXT, date TEXT, task_id TEXT, saved_at TEXT,
                completed INTEGER, summary TEXT NOT NULL)''')
            db.execute('CREATE INDEX IF NOT EXISTS inspection_filter ON inspections(source_code,date,saved_at)')
            db.execute('CREATE INDEX IF NOT EXISTS inspection_tasks ON inspections(task_id,saved_at)')
            empty = not db.execute('SELECT 1 FROM records LIMIT 1').fetchone() and not db.execute(
                'SELECT 1 FROM inspections LIMIT 1').fetchone()
        self.passages = PassageArchive(self)
        if empty:
            with self.connect() as db:
                if db.execute('SELECT 1 FROM passages LIMIT 1').fetchone():
                    return
            self.rebuild_index()

    @contextmanager
    def connect(self, *, reviews=False):
        db = sqlite3.connect(self.db, timeout=20)
        db.row_factory = sqlite3.Row
        try:
            if reviews:
                # 复核数据独立持久化，重建 .records.sqlite3 时仍可按证据 ID 关联。
                db.execute('ATTACH DATABASE ? AS feedback', (str(self.review_db),))
            with db:
                yield db
        finally:
            db.close()

    def contained(self, relative):
        path = (self.root / relative).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError('记录路径超出证据目录')
        return path

    @staticmethod
    def _ppe_people(record):
        if record['increment_id'] != PPE:
            return 0
        return sum(_violation_box(PPE, box) for box in record['output']['annotations'])

    def index(self, db, record, path):
        # 旧索引带可空的 status 列，按列名写入即可同时兼容两种表结构。
        db.execute('''INSERT OR REPLACE INTO records
            (id,source_code,source_name,date,increment_id,saved_at,categories,metadata_path,ppe_people)
            VALUES (?,?,?,?,?,?,?,?,?)''',
            (record['id'], record['source_code'], record['source_name'], record['date'], record['increment_id'],
             record['saved_at'], json.dumps(record['categories']), str(path.relative_to(self.root)),
             self._ppe_people(record)))
        if record.get('inspection_summary'):
            self._index_inspection(db, record['inspection_summary'])

    @staticmethod
    def _index_inspection(db, item):
        db.execute('INSERT OR REPLACE INTO inspections VALUES (?,?,?,?,?,?,?)',
            (item['id'], item['source_code'], item['date'], item['task_id'], item['saved_at'],
             int(item['inspection']['status'] == 'completed'), json.dumps(item, ensure_ascii=False)))

    def _append_inspection(self, summary):
        path = self.contained(f"{summary['source_code']}/{summary['date']}/inspections/history.jsonl")
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(summary, ensure_ascii=False, separators=(',', ':')).encode('utf-8') + b'\n'
        with path.open('a+b') as archive:
            # 上次中断可能留下半行。先补换行，避免下条完整记录与残行粘连。
            if archive.seek(0, os.SEEK_END):
                archive.seek(-1, os.SEEK_END)
                if archive.read(1) != b'\n':
                    line = b'\n' + line
            archive.write(line)

    def rebuild_index(self):
        with self.lock, self.connect() as db:
            self.passages.rebuild(db)
            for path in self.root.glob('*/*/inspections/history.jsonl'):
                try:
                    with self.contained(path).open('rb') as archive:
                        for line in archive:
                            try:
                                item = json.loads(line)
                                if isinstance(item, dict) and item.get('record_type') == 'ppe_inspection':
                                    self._index_inspection(db, item)
                            except (ValueError, TypeError, KeyError, sqlite3.ProgrammingError):
                                # 单条记录损坏（包括截断的 UTF-8）不影响同日其余记录。
                                continue
                except (OSError, ValueError):
                    continue
            # 保留旧版逐轮 JSON 和含着装检测摘要的违规证据。
            for path in self.root.glob('*/*/*/*.json'):
                try:
                    record = json.loads(self.contained(path).read_text(encoding='utf-8'))
                    if not isinstance(record, dict):
                        continue
                    if record.get('record_type') == 'ppe_inspection':
                        self._index_inspection(db, record)
                    elif self.contained(record['image_path']).is_file():
                        self.index(db, record, path)
                except (TypeError, ValueError, KeyError, OSError):
                    continue

    @staticmethod
    def atomic_json(path, value):
        temporary = path.with_name(path.name + '.' + uuid4().hex + '.tmp')
        try:
            temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    @staticmethod
    def _inspection(task, output, source_code, media_ms, occurred_at):
        inspection = getattr(output, 'inspection', None) or {}
        status = inspection.get('status')
        if status not in ('completed', 'incomplete') or (status == 'completed' and not output.sampled):
            return None
        counts = None
        if status == 'completed':
            values = {m.key:m.value for m in output.statistics}
            if values.get('unknown', 0) < 0 or values['compliant'] < 0:
                raise ValueError('着装检测统计与人数不一致')
            _merge_unknown(values)
            counts = {key:values[key] for key in COUNTS}
            if (min(counts.values()) < 0 or
                    counts['total_people'] != counts['improper_attire'] + counts['compliant'] or
                    counts['improper_attire'] != counts['no_helmet'] + counts['no_vest'] - counts['both_missing'] or
                    counts['both_missing'] > min(counts['no_helmet'], counts['no_vest'])):
                raise ValueError('着装检测统计与人数不一致')
        # 跳转、循环和不同任务各有自己的窗口。重复接收同一轮结果时幂等。
        start = inspection.get('window_start_ms')
        key = [task.id, task.cycle_index, task.segment_index,
               float(start if start is not None else output.timestamp_ms)]
        identity = hashlib.sha256(json.dumps(key).encode()).hexdigest()[:32]
        return {'record_type':'ppe_inspection', 'id':identity, 'task_id':task.id,
            'source_code':source_code, 'source_name':task.request.source_name or source_code,
            'source_type':task.request.source_type, 'source_id':task.request.source_id, 'input_id':task.request.input_id,
            'date':occurred_at[:10], 'saved_at':occurred_at, 'frame_id':output.frame_id,
            'cycle_index':task.cycle_index, 'segment_index':task.segment_index,
            'video_seconds':media_ms/1000 if task.request.source_type=='file' else None,
            'inspection':inspection, 'statistics':counts, 'violation_id':None}

    def _ppe_images(self, path, frame, record, output, created):
        """从同一张代表帧生成带框全景和人员裁剪。原始图继续供前端独立叠加。"""
        def write(name, image):
            dest = path.with_name(path.stem + name + '.jpg')
            ok, encoded = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, 95])
            if not ok:
                raise ValueError('着装检测证据编码失败')
            with dest.open('xb') as file:
                created.append(dest)
                file.write(encoded.tobytes())
            return str(dest.relative_to(self.root))

        people = []
        w = frame.shape[1]
        overview = frame.copy()
        if len(output.annotations) != record['inspection_summary']['statistics']['improper_attire']:
            raise ValueError('着装违规人数与证据框数量不一致')
        for index, box in enumerate(output.annotations):
            left, top, right, bottom = crop_bounds(box.coordinates, frame.shape)
            crop = frame[top:bottom, left:right]
            people.append({'image_path':write(f'_person_{index+1:02d}', crop),
                           'target_id':box.target_id, 'annotation_id':box.id,
                           'helmet':box.attributes.get('helmet'), 'vest':box.attributes.get('vest')})
            cv2.rectangle(overview,(left,top),(right-1,bottom-1),(22,30,225),max(2, w//800))
            cv2.putText(overview, f'#{index+1}', (left, max(16, top-4)), cv2.FONT_HERSHEY_SIMPLEX,
                        max(.55, w/3200), (22,30,225), 2, cv2.LINE_AA)
        record.update(overview_path=write('_overview', overview), person_images=people)

    def save(self, task, frame, outputs, media_ms, occurred_at):
        summary = None
        ppe = next((out for out in outputs if out.increment_id == PPE), None)
        if ppe is not None and getattr(ppe, 'inspection', None):
            if not task.request.record_violations or getattr(task, 'force_snapshot', False):
                return []
            source_code = safe_code(task.request.source_code or task.request.input_id or task.request.source_id)
            summary = self._inspection(task, ppe, source_code, media_ms, occurred_at)
        if summary:
            with self.lock, self.connect() as db:
                # 同一目录可能被多个存储实例使用，先取得写锁再查重和追加。
                db.execute('BEGIN IMMEDIATE')
                if db.execute('SELECT 1 FROM inspections WHERE id=?', (summary['id'],)).fetchone():
                    outputs = [out for out in outputs if out is not ppe]
                    summary = None
                elif not triggers(ppe):
                    # 无违规和未完成的着装检测记录共用每路每天一份日志，追加失败时回滚索引。
                    self._index_inspection(db, summary)
                    self._append_inspection(summary)
                    summary = None
        records = []
        for out in outputs:
            if out.increment_id != SPEED or not getattr(out, '_passages', None):
                continue
            if not task.request.record_violations or getattr(task, 'force_snapshot', False):
                continue
            request = task.request
            config = next(c for c in request.selected_algorithms() if c.incrementId == SPEED)
            source = safe_code(request.source_code or request.input_id or request.source_id)
            # 复制当前片段和轮次，后台写入不读取持续变化的任务状态。
            context = dict(source_code=source, source_name=request.source_name or source,
                source_type=request.source_type, source_id=request.source_id, input_id=request.input_id,
                source_file=task.metadata.get('name'), task_id=task.id, cycle_index=task.cycle_index,
                segment_index=task.segment_index, model_version=task.model_versions.get(SPEED),
                settings=config.model_dump(mode='json'), height=frame.shape[0], width=frame.shape[1])
            if hasattr(task, 'passage_writer') and task.passage_writer is None:
                task.passage_writer = PassageWriter(self.passages, config.vehicleSpeed, source, request.input_id)
            for passage in out._passages:
                job = dict(context=context, out=out, passage=passage, photos=out._captures.get(passage.target_id, {}),
                           config=config.vehicleSpeed, media_ms=media_ms, occurred_at=occurred_at, ocr_roi=request.ocr_roi)
                if getattr(task, 'passage_writer', None):
                    task.passage_writer.submit(job)
                else:
                    # 工具直接调用存储时没有任务生命周期，返回前完成写入。
                    record = self.passages.write(**job)
                    if record['categories']:
                        records.append(record['id'])
        regular = [out for out in outputs if out.increment_id != SPEED]
        return records + self._save_violations(task, frame, regular, media_ms, occurred_at, summary)

    def _save_violations(self, task, frame, outputs, media_ms, occurred_at, summary):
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
                non_violation_boxes = _non_violation_boxes(
                    output.increment_id, (box.model_dump() for box in output.annotations))
                if output.increment_id == PPE:
                    if summary and db.execute('SELECT 1 FROM inspections WHERE id=?', (summary['id'],)).fetchone():
                        continue
                    keys = COUNTS if summary else ('improper_attire',)
                    output = output.model_copy(update={
                        'statistics': [metric.model_copy(update={'value':summary['statistics'][metric.key]})
                                       if summary else metric for metric in output.statistics if metric.key in keys],
                        'annotations': [box for box in output.annotations if box.type == 'bbox' and box.class_name == 'improper_attire'],
                    })
                elif output.increment_id == DANGER:
                    output = output.model_copy(update={
                        'annotations': [box for box in output.annotations if box.type == 'bbox' and box.class_name == 'intrusion_person'],
                    })
                values = {m.key:m.value for m in output.statistics}
                keys = ('person','intrusion_person') if output.increment_id == DANGER else ('improper_attire',)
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
                    'non_violation_boxes':non_violation_boxes,
                    'settings':next(c.model_dump(mode='json') for c in task.request.selected_algorithms() if c.incrementId==output.increment_id),
                    'model_version':task.model_versions.get(output.increment_id),
                    'image_path':str(path.relative_to(self.root)), 'image_format':'jpg', 'image_quality':90}
                temporary = path.with_name(path.name+'.tmp')
                created = []
                try:
                    if output.increment_id == PPE and summary:
                        summary['violation_id'] = record['id']
                        record.update(schema_version=2, inspection_summary=summary)
                        self._ppe_images(path, frame, record, output, created)
                    temporary.write_bytes(encoded.tobytes()); os.replace(temporary,path)
                    self.atomic_json(path.with_suffix('.json'), record)
                    self.index(db, record, path.with_suffix('.json'))
                except Exception:
                    temporary.unlink(missing_ok=True)
                    if not path.with_suffix('.json').exists():
                        path.unlink(missing_ok=True)
                        for image in created:
                            image.unlink(missing_ok=True)
                    raise
                records.append(record['id'])
        return records

    def get(self, record_id):
        with self.lock, self.connect(reviews=True) as db:
            db.execute('BEGIN')
            return self._read_record(db, record_id)

    def _read_record(self, db, record_id):
        if not re.fullmatch(r'[a-f0-9]{32}', record_id):
            raise KeyError('记录不存在')
        row = db.execute('SELECT metadata_path FROM records WHERE id=?',(record_id,)).fetchone()
        if not row: raise KeyError('记录不存在')
        path = self.contained(row['metadata_path'])
        record = json.loads(path.read_text(encoding='utf-8'))
        # 忽略旧版整条记录的备注。人工结论只从逐人复核库读取。
        if record['id'] != record_id:
            raise KeyError('证据编号不匹配')
        record.pop('review', None)
        if record.get('record_type') == 'vehicle_passage':
            passage = db.execute('SELECT record_no FROM passages WHERE id=?', (record_id,)).fetchone()
            if passage:
                record['passage']['record_no'] = passage['record_no']
                record['tag'] = f"{passage['record_no']}-{record['passage']['speed_kmh']:.2f}kmh"
        output = record['output']
        if record['increment_id'] == PPE:
            if record.get('inspection_summary'):
                _inspection_view(record['inspection_summary'])
            metrics = {m['key']: m for m in output.get('statistics', [])}
            if 'unknown' in metrics and 'compliant' in metrics:
                metrics['compliant']['value'] += metrics.pop('unknown')['value']
                output['statistics'] = list(metrics.values())
        if 'non_violation_boxes' not in record:
            # 部分旧记录只保存了违规框，缺失坐标时不根据人数推测位置。
            boxes = _non_violation_boxes(record['increment_id'], output['annotations'])
            if boxes:
                record['non_violation_boxes'] = boxes
        output['annotations'] = [box for box in output['annotations']
                                 if _violation_box(record['increment_id'], box)]
        if 'person_images' in record:
            ids = {box['id'] for box in output['annotations']}
            record['person_images'] = [img for img in record['person_images'] if img.get('annotation_id') in ids]
        if record['increment_id'] == PPE:
            reviews = [None] * len(output['annotations'])
            for row in db.execute('SELECT * FROM feedback.person_reviews WHERE record_id=?', (record_id,)):
                index = row['person_index']
                if 0 <= index < len(reviews):
                    labels = [key for key in ('no_helmet', 'no_vest') if row[key]]
                    reviews[index] = dict(labels=labels or ['compliant'], revision=row['revision'],
                                          reviewed_at=row['reviewed_at'])
            record.update(person_reviews=reviews, pending_people=reviews.count(None))
        return record, path

    def review_person(self, record_id, index, labels, revision):
        if (not labels or len(set(labels)) != len(labels)
                or (labels != ['compliant'] and not set(labels) <= {'no_helmet', 'no_vest'})):
            raise ValueError('请选择缺失装备或单独选择合规')
        if type(revision) is not int or revision < 0:
            raise ValueError('复核版本无效')
        with self.lock, self.connect(reviews=True) as db:
            # 同一证据目录可能由多个实例同时使用。先取写锁，再核对当前对象的版本。
            db.execute('BEGIN IMMEDIATE')
            record, _ = self._read_record(db, record_id)
            if record['increment_id'] != PPE or not 0 <= index < len(record['person_reviews']):
                raise KeyError('着装复核对象不存在')
            existing = record['person_reviews'][index]
            if revision != (existing['revision'] if existing else 0):
                raise ReviewConflict('此人的复核结果已更新，请核对最新结果后再保存')
            db.execute('''INSERT INTO feedback.person_reviews
                (record_id,person_index,no_helmet,no_vest,revision,reviewed_at) VALUES (?,?,?,?,?,?)
                ON CONFLICT(record_id,person_index) DO UPDATE SET
                    no_helmet=excluded.no_helmet, no_vest=excluded.no_vest,
                    revision=excluded.revision, reviewed_at=excluded.reviewed_at''',
                (record_id, index, 'no_helmet' in labels, 'no_vest' in labels, revision + 1,
                 datetime.now().astimezone().isoformat(timespec='seconds')))
            return self._read_record(db, record_id)[0]

    @staticmethod
    def _neighbor(db, matches, params, anchor_id, move, *, history=False):
        # 优先按保存时间定位，同一时刻用各列表自身的 ID 排序。已审完的锚点可能已不可见。
        if move == 'next_pending':
            condition, relation, order = 'ppe_people > COALESCE(reviewed,0)', '<', 'DESC'
        elif move == 'previous_reviewed':
            condition, relation, order = 'reviewed > 0', '>', 'ASC'
        else:
            raise ValueError('不支持的复核方向')
        key = 'inspections' if history else 'records'
        record_id = 'records.id'
        anchor = db.execute(f'SELECT {key}.saved_at, {key}.id {matches} AND {record_id}=?',
                            [*params, anchor_id]).fetchone()
        if not anchor:
            return None
        return db.execute(f'''SELECT {record_id} AS id, {key}.saved_at AS saved_at {matches}
            AND {condition} AND ({key}.saved_at,{key}.id) {relation} (?,?)
            ORDER BY {key}.saved_at {order}, {key}.id {order} LIMIT 1''',
            [*params, *anchor]).fetchone()

    def inspection_neighbor(self, anchor_id, move, source='', date='', task_id=''):
        # 着装检测记录按检测日期和任务筛选，不能套用证据画面的 OCR 日期。
        filters = {k:v for k,v in (('source_code', source), ('date', date), ('task_id', task_id)) if v}
        where = ''.join(' AND inspections.' + k + '=?' for k in filters)
        matches = f'''FROM inspections JOIN records ON records.id=json_extract(summary,'$.violation_id')
            LEFT JOIN {_REVIEW_SUMMARY} ON record_id=records.id WHERE inspections.completed=1 {where}'''
        with self.lock, self.connect(reviews=True) as db:
            db.execute('BEGIN')
            target = self._neighbor(db, matches, list(filters.values()), anchor_id, move, history=True)
            return self._read_record(db, target['id'])[0] if target else None

    def query(self, source='', date='', increment='', category='', page=1, page_size=30, pending_only=False,
              anchor_id='', move=None):
        clauses, params = [], []
        for column,value in [('source_code',source),('date',date),('increment_id',increment)]:
            if value: clauses.append(column+'=?'); params.append(value)
        if category:
            clauses.append('EXISTS (SELECT 1 FROM json_each(records.categories) WHERE value=?)'); params.append(category)
        scope = f'FROM records LEFT JOIN {_REVIEW_SUMMARY} ON record_id=records.id WHERE 1=1'
        if clauses:
            scope += ' AND ' + ' AND '.join(clauses)
        matches = scope + (' AND ppe_people > COALESCE(reviewed,0)' if pending_only else '')
        with self.lock, self.connect(reviews=True) as db:
            db.execute('BEGIN')
            counts = db.execute(f'''SELECT COUNT(*) AS total,
                COUNT(CASE WHEN ppe_people > COALESCE(reviewed,0) THEN 1 END) AS pending_records,
                COALESCE(SUM(MAX(0,ppe_people-COALESCE(reviewed,0))),0) AS pending_people
                {matches}''', params).fetchone()
            target = None
            if move:
                target = self._neighbor(db, scope, params, anchor_id, move)
                if target:
                    # 用当前筛选的可见行定位目标页。仅看待复核时，已审记录仍可单独回看。
                    preceding = db.execute(f'SELECT COUNT(*) {matches} AND (saved_at,id) > (?,?)',
                                           [*params,target['saved_at'],target['id']]).fetchone()[0]
                    page = preceding // page_size + 1
                page = min(page, max(1, (counts['total'] + page_size - 1) // page_size))
            rows = db.execute(f'SELECT id {matches} ORDER BY saved_at DESC,id DESC LIMIT ? OFFSET ?',
                [*params,page_size,(page-1)*page_size]).fetchall()
            items = [self._read_record(db, row['id'])[0] for row in rows]
            result = {'items':items, **dict(counts), 'page':page, 'page_size':page_size}
            if move:
                selected = None
                if target:
                    selected = next((item for item in items if item['id'] == target['id']), None)
                    if selected is None:
                        selected = self._read_record(db, target['id'])[0]
                result['selected'] = selected
            return result

    def inspections(self, source='', date='', task_id='', page=1, page_size=30):
        """未复核的初筛对象单列。行与跨页汇总使用同一查询，原始检测摘要保持不变。"""
        filters = {k:v for k,v in (('source_code', source), ('date', date), ('task_id', task_id)) if v}
        where = ' WHERE ' + ' AND '.join(k+'=?' for k in filters) if filters else ''
        params = list(filters.values())
        # 总数减去初筛违规人数即原合规人数，其中包含旧版的 unknown。
        history = f'''WITH history AS (
            SELECT id, saved_at, completed, summary,
                json_extract(summary,'$.statistics.total_people') AS total_people,
                json_extract(summary,'$.statistics.total_people')
                    - json_extract(summary,'$.statistics.improper_attire')
                    + COALESCE(reviewed-confirmed,0) AS compliant,
                COALESCE(confirmed,0) AS improper_attire, COALESCE(helmets,0) AS no_helmet,
                COALESCE(vests,0) AS no_vest, COALESCE(both,0) AS both_missing,
                MAX(0,json_extract(summary,'$.statistics.improper_attire') - COALESCE(reviewed,0)) AS pending_people
            FROM inspections LEFT JOIN {_REVIEW_SUMMARY}
                ON record_id=json_extract(summary,'$.violation_id') {where}
        )'''
        keys = (*COUNTS, 'pending_people')
        sums = ','.join(f'COALESCE(SUM(CASE WHEN completed THEN {key} END),0) AS {key}' for key in keys)
        with self.lock, self.connect(reviews=True) as db:
            db.execute('BEGIN')
            totals = dict(db.execute(history + f'''SELECT COUNT(*) AS total, COALESCE(SUM(completed),0) AS completed,
                COUNT(CASE WHEN completed AND improper_attire>0 THEN 1 END) AS violating_inspections,
                COUNT(CASE WHEN completed AND pending_people>0 THEN 1 END) AS pending_records,
                {sums} FROM history''', params).fetchone())
            total = totals.pop('total')
            totals['incomplete'] = total - totals['completed']
            items = []
            for row in db.execute(history + 'SELECT * FROM history ORDER BY saved_at DESC,id DESC LIMIT ? OFFSET ?',
                                  [*params,page_size,(page-1)*page_size]):
                item = json.loads(row['summary'])
                item['statistics'] = {key: row[key] for key in keys} if row['completed'] else None
                items.append(item)
        return {'items':items,'total':total,'page':page,'page_size':page_size,'totals':totals}

    def options(self):
        with self.lock, self.connect() as db:
            return {'sources':[dict(r) for r in db.execute('SELECT source_code,MAX(source_name) AS source_name FROM records GROUP BY source_code ORDER BY source_code')],
                    'dates':[r[0] for r in db.execute('SELECT DISTINCT date FROM records ORDER BY date DESC')],
                    'increments':[r[0] for r in db.execute('SELECT DISTINCT increment_id FROM records ORDER BY increment_id')]}
