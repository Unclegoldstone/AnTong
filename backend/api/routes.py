import asyncio
import json
import time
from importlib.util import find_spec
from pathlib import Path
from uuid import uuid4

import cv2
from fastapi import APIRouter, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from common.config import DATA, INCREMENT, ORIGINS, UPLOAD_LIMIT
from common.schemas import TaskRequest, VideoExportRequest
from runtime.manager import manager

from runtime.video_export import VideoExporter

router = APIRouter()
exporter = VideoExporter(manager)


@router.get("/health")
def health():
    return {"ok": True, "mode": "real_inference", "increment": "increment_001_ppe", "version": "1.2.0", "tracking": "inspection_window", "ppe_mode": "periodic_inspection"}


@router.get("/api/v1/cameras")
def cameras():
    # 不将示例设备伪装成已发现摄像头。
    path = DATA / "cameras.json"
    configured = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    return [{"id": c["id"], "name": c.get("name", c["id"]),
             "kind": "camera", "location": c.get("location", "网络摄像头"),
             "online": c.get("online", True)} for c in configured]


@router.get("/api/v1/increments")
def increments():
    return manager.registry.catalog()


def probe(path):
    cap = cv2.VideoCapture(str(path))
    try:
        if not cap.isOpened():
            raise ValueError("无法打开视频，请使用有效的视频文件")
        ok, _ = cap.read()
        if not ok:
            raise ValueError("视频不包含可解码帧")
        fps = cap.get(cv2.CAP_PROP_FPS)
        if not (0 < fps <= 1000):
            fps = 25.
        frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if frames <= 0:
            raise ValueError("无法取得完整录像帧数，不支持将直播流作为本地录像上传")
        return {"fps": fps, "frames": frames, "duration_s": frames / fps,
                "width": int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), "height": int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))}
    finally:
        cap.release()


@router.post("/api/v1/videos")
async def upload(file: UploadFile):
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in {".mp4", ".avi", ".mkv", ".mov", ".webm", ".m4v", ".ogv", ".ogg"}:
        raise HTTPException(400, "不支持的视频扩展名")
    source_id = uuid4().hex
    folder = DATA / "videos" / source_id
    folder.mkdir(parents=True)
    path = folder / ("source" + suffix)
    total = 0
    try:
        with path.open("wb") as output:
            while chunk := await file.read(1024 * 1024):
                total += len(chunk)
                if total > UPLOAD_LIMIT:
                    raise HTTPException(413, "视频超过 1 GiB 限制")
                await asyncio.to_thread(output.write, chunk)
        metadata = await asyncio.to_thread(probe, path)
        metadata.update(name=file.filename, stored_name=path.name, size=total)
        (folder / "metadata.json").write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
        return {"id": source_id, **metadata}
    except Exception as exc:
        path.unlink(missing_ok=True)
        folder.rmdir()
        if isinstance(exc, HTTPException):
            raise
        raise HTTPException(400, str(exc)) from exc
    finally:
        await file.close()


@router.post("/api/v1/tasks")
def create_task(request: TaskRequest):
    try:
        task = manager.start(manager.create(request))
        return {"id": task.id, "stream_url": f"/api/v1/tasks/{task.id}/stream",
                "background": task.background, "task": task.snapshot()}
    except (KeyError, FileNotFoundError):
        raise HTTPException(404, "上传的视频不存在")
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.get('/api/v1/tasks')
def list_tasks(active_only: bool = True):
    return {'items': manager.list_tasks(active_only)}


def get_task(task_id):
    try:
        return manager.get(task_id)
    except KeyError:
        raise HTTPException(404, "任务不存在")


@router.get("/api/v1/tasks/{task_id}/result")
def result(task_id: str):
    return get_task(task_id).snapshot()


@router.get('/api/v1/tasks/{task_id}/alarms')
def alarm_history(task_id: str):
    task = get_task(task_id)
    path = manager.data / 'results' / task.id / 'alarms.jsonl'
    # The writer closes/flushed its batch while holding task.lock. Capture a
    # complete prefix, then release the lock before sending anything slowly.
    with task.lock:
        try:
            length = path.stat().st_size
        except FileNotFoundError:
            raise HTTPException(404, '当前任务尚无告警历史')
        if not length:
            raise HTTPException(404, '当前任务尚无告警历史')

    def chunks():
        with path.open('rb') as source:
            remaining = length
            while remaining:
                block = source.read(min(65536, remaining))
                if not block:
                    break
                remaining -= len(block)
                yield block

    return StreamingResponse(chunks(), media_type='application/x-ndjson', headers={
        'Content-Disposition': f'attachment; filename="{task.id}-alarms.jsonl"',
        'Content-Length': str(length),
    })


@router.post("/api/v1/tasks/{task_id}/stop")
def stop(task_id: str):
    task = get_task(task_id)
    snapshot = manager.stop_task(task)
    return {"ok": True, **snapshot}


async def observe_background(websocket, task):
    """A subscription has at most one frame in flight; producers never wait."""
    await websocket.accept()
    sent_serial = -1
    sent_frame = None
    sent_inspection = None
    in_flight = False
    try:
        initial = task.snapshot()
        sent_attempts = (initial['reconnect_attempt'], initial['task_retry_attempt'])
        await websocket.send_json({'type': 'task', 'task': initial})
        while True:
            with task.lock:
                serial = task.packet_serial
                packet = task.latest_packet
                status = task.status
                inspection = task.latest_inspection
                # Even a paused viewer must see connection loss and recovery.
                attempts = (task.reconnect_attempt, task.task_retry_attempt)
                # A recovered last video frame may already have reached EOF.
                retry_changed = attempts != sent_attempts and (status == 'running' or packet is not None)
                if retry_changed:
                    sent_attempts = attempts
                    snapshot = task.snapshot()
            if retry_changed:
                await websocket.send_json({'type': 'task', 'task': snapshot})
            if not in_flight and packet is not None and serial != sent_serial:
                if inspection and sent_inspection != inspection['output']['frame_id']:
                    # 重连或慢客户端仅补发一次对应的画面，保持当前播放帧不变。
                    sent_inspection = inspection['output']['frame_id']
                    if packet['frame_id'] != sent_inspection:
                        packet = {**packet, 'inspection_snapshot': inspection}
                await websocket.send_json(packet)
                sent_serial = serial
                sent_frame = (packet['frame_id'], packet.get('seek_seq', 0))
                in_flight = True
            if status != 'running':
                await websocket.send_json({'type': 'error' if status == 'error' else 'complete', **task.snapshot()})
                break
            try:
                control = await asyncio.wait_for(websocket.receive_json(), timeout=.04)
            except asyncio.TimeoutError:
                continue
            kind = control.get('type')
            if kind == 'ack':
                if sent_frame == (control.get('frame_id'), control.get('seek_seq', 0)):
                    in_flight = False
            elif kind == 'stop':
                await asyncio.to_thread(manager.stop_task, task)
            elif kind == 'seek':
                if type(control.get('paused', False)) is not bool:
                    raise ValueError('暂停状态无效')
                response = await asyncio.to_thread(manager.seek, task, control.get('position_ms'),
                                                  control.get('seek_seq'), control.get('paused', False))
                response['paused'] = task.paused
                await websocket.send_json(response)
                in_flight = False
                sent_serial = -1
            elif kind in {'pause', 'resume'}:
                snapshot = await asyncio.to_thread(manager.set_paused, task, kind == 'pause')
                await websocket.send_json({'type': 'task', 'task': snapshot})
                if kind == 'resume':
                    in_flight = False
            else:
                raise ValueError('视频控制指令无效')
    except WebSocketDisconnect:
        pass
    except Exception:
        # A failed viewer/control message never owns the producer lifecycle.
        try:
            await websocket.send_json({'type': 'viewer_error', 'error': '结果连接异常，请重新连接；后台任务继续运行'})
        except Exception:
            pass
    finally:
        try:
            await websocket.close()
        except Exception:
            pass


async def process_local_frame(websocket, task, message):
    """Retry valid browser frames only while the owning browser stays connected."""
    while not task.stop.is_set():
        retrying = bool(task.task_retry_attempt)
        packet = await asyncio.to_thread(manager.camera_frame, task, message)
        if task.stop.is_set():
            break
        if retrying or task.task_retry_attempt:
            await websocket.send_json({'type': 'task', 'task': task.snapshot()})
        if packet is not None or not task.task_retry_attempt:
            return packet
        # There is only one browser frame in flight. Listen for stop/disconnect
        # during backoff, rather than keeping a detached browser task running.
        try:
            control = await asyncio.wait_for(websocket.receive_json(), timeout=task.task_retry_delay_s)
        except asyncio.TimeoutError:
            continue
        if control.get('type') != 'stop':
            raise ValueError('请等待当前摄像头帧处理完成')
        task.stop.set()
    return None


@router.websocket("/api/v1/tasks/{task_id}/stream")
async def stream(websocket: WebSocket, task_id: str):
    origin = websocket.headers.get("origin")
    if origin and origin not in ORIGINS:
        await websocket.close(code=1008, reason="不允许的前端来源")
        return
    try:
        task = manager.get(task_id)
    except KeyError:
        await websocket.close(code=1008, reason="任务不存在")
        return
    if task.background:
        manager.start(task)
        await observe_background(websocket, task)
        return
    with task.lock:
        if task.attached or task.status != "running":
            rejected = True
        else:
            rejected = False
            task.attached = True
    if rejected:
        await websocket.close(code=1008, reason="任务已绑定或已结束")
        return
    await websocket.accept()
    reason = "disconnected"
    paused = False

    async def seek_control(message):
        if type(message.get("paused", False)) is not bool:
            raise ValueError("暂停状态无效")
        response = await asyncio.to_thread(manager.seek, task, message.get("position_ms"), message.get("seek_seq"))
        response["paused"] = message.get("paused", False)
        await websocket.send_json(response)
        return response["paused"]

    try:
        while not task.stop.is_set():
            if task.request.source_type == "file" and paused:
                control = await asyncio.wait_for(websocket.receive_json(), timeout=300)
                if control.get("type") == "stop":
                    task.stop.set(); reason = "stopped"; break
                if control.get("type") == "seek":
                    paused = await seek_control(control)
                elif control.get("type") == "resume" and control.get("seek_seq") == task.seek_seq:
                    paused = False
                continue
            tick = time.monotonic()
            live = task.request.source_type == "camera"
            local = live and task.request.source_id.startswith("local-")
            if local:
                message = await asyncio.wait_for(websocket.receive_json(), timeout=max(300,manager.snapshot_interval(task)+60))
                if message.get("type") == "stop" or task.stop.is_set():
                    reason = "stopped"
                    break
                packet = await process_local_frame(websocket, task, message)
            else:
                packet = await asyncio.to_thread(manager.next_frame, task)
            if packet is None:
                reason = "stopped" if task.stop.is_set() else "eof"
                break
            await websocket.send_json(packet)
            # 下一帧必须等本帧图片解码和 UI 更新确认，确保画面、标记和统计成组展示。
            if not local:
                while True:
                    control = await asyncio.wait_for(websocket.receive_json(), timeout=300)
                    if control.get("type") == "stop":
                        task.stop.set(); reason = "stopped"; break
                    if control.get("type") == "seek":
                        paused = await seek_control(control)
                        break
                    if control.get("type") == "ack":
                        seq = control.get("seek_seq", 0)
                        frame_id = control.get("frame_id", -1)
                        if seq < task.seek_seq or frame_id < packet["frame_id"]:
                            continue  # 跳转前的迟到确认不能推进新片段。
                        if seq == task.seek_seq and frame_id == packet["frame_id"]:
                            break
                    raise ValueError("帧确认或视频控制指令无效")
            # 摄像头下一张图像即为上一帧确认，不叠加发送队列。
            # 离线逐帧不丢帧；sampleFps 在该流程中仅限制最高呈现速率。
            playback_fps = task.request.settings.sampleFps if live else min(task.request.settings.sampleFps, task.metadata["fps"])
            await asyncio.sleep(max(0, 1 / playback_fps - (time.monotonic() - tick)))
        if task.stop.is_set() and reason == "disconnected":
            reason = "stopped"
        await asyncio.to_thread(manager.finish, task, reason)
        await websocket.send_json({"type": "complete", **task.snapshot()})
    except WebSocketDisconnect:
        await asyncio.to_thread(manager.finish, task, "disconnected")
    except Exception as exc:
        await asyncio.to_thread(manager.finish, task, "error", str(exc))
        try:
            await websocket.send_json({"type": "error", **task.snapshot()})
        except Exception:
            pass
    finally:
        # 客户端取消也必须结束任务，不能依赖下一次 receive 才清理。
        if task.status == "running":
            manager.finish(task, "disconnected")
        task.attached = False
        try:
            await websocket.close()
        except Exception:
            pass


@router.post("/api/v1/exports")
def create_export(request: VideoExportRequest):
    try:
        return exporter.start(request)
    except (KeyError, FileNotFoundError):
        raise HTTPException(404, "上传的视频不存在")
    except (ValueError, ImportError) as exc:
        raise HTTPException(400, str(exc))


@router.get("/api/v1/exports/{export_id}")
def export_status(export_id: str):
    try:
        return exporter.get(export_id)
    except KeyError:
        raise HTTPException(404, "导出任务不存在")


@router.websocket("/api/v1/camera-preview")
async def camera_preview(websocket: WebSocket):
    from runtime.network_camera import NetworkCamera
    from urllib.parse import urlsplit
    import threading
    import base64
    origin = websocket.headers.get('origin')
    if origin and origin not in ORIGINS:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    reader = None
    stopped = threading.Event()
    try:
        message = await asyncio.wait_for(websocket.receive_json(), timeout=15)
        url = message.get('url', '')
        parsed = urlsplit(url)
        if parsed.scheme not in {'rtsp', 'http', 'https'} or not parsed.hostname:
            raise ValueError('请填写有效的 RTSP 地址')
        binary = message.get('binary') is True
        reader = NetworkCamera(url)

        def encode_preview(frame):
            h,w = frame.shape[:2]
            if w > 1280:
                frame = cv2.resize(frame, (1280, round(h*1280/w)), interpolation=cv2.INTER_AREA)
            ok, jpeg = cv2.imencode('.jpg',frame,[cv2.IMWRITE_JPEG_QUALITY,75])
            if not ok:
                raise ValueError('视频预览编码失败')
            return jpeg.tobytes(), w, h

        while True:
            tick = time.monotonic()
            frame = await asyncio.to_thread(reader.read, stopped)
            if frame is None:
                break
            jpeg, w, h = await asyncio.to_thread(encode_preview, frame)
            if binary:
                await websocket.send_bytes(jpeg)
            else:
                await websocket.send_json({'type':'preview','image':base64.b64encode(jpeg).decode('ascii'),'width':w,'height':h})
            control = await websocket.receive_json()  # 暂停预览时等待恢复；断开会立即结束等待。
            if control.get('type') != 'ack':
                break
            # Budget total time, rather than adding 100ms to every frame.
            # One frame in flight bounds memory and avoids stale-frame queues.
            await asyncio.sleep(max(0, 1/25 - (time.monotonic()-tick)))
    except WebSocketDisconnect:
        pass
    except Exception:
        try:
            await websocket.send_json({'type':'error','error':'预览连接失败，请检查视频地址是否有效、设备是否在线及后端网络'})
        except Exception:
            pass
    finally:
        stopped.set()
        if reader is not None:
            reader.release()
        try:
            await websocket.close()
        except Exception:
            pass


@router.get('/api/v1/videos/{video_id}/content')
def video_content(video_id: str):
    from fastapi.responses import FileResponse
    try:
        path, metadata = manager.video(video_id)
        if not path.is_file():
            raise ValueError()
        return FileResponse(path)
    except (KeyError, ValueError, FileNotFoundError):
        raise HTTPException(404, '视频文件不存在，请重新导入')
