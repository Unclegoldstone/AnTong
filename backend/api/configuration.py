import sqlite3
from pathlib import Path
from uuid import uuid4
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, ConfigDict, field_validator, model_validator
from common.schemas import Settings
from runtime.manager import manager
from runtime.violation_store import ViolationStore

router = APIRouter(prefix='/api/v1/configuration', tags=['全局设置与输入源'])


class GlobalSettings(BaseModel):
    evidence_directory: str = Field(min_length=1, max_length=2048)
    dataset_directory: str | None = Field(default=None, min_length=1, max_length=2048)


class InputConfiguration(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=120)
    kind: str
    location: str = ''
    online: bool = True
    contentId: str | None = None
    streamUrl: str | None = None
    deviceId: str | None = None
    recordingCode: str | None = None
    recordViolations: bool = True
    collectTrainingData: bool = Field(default=False, strict=True)
    roi: tuple[float, float, float, float] | None = None
    ocrRoi: tuple[float, float, float, float] | None = None
    loop: bool = False
    incrementIds: list[str] = Field(default_factory=list)
    taskDraft: Settings
    algorithmDrafts: dict[str, Settings] = Field(default_factory=dict)
    display: dict = Field(default_factory=dict)
    uploadedVideo: dict | None = None

    @field_validator('kind')
    @classmethod
    def validate_kind(cls, value):
        if value not in {'file', 'camera'}:
            raise ValueError('输入源类型无效')
        return value

    @field_validator('streamUrl')
    @classmethod
    def validate_url(cls, value):
        if value:
            from urllib.parse import urlsplit
            parts = urlsplit(value)
            if parts.scheme not in {'rtsp', 'http', 'https'} or not parts.hostname:
                raise ValueError('视频流地址无效')
            _ = parts.port
        return value


class InputsConfiguration(BaseModel):
    inputs: list[InputConfiguration] = Field(max_length=100)

    @model_validator(mode='after')
    def unique_ids(self):
        ids = [s.id for s in self.inputs]
        codes = [s.recordingCode for s in self.inputs if s.recordingCode]
        if len(ids) != len(set(ids)) or len(codes) != len(set(codes)):
            raise ValueError('输入源ID和源编号不可重复')
        return self


@router.get('/settings')
def settings():
    with manager.lock:
        return {'evidence_directory': str(manager.evidence.root), 'dataset_directory': str(manager.dataset_root)}


def _check_writable(path):
    path.mkdir(parents=True, exist_ok=True)
    probe = path / ('.antong-write-test-' + uuid4().hex)
    with probe.open('xb') as file:
        file.write(b'ok')
    probe.unlink()


@router.put('/settings')
def save_settings(value: GlobalSettings):
    with manager.lock:
        if any(task.status == 'running' for task in manager.tasks.values()):
            raise HTTPException(409, '请先停止所有分析任务，再修改保存目录')
        try:
            path = Path(value.evidence_directory.strip()).expanduser()
            dataset = (Path(value.dataset_directory.strip()).expanduser()
                       if value.dataset_directory is not None else manager.dataset_root)
            if not path.is_absolute() or not dataset.is_absolute():
                raise HTTPException(400, '请填写后端主机上的绝对路径')
            path, dataset = path.resolve(), dataset.resolve()
            if dataset == path:
                raise HTTPException(400, '请为训练数据和违规记录选择不同目录')
            _check_writable(path)
            if value.dataset_directory is not None:
                _check_writable(dataset)
            replacement = manager.evidence if path == manager.evidence.root else ViolationStore(path, manager.evidence.ocr)
            manager.configuration.write('settings.json', {
                'evidence_directory': str(replacement.root), 'dataset_directory': str(dataset)})
            manager.evidence = replacement
            manager.dataset_root = dataset
        except (OSError, ValueError, RuntimeError, sqlite3.Error):
            raise HTTPException(400, '保存失败，请检查目录路径及后端进程的读写权限')
    return settings()


@router.get('/inputs')
def inputs():
    return manager.configuration.read('input_sources.json', {'version': 1, 'inputs': []})


@router.put('/inputs')
def save_inputs(value: InputsConfiguration):
    try:
        manager.configuration.write('input_sources.json', value.model_dump(mode='json'))
    except OSError:
        raise HTTPException(500, '输入源保存失败，请检查配置目录权限')
    return {'ok': True}
