from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from common.schemas import SpeakerSettings
from runtime.speakers import SpeakerError, speakers

router = APIRouter(prefix='/api/v1/speakers', tags=['speakers'])


class SpeakerTestRequest(BaseModel):
    speaker: SpeakerSettings
    text: str = Field(default='喇叭测试，请注意施工安全。', min_length=1, max_length=300)


@router.get('')
def catalog():
    try:
        return speakers.catalog()
    except (SpeakerError, OSError) as exc:
        raise HTTPException(503, str(exc)) from exc


@router.post('/test')
def test_speaker(request: SpeakerTestRequest):
    if not request.speaker.enabled or not request.text.strip():
        raise HTTPException(400, '请选择扬声器并输入试播内容。')
    try:
        speakers.validate(request.speaker)
        return speakers.submit(request.speaker, request.text)
    except (SpeakerError, OSError) as exc:
        raise HTTPException(503, str(exc)) from exc


@router.get('/jobs/{job_id}')
def status(job_id: str):
    try:
        return speakers.get(job_id)
    except KeyError:
        raise HTTPException(404, '播报任务不存在或已清理。')


@router.get('/tasks/{task_id}')
def task_speaker(task_id: str):
    from runtime.manager import manager
    try:
        return manager.get(task_id).speaker_snapshot()
    except KeyError:
        raise HTTPException(404, '分析任务不存在。')
