"""归一化矩形裁剪及检测框回映射。"""
import math


def crop_roi(frame, roi):
    height, width = frame.shape[:2]
    if roi is None:
        return frame, (0,0,width,height)
    x1,y1,x2,y2 = roi
    if not all(math.isfinite(v) and 0 <= v <= 1 for v in roi) or x1 >= x2 or y1 >= y2:
        raise ValueError('ROI必须为有效归一化矩形')
    left,top = math.floor(x1*width),math.floor(y1*height)
    right,bottom = min(width,math.ceil(x2*width)),min(height,math.ceil(y2*height))
    return frame[top:bottom,left:right].copy(), (left,top,right,bottom)


def map_annotations(output, bounds, shape):
    height,width = shape[:2]
    left,top,right,bottom = bounds
    for annotation in output.annotations:
        x1,y1,x2,y2 = annotation.coordinates
        annotation.coordinates = ((left+x1*(right-left))/width,(top+y1*(bottom-top))/height,
                                  (left+x2*(right-left))/width,(top+y2*(bottom-top))/height)
    return output
