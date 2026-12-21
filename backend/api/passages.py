"""通行记录与违规记录共用照片，查询和导出使用相同的过滤条件。"""
import csv
from datetime import datetime
from io import StringIO
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from runtime.manager import manager

router = APIRouter(prefix='/api/v1/vehicle-passages', tags=['车辆通行记录'])


def filters(source: str='', start: datetime | Literal[""]="", end: datetime | Literal[""]="",
            status: Literal['','normal','overspeed']='',
            direction: Literal['','near_to_far','far_to_near']=''):
    if any(v and v.tzinfo for v in (start,end)):
        raise HTTPException(422, '请使用现场本地时间')
    if start and end and start > end:
        raise HTTPException(422, '开始时间不能晚于结束时间')
    return dict(source=source, start=start.isoformat(timespec='seconds') if start else '',
                end=end.isoformat(timespec='seconds') if end else '', status=status, direction=direction)


@router.get('')
def records(query=Depends(filters), page: int=Query(default=1,ge=1),
            page_size: int=Query(default=30,ge=1,le=100)):
    return manager.evidence.passages.query(query,page,page_size)


def csv_rows(archive, query):
    buf = StringIO()
    writer = csv.writer(buf)
    writer.writerow(['记录 UUID','源编号','输入源','通行时间','时间来源','视频确认位置(秒)','记录号','方向',
                     '距离(m)','用时(s)','区间速度(km/h)','限速(km/h)','超出(km/h)','状态','抓拍','入口抓拍时间','入口视频位置(秒)','出口抓拍时间','出口视频位置(秒)'])
    yield '\ufeff' + buf.getvalue()
    for row in archive.rows(query):
        buf.seek(0)
        buf.truncate()
        photos = row.get('photos', {})
        entry, exit_photo = photos.get('entry', {}), photos.get('exit', {})
        status = {'saved':'已保存','disabled':'未开启','expired':'已清理','failed':'失败','missing':'无有效帧'}
        description = status[row['photo_status']]
        if photos:
            description = f"入口{status[entry['status']]} / 出口{status[exit_photo['status']]}"
        values = [row['id'], row['source_code'], row['source_name'], row['passed_at'].replace('T',' '),
                  '画面' if row['time_source']=='ocr' else '系统', row['confirmation_seconds'],
                  row['record_no'], '近端到远端' if row['direction']=='near_to_far' else '远端到近端',
                  round(row['distance_m'],3), round(row['elapsed_s'],4), row['speed_kmh'], row['limit_kmh'],
                  row['excess_kmh'], '超速' if row['overspeed'] else '正常',
                  description, (entry.get('timestamp') or {}).get('value'), entry.get('video_seconds'),
                  (exit_photo.get('timestamp') or {}).get('value'), exit_photo.get('video_seconds')]
        writer.writerow(["'"+v if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@')) else v for v in values])
        yield buf.getvalue()


@router.get('/export.csv')
def export(query=Depends(filters)):
    return StreamingResponse(csv_rows(manager.evidence.passages,query), media_type='text/csv',
        headers={'Content-Disposition':'attachment; filename="vehicle-passages.csv"'})


@router.get('/{record_id}/image')
def photo(record_id: str, download: bool=False, gate: Literal["entry", "exit"] | None=None):
    try:
        path = manager.evidence.passages.image(record_id, gate)
    except (KeyError,ValueError,FileNotFoundError):
        raise HTTPException(404,'照片未保存或已清理')
    return FileResponse(path, media_type='image/jpeg', filename=path.name,
                        content_disposition_type='attachment' if download else 'inline')
