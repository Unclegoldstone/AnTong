"""后台整段推理导出，复用共享增量模型并使用独立任务会话。"""
import json
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import RLock
from uuid import uuid4

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from common.config import ROOT
from common.schemas import TaskRequest


def output_name(name):
    # 上传名称只用于文件名，不允许成为服务端任意路径。
    name = str(name).replace('\\', '/').rsplit('/', 1)[-1]
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name).rstrip(' .')
    if not name or Path(name).suffix.lower() not in {'.mp4', '.mov', '.m4v', '.avi', '.mkv', '.webm', '.ogg', '.ogv'}:
        raise ValueError('原视频文件名或扩展名无效')
    if Path(name).stem.upper() in {'CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(1,10)), *(f'LPT{i}' for i in range(1,10))}:
        name = '_' + name
    return name


class AnnotationRenderer:
    def __init__(self, settings, overlay=True):
        self.settings, self.overlay = settings, overlay
        self.fonts = {}

    def font(self, size):
        if size not in self.fonts:
            windows_fonts = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts'
            for path in (windows_fonts/'msyh.ttc', windows_fonts/'simhei.ttf', windows_fonts/'simsun.ttc',
                         Path('/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc')):
                if path.is_file():
                    self.fonts[size] = ImageFont.truetype(str(path), size)
                    break
            else:
                raise RuntimeError('导出中文标记需要安装微软雅黑、黑体或 Noto Sans CJK 字体')
        return self.fonts[size]

    def visible(self, kind, part):
        if kind == 'compliant_attire' and part != 'boxes':
            return False
        local = self.settings.classes.get(kind)
        value = getattr(self.settings, part)
        if value is None:  # 兼容旧请求把置信度和ID视为标签的行为。
            return self.visible(kind, 'labels')
        return self.settings.enabled and value and (local is None or (local.enabled and getattr(local, part, True)))

    def render(self, frame, outputs):
        if not self.overlay:
            return frame
        annotations = [a for output in outputs for a in output.annotations]
        if not annotations:
            return frame
        height, width = frame.shape[:2]
        image = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        draw = ImageDraw.Draw(image, 'RGBA')
        thickness = max(1, round(self.settings.lineWidth))
        for annotation in annotations:
            x1, y1, x2, y2 = [max(0, min((width if i % 2 == 0 else height)-1,
                round(v*(width if i % 2 == 0 else height)))) for i,v in enumerate(annotation.coordinates)]
            color = annotation.color or {'warning': '#c43b50', 'normal': '#379575', 'info': '#4288b5'}[annotation.level]
            polygon = annotation.type == 'polygon' and annotation.points
            if polygon:
                points = [(round(x*(width-1)), round(y*(height-1))) for x,y in annotation.points]
                if len(points) > 2 and self.visible(annotation.class_name, 'fills'):
                    rgb = tuple(int(color[i:i+2],16) for i in (1,3,5))
                    draw.polygon(points, fill=(*rgb,31))
                if self.visible(annotation.class_name, 'boxes'):
                    draw.line(points + [points[0]], fill=color, width=thickness)
            elif self.visible(annotation.class_name, 'boxes'):
                draw.rectangle((x1,y1,x2,y2), outline=color, width=thickness)
            label = self.visible(annotation.class_name, 'labels')
            confidence = not polygon and self.visible(annotation.class_name, 'confidence')
            identity = annotation.target_id and self.visible(annotation.class_name, 'ids')
            if label or confidence or identity:
                font = self.font(max(14, min(40, round(width/80))))
                label_text = annotation.label
                if annotation.target_id:
                    label_text = re.sub(r'#([^\s·]+)', lambda m: '' if m[1] == annotation.target_id else m[0], label_text)
                label_text = re.sub(r'\s*·\s*置信度\s*$', '', label_text)
                label_text = re.sub(r'\s{2,}', ' ', label_text).strip()
                text = ' '.join(s for s in (label_text if label else '', f'{annotation.confidence:.0%}' if confidence else '') if s)
                if text:
                    label_color = '#102a56' if annotation.class_name == 'speed_zone' else color
                    self.text(draw, text, x1, y1, label_color, font, width, height,
                              annotation.class_name in ('speed_vehicle', 'overspeed_vehicle'))
                if identity:
                    self.text(draw, f'ID {annotation.target_id}', x1, y2, color, font, width, height)
        return cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR)

    @staticmethod
    def text(draw, text, x, y, color, font, width, height, colored=False):
        # 靠边的标签移回画面内，避免顶部标签被裁掉。
        bounds = draw.textbbox((0,0), text, font=font)
        tw, th = bounds[2]-bounds[0]+8, bounds[3]-bounds[1]+6
        x = max(0, min(x, width-tw))
        y = max(0, min(y-th, height-th))
        draw.rectangle((x,y,min(width-1,x+tw),min(height-1,y+th)), fill='#111827' if colored else color)
        rgb = tuple(int(color[i:i+2],16) for i in (1,3,5))
        ink = '#202020' if sum(a*b for a,b in zip(rgb,(.299,.587,.114))) > 160 else 'white'
        draw.text((x+4,y+3-bounds[1]), text, font=font, fill=color if colored else ink)


class ExportJob:
    def __init__(self, task, request, path):
        self.id = uuid4().hex
        self.task, self.request, self.path = task, request, path
        self.status, self.error = 'queued', None
        self.lock = RLock()

    def snapshot(self):
        with self.lock:
            frames = self.task.frames
            total = self.task.metadata['frames']
            progress = 100 if self.status == 'completed' else min(99, round(frames/max(1,total)*100,1))
            return dict(id=self.id, task_id=self.task.id, status=self.status, error=self.error,
                        file_name=self.path.name, output_path=str(self.path),
                        processed_frames=frames, total_frames=total, progress=progress)


class FFmpegWriter:
    def __init__(self, exe, path, source, metadata, log):
        extension = path.suffix.lower()
        if extension == '.webm':
            codec = ['-c:v','libvpx-vp9','-deadline','realtime','-cpu-used','4','-crf','30','-b:v','0','-c:a','libopus']
        elif extension in {'.ogg', '.ogv'}:
            codec = ['-c:v','libtheora','-q:v','7','-g','1','-c:a','libvorbis']
        else:
            codec = ['-c:v','libx264','-preset','veryfast','-crf','20','-c:a','aac','-b:a','160k']
        args = [exe,'-hide_banner','-loglevel','error','-nostdin','-y',
                '-f','rawvideo','-pix_fmt','bgr24','-s',f"{metadata['width']}x{metadata['height']}",
                '-r',str(metadata['fps']),'-i','pipe:0','-i',str(source),
                '-map','0:v:0','-map','1:a?',*codec,'-threads','2','-pix_fmt','yuv420p',
                '-vf','pad=ceil(iw/2)*2:ceil(ih/2)*2',
                '-t',str(metadata['frames']/metadata['fps'])]
        if extension in {'.mp4','.mov','.m4v'}:
            args += ['-movflags','+faststart']
        if extension == '.m4v':
            args += ['-f','mp4']  # 此处为带音轨的M4V容器，而非裸MPEG-4码流。
        args += [str(path)]
        self.process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))

    def write(self, frame):
        self.process.stdin.write(frame.tobytes())

    def finish(self):
        self.process.stdin.close()
        code = self.process.wait(timeout=120)
        if code:
            raise RuntimeError(f'视频编码失败（退出码 {code}），请查看任务 encoder.log')

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill(); self.process.wait(timeout=5)
        if self.process.stdin is not None and not self.process.stdin.closed:
            try:
                self.process.stdin.close()
            except OSError:
                pass


class VideoExporter:
    def __init__(self, manager, output_root=ROOT.parent/'outputs'):
        self.manager = manager
        self.output_root = Path(output_root).resolve()
        self.jobs = {}
        self.lock = RLock()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='video-export')

    def start(self, request):
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if not Path(exe).is_file():
            raise ValueError('FFmpeg 编码程序不可用')
        with self.lock:
            if any(job.status in {'queued','running','finalizing'} for job in self.jobs.values()):
                raise ValueError('已有视频正在导出，请等待完成')
            source, metadata = self.manager.video(request.source_id)
            name = output_name(metadata.get('name', ''))
            self.output_root.mkdir(parents=True, exist_ok=True)
            target = self.output_root/name
            if not target.resolve().is_relative_to(self.output_root):
                raise ValueError('输出路径超出 outputs 目录')
            # 永远处理完整视频一次；与实时预览使用不同会话，不影响其统计或进度。
            task_request = TaskRequest.model_validate(request.model_dump(exclude={'display','overlay'}))
            task = self.manager.create(task_request, purpose='export')
            task.force_snapshot = True  # 沿用采样节奏，导出时不重复写入着装检测记录或违规记录。
            job = ExportJob(task, request.model_copy(deep=True), target)
            self.jobs[job.id] = job
            self.executor.submit(self.run, job, exe)
            return job.snapshot()

    def get(self, key):
        with self.lock:
            return self.jobs[key].snapshot()

    def run(self, job, exe):
        task = job.task
        temporary = job.path.with_name(f'.{job.path.stem}.{job.id}.part{job.path.suffix}')
        folder = self.manager.data/'results'/task.id
        renderer = AnnotationRenderer(job.request.display, job.request.overlay)
        writer, cap = None, None
        try:
            folder.mkdir(exist_ok=True)
            with job.lock:
                job.status = 'running'
            with (folder/'encoder.log').open('wb') as encoder_log:
                writer = FFmpegWriter(exe, temporary, task.source, task.metadata, encoder_log)
                cap, pending = self.manager.open_at(task,0)
                while True:
                    if task.stop.is_set():
                        raise InterruptedError('导出已取消')
                    if pending is not None:
                        frame,index,media_ms = pending; pending = None
                    else:
                        ok,frame = cap.read()
                        if not ok:
                            break
                        index,media_ms = self.manager.decoded_position(cap, task.frames, task.metadata['fps'])
                    timestamp = task.frames/task.metadata['fps']*1000
                    with task.processing_lock:
                        outputs = self.manager.analyze_frame(task,frame,timestamp,media_ms)
                        writer.write(renderer.render(frame,outputs))
                        with task.lock:
                            task.frames += 1; task.cycle_frames += 1; task.segment_frames += 1
                            task.media_timestamp_ms, task.media_frame_index = media_ms,index
                            task.outputs = {o.increment_id:o.model_dump(mode='json') for o in outputs}
                            task.last = task.outputs[task.request.settings.incrementId]
                if task.frames != task.metadata['frames']:
                    raise ValueError(f"视频未完整解码：{task.frames}/{task.metadata['frames']} 帧")
                with job.lock:
                    job.status = 'finalizing'
                writer.finish()
            if not temporary.is_file() or temporary.stat().st_size == 0:
                raise ValueError('未生成有效视频文件')
            self.manager.finish(task,'export_complete')
            (folder/'export.json').write_text(json.dumps(dict(output_path=str(job.path),
                settings=job.request.model_dump(mode='json')),ensure_ascii=False,indent=2),encoding='utf-8')
            # 新文件完全编码成功后才替换同名旧结果；失败不会留下半成品。
            os.replace(temporary,job.path)
            with job.lock:
                job.status = 'completed'
        except Exception as exc:
            if writer is not None:
                writer.close()
            self.manager.finish(task,'export_error',str(exc))
            with job.lock:
                job.status = 'cancelled' if isinstance(exc,InterruptedError) else 'error'
                job.error = str(exc)
        finally:
            if cap is not None:
                cap.release()
            if writer is not None:
                writer.close()
            temporary.unlink(missing_ok=True)
