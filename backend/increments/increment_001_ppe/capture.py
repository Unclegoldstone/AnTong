"""每张真实推理帧的预标注。只在用户开启采集时记录，不参与业务判定。"""
from dataclasses import asdict
import math
from pathlib import Path


def _score(value):
    return float(value) if value is not None and math.isfinite(value) else None


def _full_box(box, bounds):
    left, top, _, _ = bounds
    return [_score(coord + offset) for coord, offset in zip(box, (left, top, left, top), strict=True)]


class PredictionTrace:
    """单次推理临时记录，发布后仅保留 JSON 原生值，不跨帧持有模型输出。"""

    def __init__(self):
        self.person_boxes = None
        self.candidates = []
        self.occluded = {}
        self.vest_scores = {}
        self.vest_threshold = None

    def _people(self, observations, decisions, bounds):
        rows = []
        confidences = self.person_boxes.conf.cpu().tolist()
        for i, (obs, decision, confidence) in enumerate(zip(observations, decisions, confidences, strict=True)):
            rows.append(dict(
                track_id=decision.track_id,
                box_px=_full_box(obs.box, bounds),
                confidence=_score(confidence),
                helmet=obs.helmet, vest=obs.vest,
                helmet_conf=_score(obs.helmet_conf), vest_conf=_score(obs.vest_conf),
                blocked_helmet=obs.blocked_helmet, blocked_vest=obs.blocked_vest,
                occluded=self.occluded.get(i, []),
                small_or_clipped=i not in self.occluded,
                vest_reviewed=i in self.vest_scores,
                vest_margin=_score(self.vest_scores.get(i)),
                decision=asdict(decision),
                ppe=[],
            ))

        used = set()
        for i, box, name, slot, state, conf, eligible in self.candidates:
            person = rows[i]
            # 复核强正会替换检测结果。每个部位最多只有一条候选实际投票。
            replaced = (slot == 'vest' and person['vest_margin'] is not None
                        and person['vest_margin'] >= self.vest_threshold)
            chosen = (eligible and not replaced and person[slot] is state
                      and person[slot + '_conf'] == conf and (i, slot) not in used)
            if chosen:
                used.add((i, slot))
            person['ppe'].append(dict(
                class_name=name, box_px=_full_box(box, bounds), confidence=_score(conf),
                eligible=bool(eligible), used=bool(chosen),
            ))
        return rows

    def prediction(self, session, detector, threshold, review, observations, decisions, bounds):
        config = session.config
        model = dict(
            person_weights=detector.person_weights.name, ppe_weights=detector.weights.name,
            person_confidence=float(config['person_confidence']), ppe_confidence=_score(threshold),
            person_image_size=config['person_image_size'], ppe_image_size=config['ppe_image_size'],
            min_person_height=config['min_person_height'], max_part_overlap=config['max_part_overlap'],
            min_votes=config['min_votes'], vote_ratio=config['vote_ratio'],
            strong_conflict=config['strong_conflict'], padding=config['padding'],
            vest_review_mode=session.review, vest_review=review,
            vest_review_weights=(Path(config['vest_review_weights']).name
                                 if review and config.get('vest_review_weights') else None),
            vest_negative_margin=config['vest_negative_margin'], vest_positive_margin=_score(self.vest_threshold),
        )
        return dict(model=model, people=self._people(observations, decisions, bounds))
