"""V5 局部背心复核。冻结特征，只拟合一个小型线性分类器。"""
import hashlib
import math
from pathlib import Path

import cv2
import numpy as np
import torch
import torch.nn.functional as F
from torchvision.models import mobilenet_v3_small

BACKBONE = "mobilenet_v3_small-047dcff4.pth"
SHA = "047dcff4addef86ea5bc2eff13c9614dc11f47ab1160d0a71a25e7db994f4e1f"
SIZE = 160
VISION_DIM = 40 + 96 + 576
COLOR_DIM = 4 * 12 * 4 * 5


def torso(frame, box):
    """在人框内截取上身，不引入扩边相邻人员。返回原图位置。"""
    x, y, r, b = box
    w, h = r-x, b-y
    l, t = max(0, int(x + .08*w)), max(0, int(y + .16*h))
    r, b = min(frame.shape[1], math.ceil(r - .08*w)), min(frame.shape[0], math.ceil(y + .66*h))
    return frame[t:b, l:r], (l,t,r,b)


def histogram(crop):
    # 按垂直分段和中央区域统计外观，既保留色相也保留暗色服装的明度。
    img = cv2.resize(crop, (48,64), interpolation=cv2.INTER_LINEAR)
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    features = []
    for a in (hsv, hsv[:,10:38], hsv[8:36,6:42], hsv[32:56,6:42]):
        hist = cv2.calcHist([a],[0,1,2],None,[12,4,5],[0,180,0,256,0,256]).ravel()
        features.append(np.sqrt(hist / max(1, hist.sum())))
    return np.concatenate(features) / 2


class Encoder:
    def __init__(self, path, device):
        if hashlib.sha256(Path(path).read_bytes()).hexdigest() != SHA:
            raise ValueError("MobileNetV3 权重校验失败")
        self.device = torch.device("cuda:"+str(device) if str(device).isdecimal() else device)
        net = mobilenet_v3_small(weights=None)
        net.load_state_dict(torch.load(path, map_location="cpu", weights_only=True))
        self.net = net.features.eval().to(self.device)
        self.mean = torch.tensor([.485,.456,.406], device=self.device)[None,:,None,None]
        self.std = torch.tensor([.229,.224,.225], device=self.device)[None,:,None,None]

    @torch.inference_mode()
    def encode(self, crops):
        batch = np.stack([cv2.resize(a, (SIZE,SIZE)) for a in crops])
        x = torch.from_numpy(batch).to(self.device).permute(0,3,1,2).flip(1).float().div_(255)
        x = (x - self.mean) / self.std
        vectors = []
        for i, layer in enumerate(self.net):
            x = layer(x)
            if i in (6, 9, 12):
                vectors.append(F.normalize(x.mean((2,3)), dim=1))
        return torch.cat(vectors,1).cpu().numpy() / math.sqrt(len(vectors))


def combined(vision, color, mix):
    return np.concatenate([vision * math.sqrt(1-mix), color * math.sqrt(mix)], axis=1)


class VestReview:
    def __init__(self, path, device):
        with np.load(path, allow_pickle=False) as params:
            self.weight = params["weight"]
            self.bias = float(params["bias"])
            self.mix = float(params["mix"])
            self.threshold = float(params["threshold"])
        dim = COLOR_DIM if self.mix == 1 else VISION_DIM + COLOR_DIM
        if (self.weight.shape != (dim,) or not np.isfinite(self.weight).all()
                or not 0 <= self.mix <= 1 or not math.isfinite(self.bias)
                or not math.isfinite(self.threshold) or self.threshold <= 0):
            raise ValueError("背心分类器参数无效，请检查模型版本及完整性")
        self.encoder = Encoder(Path(path).with_name(BACKBONE), device) if self.mix < 1 else None

    def scores(self, crops):
        if not crops:
            return []
        if self.mix == 0:
            vision = self.encoder.encode(crops)
            return vision @ self.weight[:vision.shape[1]] + self.bias
        color = np.stack([histogram(a) for a in crops])
        vision = self.encoder.encode(crops) if self.encoder else np.zeros((len(crops),0),np.float32)
        return combined(vision, color, self.mix) @ self.weight + self.bias
