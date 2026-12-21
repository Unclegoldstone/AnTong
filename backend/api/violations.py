import sqlite3
from typing import Literal

import cv2
import numpy as np
from fastapi import APIRouter, HTTPException, Query, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from runtime.manager import manager
from runtime.violation_store import ReviewConflict, crop_bounds

router = APIRouter(prefix='/api/v1/violations', tags=['违规记录'])


ReviewMove = Literal['next_pending', 'previous_reviewed']


@router.get('')
def records(source: str='', date: str='', increment: str='', category: str='',
            page: int=Query(default=1,ge=1), page_size: int=Query(default=30,ge=1,le=100),
            pending_only: bool=False, anchor_id: str='', move: ReviewMove | None=None):
    if bool(anchor_id) != bool(move):
        raise HTTPException(422, '切换记录时请同时指定当前记录和方向')
    return manager.evidence.query(source,date,increment,category,page,page_size,pending_only=pending_only,
                                  anchor_id=anchor_id, move=move)


@router.get('/options')
def options():
    return manager.evidence.options()


@router.get('/inspections')
def inspections(source: str='', date: str='', task_id: str='',
                page: int=Query(default=1,ge=1), page_size: int=Query(default=30,ge=1,le=100)):
    """增量 1 着装检测记录。日期按任务本地采集日筛选，汇总覆盖符合条件的全部页。"""
    return manager.evidence.inspections(source,date,task_id,page,page_size)


@router.get('/inspections/neighbor')
def inspection_neighbor(anchor_id: str, move: ReviewMove, source: str='', date: str='', task_id: str=''):
    return manager.evidence.inspection_neighbor(anchor_id, move, source, date, task_id)


def load(record_id):
    try:
        return manager.evidence.get(record_id)
    except (KeyError, FileNotFoundError, ValueError):
        raise HTTPException(404,'违规记录不存在')


@router.get('/{record_id}')
def detail(record_id: str):
    return load(record_id)[0]


def _image_path(relative, suffixes=('.jpg', '.jpeg', '.png')):
    if not relative:
        raise HTTPException(404, '证据图片不存在')
    try:
        path = manager.evidence.contained(relative)
    except (TypeError, ValueError, OSError):
        raise HTTPException(404, '证据图片不存在')
    if path.suffix.lower() not in suffixes or not path.is_file():
        raise HTTPException(404, '证据图片不存在')
    return path


def _image_file(path):
    mime = 'image/png' if path.suffix.lower() == '.png' else 'image/jpeg'
    return FileResponse(path, media_type=mime, filename=path.name, content_disposition_type='inline')


@router.get('/{record_id}/image')
def image(record_id: str):
    record, _ = load(record_id)
    return _image_file(_image_path(record.get('image_path')))


@router.get('/{record_id}/metadata')
def metadata(record_id: str):
    record, _ = load(record_id)
    # 导出同时保留系统初筛结果和逐人复核结论。
    return JSONResponse(record, headers={'Content-Disposition':f'attachment; filename="{record_id}.json"'})


@router.get('/{record_id}/overview')
def overview(record_id: str):
    record, _ = load(record_id)
    return _image_file(_image_path(record.get('overview_path'), ('.jpg',)))


class PersonReview(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    labels: list[Literal['no_helmet', 'no_vest', 'compliant']] = Field(min_length=1, max_length=2)
    revision: int = Field(ge=0)


@router.put('/{record_id}/people/{index}/review')
def review_person(record_id: str, index: int, review: PersonReview):
    try:
        return manager.evidence.review_person(record_id, index, review.labels, review.revision)
    except (KeyError, FileNotFoundError):
        raise HTTPException(404, '着装复核对象不存在')
    except ReviewConflict as exc:
        raise HTTPException(409, str(exc))
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    except (sqlite3.Error, OSError):
        raise HTTPException(503, '复核结果保存失败，请刷新后重试')


@router.get('/{record_id}/people/{index}')
def person_image(record_id: str, index: int):
    """按违规框顺序取图；没有单独裁图的原始记录按需从同一帧裁剪。"""
    record, _ = load(record_id)
    boxes = record['output']['annotations']
    if not 0 <= index < len(boxes):
        raise HTTPException(404, '人员裁剪图不存在')
    box = boxes[index]
    stored = next((img for img in record.get('person_images', []) if img.get('annotation_id') == box['id']), None)
    if stored:
        try:
            return _image_file(_image_path(stored.get('image_path'), ('.jpg',)))
        except HTTPException:
            pass  # 已有裁图丢失时仍能从原图查看该违规对象。
    path = _image_path(record.get('image_path'))
    try:
        frame = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
        if frame is None:
            raise ValueError('原图解码失败')
        left, top, right, bottom = crop_bounds(box['coordinates'], frame.shape)
        ok, jpeg = cv2.imencode('.jpg', frame[top:bottom, left:right], [cv2.IMWRITE_JPEG_QUALITY, 95])
        if not ok:
            raise ValueError('裁图编码失败')
    except (KeyError, TypeError, ValueError, OverflowError, OSError, cv2.error):
        raise HTTPException(404, '人员裁剪图不存在')
    return Response(jpeg.tobytes(), media_type='image/jpeg')
