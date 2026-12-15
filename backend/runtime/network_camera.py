"""RTSP and legacy HTTP-FLV cameras; retain only the newest decoded frame."""
import json
import threading
import time
from urllib.parse import urlsplit


def validate_camera_url(url):
    # Invalid ports should fail at configuration time, not occupy a retry slot.
    try:
        parsed = urlsplit(url)
        if parsed.scheme in {'rtsp', 'http', 'https'} and parsed.hostname and parsed.port != 0:
            return url
    except ValueError:
        pass  # Never echo a credential-bearing address in validation errors.
    raise ValueError('网络摄像头需要有效的 RTSP 地址，请检查主机和端口')


def camera_config(data, camera_id):
    path = data / 'cameras.json'
    for camera in json.loads(path.read_text(encoding='utf-8')) if path.exists() else []:
        if camera.get('id') == camera_id:
            url = validate_camera_url(camera.get('stream_url', ''))
            if camera.get('online', True) is False:
                raise ValueError('该摄像头已被配置为离线')
            return url
    raise ValueError('摄像头未配置，请检查服务端 cameras.json')


class NetworkCamera:
    def __init__(self, url):
        self.url = url
        self.closed = threading.Event()
        self.condition = threading.Condition()
        self.latest = None
        self.serial = 0
        self.consumed = 0
        self.response = None
        self.error = None
        self.thread = threading.Thread(target=self._decode, daemon=True)
        self.thread.start()

    def _decode(self):
        if urlsplit(self.url).scheme == 'rtsp':
            self._decode_rtsp()
        else:
            self._decode_http()

    def _decode_rtsp(self):
        # The decoder owns the capture; release() only signals it, avoiding
        # concurrent read/release calls inside FFmpeg. Timeouts bound shutdown.
        import os
        os.environ['OPENCV_FFMPEG_CAPTURE_OPTIONS'] = 'rtsp_transport;tcp'
        os.environ['OPENCV_FFMPEG_LOGLEVEL'] = '-8'
        import cv2
        cap = cv2.VideoCapture()
        try:
            if not cap.open(self.url, cv2.CAP_FFMPEG, [
                cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 10000,
                cv2.CAP_PROP_READ_TIMEOUT_MSEC, 10000,
            ]):
                raise ValueError('RTSP connection failed')
            while not self.closed.is_set():
                ok, frame = cap.read()
                if not ok or frame is None:
                    raise ValueError('RTSP decode failed')
                with self.condition:
                    self.latest = frame
                    self.serial += 1
                    self.condition.notify_all()
        except Exception:
            if not self.closed.is_set():
                self.error = 'RTSP连接或解码失败，请检查设备、账号密码、通道地址和后端网络'
        finally:
            cap.release()
            with self.condition:
                self.condition.notify_all()

    def _decode_http(self):
        try:
            import requests
            import av
            # No credential-bearing exception messages are propagated to clients.
            with requests.get(self.url, stream=True, timeout=(10, 15)) as response:
                self.response = response
                response.raise_for_status()
                response.raw.decode_content = True
                with av.open(response.raw, mode='r', format='flv') as container:
                    video = container.streams.video[0]
                    video.thread_type = 'AUTO'
                    for decoded in container.decode(video):
                        if self.closed.is_set():
                            break
                        frame = decoded.to_ndarray(format='bgr24')
                        with self.condition:
                            self.latest = frame
                            self.serial += 1
                            self.condition.notify_all()
            if not self.closed.is_set():
                self.error = '网络视频流已结束，请检查设备或更新播放地址后重新启动'
        except Exception:
            if not self.closed.is_set():
                self.error = '网络视频流连接或解码失败，请检查设备、地址有效期和网络'
        finally:
            with self.condition:
                self.condition.notify_all()

    def read(self, stop):
        deadline = time.monotonic() + 30
        with self.condition:
            while not self.closed.is_set() and not stop.is_set():
                if self.serial > self.consumed:
                    self.consumed = self.serial
                    return self.latest
                if self.error:
                    raise ValueError(self.error)
                if time.monotonic() >= deadline:
                    raise ValueError('等待网络摄像头画面超时')
                self.condition.wait(.2)
        return None

    def release(self):
        self.closed.set()
        with self.condition:
            self.condition.notify_all()
        # The worker owns the response; its read timeout bounds shutdown.
