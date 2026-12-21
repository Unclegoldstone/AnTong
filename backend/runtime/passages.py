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
                if any(item['status'] in ('missing', 'failed') for item in record['photos'].values()):
                    self.error = '已保存通行数据，部分车辆无有效抓拍，请检查跟踪及磁盘空间'
            except Exception:
                logger.exception('通行记录写入失败')
                self.error = '部分车辆通行记录保存失败，请检查证据目录及磁盘空间'


class PassageArchive:
    def __init__(self, store):
        self.store = store
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute("""CREATE TABLE IF NOT EXISTS passages (
                id TEXT PRIMARY KEY, source_code TEXT NOT NULL, source_name TEXT,
                input_id TEXT, passed_at TEXT NOT NULL, saved_at TEXT NOT NULL,
                speed_kmh REAL NOT NULL, overspeed INTEGER NOT NULL, direction TEXT NOT NULL,
                photo_status TEXT NOT NULL, metadata_path TEXT UNIQUE, summary TEXT NOT NULL)""")
            if 'record_no' not in {col['name'] for col in db.execute('PRAGMA table_info(passages)')}:
                db.execute('ALTER TABLE passages ADD COLUMN record_no INTEGER')
            db.execute('CREATE UNIQUE INDEX IF NOT EXISTS passage_number ON passages(record_no)')
            self._number_legacy(db)
            db.execute('CREATE INDEX IF NOT EXISTS passages_time ON passages(passed_at, id)')
            db.execute('CREATE INDEX IF NOT EXISTS passages_source ON passages(source_code, passed_at)')
            db.execute('CREATE INDEX IF NOT EXISTS passages_cleanup ON passages(source_code,input_id,saved_at)')

    @staticmethod
    def _number_legacy(db):
        # 重建时先恢复新 JSON 中的编号，再按保存时间给旧记录补号，不改写原始证据。
        number = 0
        rows = db.execute("""SELECT id FROM passages WHERE record_no IS NULL
                             ORDER BY saved_at,id""").fetchall()
        for row in rows:
            number += 1
            while db.execute('SELECT 1 FROM passages WHERE record_no=?', (number,)).fetchone():
                number += 1
            db.execute('UPDATE passages SET record_no=? WHERE id=?', (number,row['id']))

    def index(self, db, record, path):
        p = record['passage']
        summary = {k:record[k] for k in ('id','source_code','source_name','saved_at','photo_status','video_seconds')}
        summary.update(p)
        number = p.get('record_no')
        if number is not None:
            # 合并多个目录时，重号的归档需要另行补号。
            if type(number) is not int or not 0 < number < 2**63 or db.execute(
                    'SELECT 1 FROM passages WHERE record_no=? AND id<>?', (number,record['id'])).fetchone():
                number = None
        if 'photos' in record:
            summary['photos'] = {gate: {key: item.get(key) for key in
                ('status', 'timestamp_ms', 'video_seconds', 'frame_id', 'timestamp')}
                for gate, item in record['photos'].items()}
        db.execute("""INSERT INTO passages
            (id,source_code,source_name,input_id,passed_at,saved_at,speed_kmh,overspeed,direction,
             photo_status,metadata_path,summary,record_no) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET
                source_code=excluded.source_code,source_name=excluded.source_name,input_id=excluded.input_id,
                passed_at=excluded.passed_at,saved_at=excluded.saved_at,speed_kmh=excluded.speed_kmh,
                overspeed=excluded.overspeed,direction=excluded.direction,photo_status=excluded.photo_status,
                metadata_path=excluded.metadata_path,summary=excluded.summary,
                record_no=COALESCE(passages.record_no,excluded.record_no)""",
            (record['id'], record['source_code'], record['source_name'], record['input_id'], p['passed_at'],
             record['saved_at'], p['speed_kmh'], int(p['overspeed']), p['direction'], record['photo_status'],
             str(path.relative_to(self.store.root)), json.dumps(summary, ensure_ascii=False), number))
        if p['overspeed']:
            self.store.index(db, record, path)

    def rebuild(self, db):
        db.execute('BEGIN IMMEDIATE')
        for path in self.store.root.glob('vehicle_passages/*/*/*/*.json'):
            try:
                record = json.loads(self.store.contained(path).read_text(encoding='utf-8'))
                if record['record_type'] == 'vehicle_passage':
                    if 'photos' in record:
                        self._sync_photos(record,path)
                    elif record['photo_status'] == 'saved' and not path.with_suffix('.jpg').is_file():
                        record.update(photo_status='missing', image_path=None)
                    self.index(db, record, path)
            except (OSError, KeyError, TypeError, ValueError):
                continue
        self._number_legacy(db)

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
                if (record['id'] != row['id'] or record['record_type'] != 'vehicle_passage'
                        or record['input_id'] != input_id or record['source_code'] != source):
                    raise ValueError('车辆记录来源不一致')
                if 'photos' in record:
                    for gate in ('entry','exit'):
                        self._path(path,gate).unlink(missing_ok=True)
                        record['photos'][gate].update(status='expired',image_path=None)
                else:
                    path.with_suffix('.jpg').unlink(missing_ok=True)
                record.update(image_path=None, photo_status='expired')
                self.store.atomic_json(path, record)
                self.index(db, record, path)

    @staticmethod
    def _path(path, gate):
        return path.with_name(f'{path.stem}_{gate}.jpg')

    def _sync_photos(self, record, path):
        """更新两张照片的状态及旧版单图接口使用的封面。"""
        photos = record['photos']
        cover = None
        for gate in ('entry', 'exit'):
            item = photos[gate]
            jpg = self._path(path, gate)
            if item['status'] == 'saved' and not jpg.is_file():
                item.update(status='missing', image_path=None)
            if item['status'] == 'saved' and cover is None:
                cover = item
        if cover:
            record.update(photo_status='saved', image_path=cover['image_path'],
                          timestamp=cover['timestamp'], video_seconds=cover['video_seconds'],
                          frame_id=cover['frame_id'])
            record['output'].update(annotations=[cover['annotation']], frame_id=cover['frame_id'],
                                    timestamp_ms=cover['timestamp_ms'], media_timestamp_ms=cover['media_ms'])
        else:
            statuses = {item['status'] for item in photos.values()}
            record.update(image_path=None, photo_status=next(
                key for key in ('expired','disabled','failed','missing') if key in statuses))

    def _save_gate(self, path, gate, photo, original, out, passage, label, timing, quality):
        name = '入口' if gate == 'entry' else '出口'
        mark = vehicle(passage.target_id, photo.box, photo.score, f'{name} · {label}', passage.overspeed)
        jpg = self._path(path, gate)
        tmp = jpg.with_suffix('.jpg.tmp')
        item = dict(timing, frame_id=photo.frame_id, timestamp_ms=photo.timestamp_ms,
                    annotation=mark.model_dump(mode='json'), image_path=None, status='failed')
        try:
            display = VideoDisplaySettings(confidence=False, ids=False,
                lineWidth=max(2,min(8,original.shape[1]/480)))
            evidence = out.model_copy(update={'annotations':[mark]})
            frame = AnnotationRenderer(display).render(original,[evidence])
            ok, encoded = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY,quality])
            if not ok:
                raise ValueError('抓拍编码失败')
            tmp.write_bytes(encoded.tobytes())
            os.replace(tmp,jpg)
            item.update(status='saved', image_path=str(jpg.relative_to(self.store.root)))
        except Exception:
            logger.exception('车辆%s照片保存失败', name)
        finally:
            tmp.unlink(missing_ok=True)
        return item

    def write(self, *, context, out, passage, photos, config, media_ms, occurred_at, ocr_roi):
        p = passage
        over = p.overspeed
        ident = uuid4().hex
        requested = config.captureMode == 'all' or (config.captureMode == 'overspeed' and over)
        confirmed = datetime.fromisoformat(occurred_at)
        file_input = context['source_type']=='file'
        passed_at, time_source = confirmed, 'system'
        shots, decoded = {}, {}
        for gate in ('entry', 'exit'):
            photo = photos.get(gate)
            shots[gate] = dict(status='missing' if requested else 'disabled', image_path=None)
            if not requested or not photo:
                continue
            delay = out.timestamp_ms - photo.timestamp_ms
            position = max(0., media_ms - delay)
            timestamp = {'source':'unrecognized','value':None}
            try:
                original = cv2.imdecode(np.frombuffer(photo.jpeg, np.uint8), cv2.IMREAD_COLOR)
                if original is None:
                    raise ValueError('抓拍解码失败')
            except (ValueError, cv2.error):
                shots[gate]['status'] = 'failed'
                continue
            try:
                timestamp.update(self.store.ocr.read(original, ocr_roi))
            except Exception:
                logger.warning('抓拍时间识别失败，改用系统时间')
            overlay = parse_overlay_time(timestamp.get('value') or '')
            if overlay:
                # 优先用出口图上的时钟推算确认时间，保留每张照片自己的时间。
                passed_at = overlay + timedelta(milliseconds=delay)
                time_source = 'ocr'
            elif not file_input:
                timestamp.update(source='system_fallback',
                    value=(confirmed-timedelta(milliseconds=delay)).isoformat(timespec='milliseconds'))
            decoded[gate] = (original,dict(timestamp=timestamp, media_ms=position,
                                           video_seconds=position/1000 if file_input else None))

        date = passed_at.strftime('%Y-%m-%d')
        group = 'overspeed' if over else 'normal'
        folder = self.store.contained(f"vehicle_passages/{context['source_code']}/{date}/{group}")
        folder.mkdir(parents=True, exist_ok=True)
        name = f"{passed_at:%H-%M-%S}_{p.speed_kmh:.2f}_{ident}"
        path = folder / (name+'.json')
        delta = round(max(0.,p.speed_kmh-p.limit_kmh),2)
        label = f'区间 {p.speed_kmh:.2f} km/h · 限速 {p.limit_kmh:g}'
        if over:
            label += f' · 超 {delta:.2f} km/h'
        for gate, (original,timing) in decoded.items():
            shots[gate] = self._save_gate(path,gate,photos[gate],original,out,p,label,timing,config.imageQuality)
        evidence = out.model_copy(update=dict(annotations=[], media_timestamp_ms=media_ms,
            alarms=[a for a in out.alarms if a.target_id == p.target_id]))
        record = dict(context, schema_version=2, id=ident, record_type='vehicle_passage',
            increment_id=INCREMENT_ID, date=date, saved_at=occurred_at,
            timestamp={'source':'system_fallback','value':occurred_at} if not file_input else {'source':'unrecognized','value':None},
            video_seconds=media_ms/1000 if file_input else None, frame_id=out.frame_id,
            categories=['overspeed'] if over else [],
            output=evidence.model_dump(mode='json'), non_violation_boxes=[],
            photos=shots, image_format='jpg', image_quality=config.imageQuality,
            passage=dict(asdict(p), overspeed=over, excess_kmh=delta,
                passed_at=passed_at.strftime('%Y-%m-%dT%H:%M:%S'), time_source=time_source,
                confirmation_seconds=media_ms/1000 if file_input else None))
        with self.store.lock, self.store.connect() as db:
            # 同一目录可能由多个摄像头和存储实例共享，先取得写锁再分配。
            db.execute('BEGIN IMMEDIATE')
            number = db.execute('SELECT COALESCE(MAX(record_no),0)+1 FROM passages').fetchone()[0]
            record['passage']['record_no'] = number
            record['tag'] = f'{number}-{p.speed_kmh:.2f}kmh'
            self._sync_photos(record,path)
            self.store.atomic_json(path, record)
            self.index(db, record, path)
        return record

    def image(self, ident, gate=None):
        if not re.fullmatch('[0-9a-f]{32}',ident) or gate not in (None,'entry','exit'):
            raise KeyError(ident)
        with self.store.connect() as db:
            row = db.execute("SELECT metadata_path,summary FROM passages WHERE id=? AND photo_status='saved'",
                             (ident,)).fetchone()
        if not row:
            raise KeyError(ident)
        path = self.store.contained(row[0])
        photos = json.loads(row['summary']).get('photos')
        if photos:
            for side in ((gate,) if gate else ('entry','exit')):
                jpg = self.store.contained(self._path(path,side))
                if photos[side]['status']=='saved' and jpg.is_file():
                    return jpg
        elif gate is None:
            jpg = self.store.contained(path.with_suffix('.jpg'))
            if jpg.is_file():
                return jpg
        raise FileNotFoundError()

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

    @staticmethod
    def _row(row):
        item = json.loads(row['summary'])
        item['record_no'] = row['record_no']
        item.pop('target_id', None)
        return item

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
            items = [self._row(r) for r in db.execute('SELECT record_no,summary FROM passages'+where+
                ' ORDER BY passed_at DESC,record_no DESC LIMIT ? OFFSET ?', [*args,page_size,(page-1)*page_size])]
        return dict(items=items,totals=totals,sources=sources,page=page,page_size=page_size)

    def rows(self, filters):
        where, args = self.filters(**filters)
        with self.store.connect() as db:
            for row in db.execute('SELECT record_no,summary FROM passages'+where+
                                  ' ORDER BY passed_at DESC,record_no DESC',args):
                yield self._row(row)
