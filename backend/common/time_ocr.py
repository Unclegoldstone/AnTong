"""只在保存证据时识别原图上方时间，不依赖检测ROI，不上传图像。"""
from datetime import datetime
import re
import threading
import unicodedata
import cv2
from common.roi import crop_roi


def parse_overlay_time(text):
    normalized = unicodedata.normalize('NFKC', text)
    date = re.search(r'(20\d{2})\s*[年/.-]\s*(\d{1,2})\s*[月/.-]\s*(\d{1,2})', normalized)
    clock = re.search(r'(?<!\d)([0-2]?\d)\s*[:：]\s*([0-5]\d)\s*[:：]\s*([0-5]\d)(?!\d)', normalized)
    if not date or not clock:
        return None
    try:
        # 星期不参与解析，避免错误的星期文字改变日期。
        return datetime(*map(int, date.groups()), *map(int, clock.groups()))
    except ValueError:
        return None


class TimestampOCR:
    def __init__(self):
        self._engine = None
        self._lock = threading.Lock()

    def read(self, frame, roi=(0., 0., 1., .2)):
        with self._lock:
            try:
                if self._engine is None:
                    from rapidocr_onnxruntime import RapidOCR
                    self._engine = RapidOCR(text_score=.7, intra_op_num_threads=2, inter_op_num_threads=1)
                crop, _ = crop_roi(frame, roi)
                if crop.shape[0] < 80:
                    crop = cv2.resize(crop, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
                result, _ = self._engine(crop, use_cls=False)
                rows = sorted(result or [], key=lambda row: (round(min(p[1] for p in row[0])/15), min(p[0] for p in row[0])))
                text = ' '.join(row[1] for row in rows)
                parsed = parse_overlay_time(text)
                return {'value': parsed.isoformat(timespec='seconds') if parsed else None,
                        'source': 'ocr' if parsed else 'unrecognized', 'ocr_text': text,
                        'confidence': min((float(row[2]) for row in rows), default=None),
                        'roi': list(roi), 'error': None if parsed else '未识别出完整有效的画面日期时间'}
            except Exception as exc:
                return {'value': None, 'source': 'unrecognized', 'ocr_text': '', 'confidence': None,
                        'roi': list(roi), 'error': f'OCR不可用：{exc}'}
