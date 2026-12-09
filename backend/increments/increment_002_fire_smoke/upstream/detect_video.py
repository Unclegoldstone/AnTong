"""GPU fire/smoke detection with spatial and temporal alarm confirmation."""
import argparse
import math
import os
import sys
import time
from pathlib import Path

from temporal_alarm import AlarmManager, INTERVAL

CLASS_ZH = {"fire": "明火", "smoke": "烟雾"}
STATE_ZH = {"ALARM": "已告警", "SUSPECTED": "疑似", "NORMAL": "正常",
            "TEMPORARILY LOST": "暂未检出", "ENDED": "事件结束"}


def load_chinese_font(size=22):
    from PIL import ImageFont
    fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    for name in ("msyh.ttc", "simhei.ttf", "simsun.ttc"):
        path = fonts / name
        if path.is_file():
            return ImageFont.truetype(str(path), size)
    raise RuntimeError("未找到中文字体，请安装微软雅黑、黑体或宋体。")


def draw_chinese(frame, labels, font):
    import cv2
    from PIL import Image, ImageDraw
    import numpy as np
    canvas = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
    draw = ImageDraw.Draw(canvas)
    for text, x, y, bgr in labels:
        bounds = draw.textbbox((0, 0), text, font=font)
        x = max(0, min(x, canvas.width-(bounds[2]-bounds[0])-4))
        y = max(0, min(y, canvas.height-(bounds[3]-bounds[1])-4))
        draw.text((x, y), text, font=font, fill=tuple(reversed(bgr)),
                  stroke_width=1, stroke_fill=(0, 0, 0))
    return cv2.cvtColor(np.asarray(canvas), cv2.COLOR_RGB2BGR)


def main():
    parser = argparse.ArgumentParser(description="GPU 明火/烟雾检测与时间窗口告警，实时播放，不保存文件。")
    parser.add_argument("video", type=Path, help="输入视频路径")
    video = parser.parse_args().video.expanduser().resolve()
    if not video.is_file():
        parser.error(f"视频文件不存在：{video}")
    weights = Path(__file__).resolve().parent / "weights" / "best.pt"
    if not weights.is_file():
        parser.error(f"模型权重不存在：{weights}")
    try:
        import cv2
        import torch
        from PIL import ImageFont
        from ultralytics import YOLO
    except ImportError as exc:
        print(f"缺少依赖：{exc}。请安装 CUDA 版 PyTorch、ultralytics、opencv-python 和 Pillow。", file=sys.stderr)
        return 1
    if not torch.cuda.is_available():
        print("CUDA 不可用，请检查 NVIDIA 驱动及当前环境的 PyTorch。", file=sys.stderr)
        return 1

    cap = cv2.VideoCapture(str(video))
    window = "FireSmokePreview"
    try:
        font = load_chinese_font()
        if not cap.isOpened():
            raise RuntimeError("无法打开视频")
        fps = cap.get(cv2.CAP_PROP_FPS)
        if not math.isfinite(fps) or fps <= 0:
            raise RuntimeError("无法读取有效视频帧率，不能可靠计算视频时间")
        model = YOLO(str(weights))
        names = model.names
        mapping = {}
        for index, name in (names.items() if isinstance(names, dict) else enumerate(names)):
            canonical = str(name).strip().lower()
            if canonical in ("fire", "flame", "flames", "明火", "火焰"):
                mapping[index] = "fire"
            elif canonical in ("smoke", "烟雾"):
                mapping[index] = "smoke"
        if set(mapping.values()) != {"fire", "smoke"}:
            raise RuntimeError(f"无法识别模型中的明火/烟雾类别：{names}")
        interval = max(INTERVAL, 1/fps)
        manager = AlarmManager(interval)
        print(f"显卡：{torch.cuda.get_device_name(0)}；视频帧率：{fps:.2f}")
        print("按视频时间累计证据；明火检测门槛25%，置信度≥50%立即告警；其余明火 2 秒/40%，烟雾 3 秒/70%；5 秒未检出后结束事件。")
        print("按 Q/Esc 或关闭窗口退出；不保存视频或告警文件。")
        cv2.namedWindow(window, cv2.WINDOW_NORMAL)
        cv2.setWindowTitle(window, "明火与烟雾检测 — 按 Q 或 Esc 退出")
        cv2.resizeWindow(window, 1280, 720)
        index, next_sample = 0, 0.0
        start = time.perf_counter()
        infer_ms = 0.0
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            # Frame timestamps keep alarm results independent of inference speed.
            now = index/fps
            if now+1e-7 >= next_sample:
                torch.cuda.synchronize()
                begin = time.perf_counter()
                result = model.predict(frame, device=0, imgsz=640, conf=0.25,
                                       quantize=16, save=False, verbose=False)[0]
                torch.cuda.synchronize()
                infer_ms = (time.perf_counter()-begin)*1000
                detections = []
                if result.boxes is not None:
                    for row in result.boxes.data.detach().cpu().tolist():
                        x1, y1, x2, y2, conf, cls = row[:6]
                        if int(cls) in mapping and conf >= (0.25 if mapping[int(cls)] == "fire" else 0.35):
                            detections.append((mapping[int(cls)], (x1, y1, x2, y2), conf))
                for action, event in manager.update(now, detections):
                    if action != "DISMISSED":
                        classes = "、".join(CLASS_ZH[k] for k in sorted(event.confirmed))
                        print(f"[视频 {now:.2f} 秒] {STATE_ZH[action]} 事件 #{event.id} {classes}")
                next_sample = (math.floor((now+1e-7)/interval)+1)*interval

            labels = []
            alarm_active = any(e.alarm_time is not None for e in manager.events)
            status = "ALARM" if alarm_active else ("SUSPECTED" if manager.events else "NORMAL")
            color = (0, 0, 255) if alarm_active else ((0, 200, 255) if manager.events else (0, 220, 0))
            for event in manager.events:
                ecolor = (0, 0, 255) if event.alarm_time is not None else (0, 200, 255)
                for kind, (box, seen) in event.boxes.items():
                    if now-seen > 2.0:
                        continue
                    ecolor = (0, 0, 255) if kind == "fire" else ((0, 255, 255) if "smoke" in event.confirmed else (200, 200, 200))
                    x1, y1, x2, y2 = map(int, box)
                    cv2.rectangle(frame, (x1, y1), (x2, y2), ecolor, 2)
                    text = f"事件 #{event.id} {CLASS_ZH[kind]} 最近检出置信度 {event.confidences[kind]:.0%} 窗口命中率 {event.ratio(kind):.0%} {STATE_ZH[event.state(now)]}"
                    labels.append((text, x1, max(85, y1-30), ecolor))
                    timing = f"首次检出 {event.first:.1f} 秒"
                    if event.alarm_time is not None:
                        timing += f" | 确认告警 {event.alarm_time:.1f} 秒"
                    labels.append((timing, x1, y2+4, ecolor))
            cv2.rectangle(frame, (0, 0), (frame.shape[1], 80), (25, 25, 25), -1)
            labels.extend([
                (f"{STATE_ZH[status]} | 视频时间 {now:.1f} 秒 | 累计告警 {manager.total_alarms} 次", 10, 5, color),
                (f"推理耗时 {infer_ms:.0f} 毫秒 | 检测频率 {1/interval:.1f} 次/秒 | 按 Q 或 Esc 退出", 10, 40, (240, 240, 240)),
            ])
            frame = draw_chinese(frame, labels, font)
            cv2.imshow(window, frame)
            # Pace fast inference to the video's original rate; slow GPUs still
            # process every frame, so playback slows without changing evidence.
            remaining = start+(index+1)/fps-time.perf_counter()
            deadline = time.perf_counter()+max(0, remaining)
            quit_requested = False
            while True:
                key = cv2.waitKey(1) & 0xFF
                if key in (ord("q"), ord("Q"), 27) or cv2.getWindowProperty(window, cv2.WND_PROP_VISIBLE) < 1:
                    quit_requested = True
                    break
                if time.perf_counter() >= deadline:
                    break
            index += 1
            if quit_requested:
                break
        if index == 0:
            raise RuntimeError("视频没有可读取的帧")
        print(f"播放结束，共处理 {index} 帧，触发 {manager.total_alarms} 个告警事件。")
        return 0
    except KeyboardInterrupt:
        print("已停止。")
        return 130
    except Exception as exc:
        print(f"运行失败：{exc}", file=sys.stderr)
        return 1
    finally:
        cap.release()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    sys.exit(main())
