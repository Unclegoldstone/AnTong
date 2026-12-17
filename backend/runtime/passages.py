"""车辆通行存档。每个通行事件一份元数据，超速时同时加入违规索引。"""
from dataclasses import asdict
from datetime import datetime, timedelta
import json
import logging
import os
from queue import Empty, Queue
import re
from threading import Thread
from uuid import uuid4

import cv2
import numpy as np

from common.schemas import VideoDisplaySettings
from common.time_ocr import parse_overlay_time
from increments.increment_004_vehicle_speed.inference import INCREMENT_ID, vehicle
from runtime.video_export import AnnotationRenderer

logger = logging.getLogger(__name__)


class PassageWriter:
    """一条任务一个有限队列。满载时施加背压，停止前写完已确认的车辆。"""
    def __init__(self, archive, config, source, input_id):
        self.archive = archive
        self.source = source
        self.input_id = input_id
        self.config = config
        self.queue = Queue(maxsize=32)
        self.violations = 0
        self.error = None
        self.worker = Thread(target=self._run, name='passage-writer', daemon=True)
        self.worker.start()

    def submit(self, job):
        self.queue.put(job)

    def close(self):
        if self.worker.is_alive():
            self.queue.put(None)
            self.worker.join()

    def _run(self):
        last_cleanup = None
        while True:
            now = datetime.now().astimezone()
            if self.config.autoCleanup and (not last_cleanup or now-last_cleanup >= timedelta(hours=1)):
                last_cleanup = now
                try:
                    self.archive.expire(self.source, self.input_id, now - timedelta(days=self.config.retentionDays))
                except Exception:
                    logger.exception('车辆照片清理失败')
                    self.error = '车辆抓拍清理失败，请检查证据目录'
            try:
                job = self.queue.get(timeout=3600)
            except Empty:
                continue
            if job is None:
                break
            try:
                record = self.archive.write(**job)
                self.violations += int(bool(record['categories']))
                if record['photo_status'] in ('missing', 'failed'):
                    self.error = '已保存通行数据，部分车辆无有效抓拍，请检查跟踪及磁盘空间'
            except Exception:
                logger.exception('通行记录写入失败')
                self.error = '部分车辆通行记录保存失败，请检查证据目录及磁盘空间'


class PassageArchive:
    def __init__(self, store):
        self.store = store
        with store.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS passages (
                id TEXT PRIMARY KEY, source_code TEXT NOT NULL, source_name TEXT,
                input_id TEXT, passed_at TEXT NOT NULL, saved_at TEXT NOT NULL,
                speed_kmh REAL NOT NULL, overspeed INTEGER NOT NULL, direction TEXT NOT NULL,
                photo_status TEXT NOT NULL, metadata_path TEXT UNIQUE, summary TEXT NOT NULL)""")
            db.execute('CREATE INDEX IF NOT EXISTS passages_time ON passages(passed_at, id)')
            db.execute('CREATE INDEX IF NOT EXISTS passages_source ON passages(source_code, passed_at)')
            db.execute('CREATE INDEX IF NOT EXISTS passages_cleanup ON passages(source_code,input_id,saved_at)')

    def index(self, db, record, path):
        p = record['passage']
        summary = {k:record[k] for k in ('id','source_code','source_name','saved_at','photo_status','video_seconds')}
        summary.update(p)
        db.execute("""INSERT OR REPLACE INTO passages
            (id,source_code,source_name,input_id,passed_at,saved_at,speed_kmh,overspeed,direction,
             photo_status,metadata_path,summary) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (record['id'], record['source_code'], record['source_name'], record['input_id'], p['passed_at'],
             record['saved_at'], p['speed_kmh'], int(p['overspeed']), p['direction'], record['photo_status'],
             str(path.relative_to(self.store.root)), json.dumps(summary, ensure_ascii=False)))
        if p['overspeed']:
            self.store.index(db, record, path)

    def rebuild(self, db):
        for path in self.store.root.glob('vehicle_passages/*/*/*/*.json'):
            try:
                record = json.loads(self.store.contained(path).read_text(encoding='utf-8'))
                if record['record_type'] == 'vehicle_passage':
                    if record['photo_status'] == 'saved' and not path.with_suffix('.jpg').is_file():
                        record.update(photo_status='missing', image_path=None)
                    self.index(db, record, path)
            except (OSError, KeyError, TypeError, ValueError):
                continue

    def expire(self, source, input_id, cutoff):
        # 只清理该输入源在本模块生成的同名 JPG，永不按 JSON 中的任意路径删除。
        with self.store.lock, self.store.connect() as db:
            rows = db.execute("""SELECT id,metadata_path FROM passages
                WHERE source_code=? AND input_id IS ? AND photo_status='saved'
                AND julianday(saved_at)<julianday(?)""", (source,input_id,cutoff.isoformat())).fetchall()
            for row in rows:
                path = self.store.contained(row['metadata_path'])
                rel = path.relative_to(self.store.root).parts
                if (len(rel) != 5 or rel[:2] != ('vehicle_passages',source)
                        or rel[3] not in ('normal','overspeed') or not path.stem.endswith('_'+row['id'])):
                    raise ValueError('车辆记录路径不一致')
                record = json.loads(path.read_text(encoding='utf-8'))
                jpg = path.with_suffix('.jpg')
                if (record['id'] != row['id'] or record['record_type'] != 'vehicle_passage'
                        or record['input_id'] != input_id or record['source_code'] != source):
                    raise ValueError('车辆记录来源不一致')
                jpg.unlink(missing_ok=True)
                record.update(image_path=None, photo_status='expired')
                self.store.atomic_json(path, record)
                self.index(db, record, path)

    def write(self, *, context, out, passage, photo, config, media_ms, occurred_at, ocr_roi):
        p = passage
        over = p.overspeed
        ident = uuid4().hex
        requested = config.captureMode == 'all' or (config.captureMode == 'overspeed' and over)
        delay = out.timestamp_ms - photo.timestamp_ms if photo else 0
        position = max(0., media_ms - delay)
        confirmed = datetime.fromisoformat(occurred_at)
        timestamp = {'source':'unrecognized','value':None}
        original = None
        if photo:
            original = cv2.imdecode(np.frombuffer(photo.jpeg, np.uint8), cv2.IMREAD_COLOR)
            if original is not None:
                try:
                    timestamp.update(self.store.ocr.read(original, ocr_roi))
                except Exception:
                    logger.warning('抓拍时间识别失败，改用系统时间')
        overlay = parse_overlay_time(timestamp.get('value') or '')
        if overlay:
            passed_at = overlay + timedelta(milliseconds=delay)
            time_source = 'ocr'
        else:
            passed_at = confirmed
            time_source = 'system'
            if context['source_type'] == 'camera':
                timestamp.update(source='system_fallback',
                    value=(confirmed-timedelta(milliseconds=delay)).isoformat(timespec='seconds'))
        date = passed_at.strftime('%Y-%m-%d')
        group = 'overspeed' if over else 'normal'
        folder = self.store.contained(f"vehicle_passages/{context['source_code']}/{date}/{group}")
        folder.mkdir(parents=True, exist_ok=True)
        name = f"{passed_at:%H-%M-%S}_ID{int(p.target_id)}_{p.speed_kmh:.2f}_{ident}"
        path = folder / (name+'.json')
        jpg = folder / (name+'.jpg')
        delta = round(max(0.,p.speed_kmh-p.limit_kmh),2)
        label = f'区间 {p.speed_kmh:.2f} km/h · 限速 {p.limit_kmh:g}'
        if over:
            label += f' · 超 {delta:.2f} km/h'
        marks = [vehicle(p.target_id,photo.box,photo.score,label,over)] if photo else []
        evidence = out.model_copy(update=dict(annotations=marks,
            alarms=[a for a in out.alarms if a.target_id == p.target_id],
            timestamp_ms=out.timestamp_ms-delay, frame_id=photo.frame_id if photo else out.frame_id,
            media_timestamp_ms=position))
        status = 'missing' if requested else 'disabled'
        if original is not None and requested:
            tmp = jpg.with_suffix('.jpg.tmp')
            try:
                display = VideoDisplaySettings(confidence=False, ids=False,
                    lineWidth=max(2,min(8,original.shape[1]/480)))
                frame = AnnotationRenderer(display).render(original,[evidence])
                ok, encoded = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY,config.imageQuality])
                if not ok:
                    raise ValueError('抓拍编码失败')
                tmp.write_bytes(encoded.tobytes())
                os.replace(tmp,jpg)
                status = 'saved'
            except Exception:
                logger.exception('车辆照片保存失败')
                status = 'failed'
            finally:
                tmp.unlink(missing_ok=True)
        file_input = context['source_type']=='file'
        record = dict(context, schema_version=1, id=ident, record_type='vehicle_passage',
            increment_id=INCREMENT_ID, date=date, saved_at=occurred_at, timestamp=timestamp,
            video_seconds=position/1000 if file_input else None, frame_id=evidence.frame_id,
            tag=f'{p.target_id}-{p.speed_kmh:.2f}kmh', categories=['overspeed'] if over else [],
            output=evidence.model_dump(mode='json'), non_violation_boxes=[],
            photo_status=status, image_format='jpg', image_quality=config.imageQuality,
            image_path=str(jpg.relative_to(self.store.root)) if status=='saved' else None,
            passage=dict(asdict(p), overspeed=over, excess_kmh=delta,
                passed_at=passed_at.strftime('%Y-%m-%dT%H:%M:%S'), time_source=time_source,
                confirmation_seconds=media_ms/1000 if file_input else None))
        with self.store.lock, self.store.connect() as db:
            self.store.atomic_json(path, record)
            self.index(db, record, path)
        return record

    def image(self, ident):
        if not re.fullmatch('[0-9a-f]{32}',ident):
            raise KeyError(ident)
        with self.store.connect() as db:
            row = db.execute("SELECT metadata_path FROM passages WHERE id=? AND photo_status='saved'",
                             (ident,)).fetchone()
        if not row:
            raise KeyError(ident)
        path = self.store.contained(self.store.contained(row[0]).with_suffix('.jpg'))
        if not path.is_file():
            raise FileNotFoundError()
        return path

    @staticmethod
    def filters(source='', start='', end='', status='', direction=''):
        terms, args = [], []
        for column, op, value in [('source_code','=',source),('passed_at','>=',start),
                                  ('passed_at','<=',end),('direction','=',direction)]:
            if value:
                terms.append(f'{column} {op} ?')
                args.append(value)
        if status:
            terms.append('overspeed=?')
            args.append(int(status=='overspeed'))
        return (' WHERE '+' AND '.join(terms) if terms else ''), args

    def query(self, filters, page=1, page_size=30):
        where, args = self.filters(**filters)
        with self.store.connect() as db:
            db.execute('BEGIN')
            sources = [dict(r) for r in db.execute("""SELECT source_code, MAX(source_name) AS source_name
                FROM passages GROUP BY source_code ORDER BY source_code""")]
            totals = dict(db.execute("""SELECT COUNT(*) AS total, COALESCE(SUM(overspeed),0) AS overspeed,
                ROUND(AVG(speed_kmh),2) AS average, MAX(speed_kmh) AS maximum FROM passages"""+where,args).fetchone())
            total = totals['total']
            totals.update(normal=total-totals['overspeed'], rate=round(100*totals['overspeed']/total,2) if total else 0)
            items = [json.loads(r[0]) for r in db.execute('SELECT summary FROM passages'+where+
                ' ORDER BY passed_at DESC,saved_at DESC,id DESC LIMIT ? OFFSET ?', [*args,page_size,(page-1)*page_size])]
        return dict(items=items,totals=totals,sources=sources,page=page,page_size=page_size)

    def rows(self, filters):
        where, args = self.filters(**filters)
        with self.store.connect() as db:
            for row in db.execute('SELECT summary FROM passages'+where+' ORDER BY passed_at DESC,saved_at DESC,id DESC',args):
                yield json.loads(row[0])
