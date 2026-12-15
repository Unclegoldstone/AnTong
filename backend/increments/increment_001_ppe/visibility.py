def _part(box, slot):
    """头部取人框上方中央，背心沿用 V5 的上身范围。"""
    x, y, r, b = box
    w, h = r - x, b - y
    if slot == "helmet":
        return x + .18*w, y, r - .18*w, y + .24*h
    if slot == "vest":
        return x + .08*w, y + .16*h, r - .08*w, y + .66*h
    raise ValueError(f"未知装备类型 {slot}")


def _coverage(rect, others):
    """裁到目标部位后按横向分条求并集面积，避免重复计算重叠的人框。"""
    l, t, r, b = rect
    if r <= l or b <= t:
        return 1.0
    clips = [(max(l, x), max(t, y), min(r, x2), min(b, y2))
             for x, y, x2, y2 in others if x < r and x2 > l and y < b and y2 > t]
    xs = sorted({x for box in clips for x in (box[0], box[2])})
    area = 0.0
    for left, right in zip(xs, xs[1:]):
        bottom = t
        for y, y2 in sorted((y, y2) for x, y, x2, y2 in clips if x <= left and x2 >= right):
            area += (right - left) * max(0, y2 - max(y, bottom))
            bottom = max(bottom, y2)
    return area / ((r - l) * (b - t))


def blocked_slots(people, index, threshold=.40):
    """框的覆盖只作为遮挡风险，无法区分谁在前方。"""
    if not 0 < threshold <= 1:
        raise ValueError("遮挡阈值须在 (0, 1] 内")
    others = [box for j, box in enumerate(people) if j != index]
    return {s for s in ("helmet", "vest")
            if _coverage(_part(people[index], s), others) >= threshold}


