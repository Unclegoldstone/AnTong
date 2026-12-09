from typing import Literal
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from runtime.manager import manager

router = APIRouter(prefix='/api/v1/violations', tags=['违规记录与审阅'])


class ReviewRequest(BaseModel):
    status: Literal['pending','confirmed','false_positive']
    note: str = Field(default='', max_length=2000)
    revision: int = Field(ge=0)


@router.get('')
def records(source: str='', date: str='', increment: str='', status: str='', category: str='',
            page: int=Query(default=1,ge=1), page_size: int=Query(default=30,ge=1,le=100)):
    return manager.evidence.query(source,date,increment,status,category,page,page_size)


@router.get('/options')
def options():
    return manager.evidence.options()


def load(record_id):
    try:
        return manager.evidence.get(record_id)
    except (KeyError, FileNotFoundError, ValueError):
        raise HTTPException(404,'违规记录不存在')


@router.get('/{record_id}')
def detail(record_id: str):
    return load(record_id)[0]


@router.get('/{record_id}/image')
def image(record_id: str):
    record,_ = load(record_id)
    path = manager.evidence.contained(record['image_path'])
    if not path.is_file(): raise HTTPException(404,'原图不存在')
    return FileResponse(path, media_type={'.jpg':'image/jpeg','.jpeg':'image/jpeg','.png':'image/png'}.get(path.suffix.lower(),'application/octet-stream'), filename=path.name, content_disposition_type='inline')


@router.get('/{record_id}/metadata')
def metadata(record_id: str):
    _,path = load(record_id)
    return FileResponse(path, media_type='application/json', filename=path.name)


@router.post('/{record_id}/review')
def review(record_id: str, request: ReviewRequest):
    try:
        return manager.evidence.review(record_id,request.status,request.note,request.revision)
    except (KeyError, FileNotFoundError):
        raise HTTPException(404,'违规记录不存在')
    except RuntimeError as exc:
        raise HTTPException(409,str(exc))
