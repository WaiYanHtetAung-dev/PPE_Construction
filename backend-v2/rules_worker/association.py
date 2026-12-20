"""Person <-> PPE association rules for the rules workload.

The model reports helmets/vests as boxes that only cover part of a person, so a
raw IoU match against the full person box fails often. Each person instead gets
a head zone and a torso zone and every helmet/vest is assigned to the person
whose zone contains the item's centre (with a horizontal-overlap fallback at the
frame edges).

This module is deliberately free of numpy, ONNX and camera imports so the rule
behaviour can be unit tested without a model or a stream.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.contracts.inference import Detection

PERSON = 'person'
HELMET = 'helmet'
VEST = 'vest'


@dataclass
class PersonPPE:
    box: tuple[float, float, float, float]
    score: float
    helmet: Detection | None = None
    vest: Detection | None = None
    attributes: dict[str, str] = field(default_factory=dict)

    @property
    def missing(self) -> tuple[str, ...]:
        missing = []
        if self.helmet is None:
            missing.append('helmet')
        if self.vest is None:
            missing.append('vest')
        return tuple(missing)

    @property
    def secure(self) -> bool:
        return not self.missing


def _head_zone(box):
    x1, y1, x2, y2 = box
    w, h = x2 - x1, y2 - y1
    return (x1 - 0.15 * w, y1 - 0.25 * h, x2 + 0.15 * w, y1 + 0.45 * h)


def _torso_zone(box):
    x1, y1, x2, y2 = box
    w, h = x2 - x1, y2 - y1
    return (x1 - 0.10 * w, y1 + 0.15 * h, x2 + 0.10 * w, y1 + 0.95 * h)


def _inside(px, py, box):
    x1, y1, x2, y2 = box
    return x1 <= px <= x2 and y1 <= py <= y2


def _horizontal_overlap(item, person):
    ix1, _, ix2, _ = item
    px1, _, px2, _ = person
    intersection = max(0.0, min(ix2, px2) - max(ix1, px1))
    return intersection / max(1e-6, ix2 - ix1)


def associate(detections: list[Detection]) -> list[PersonPPE]:
    """Return one ``PersonPPE`` per detected person with best helmet/vest."""
    persons = [
        PersonPPE(box=tuple(item.bbox_xyxy), score=item.score, attributes=dict(item.attributes))
        for item in detections if item.class_key == PERSON
    ]
    if not persons:
        return []

    head_zones = [_head_zone(p.box) for p in persons]
    torso_zones = [_torso_zone(p.box) for p in persons]

    def centre(box):
        x1, y1, x2, y2 = box
        return (x1 + x2) / 2.0, (y1 + y2) / 2.0

    def assign(items, zones, attribute):
        for item in sorted(items, key=lambda d: d.score, reverse=True):
            cx, cy = centre(item.bbox_xyxy)
            candidates = [index for index, zone in enumerate(zones) if _inside(cx, cy, zone)]
            if not candidates:
                scored = [
                    (index, _horizontal_overlap(item.bbox_xyxy, persons[index].box))
                    for index in range(len(persons))
                ]
                scored = [entry for entry in scored if entry[1] > 0.15]
                if not scored:
                    continue
                candidates = [max(scored, key=lambda entry: entry[1])[0]]

            def sort_key(index):
                taken = getattr(persons[index], attribute) is not None
                x1, y1, x2, y2 = persons[index].box
                return (taken, (x2 - x1) * (y2 - y1))

            best = min(candidates, key=sort_key)
            current = getattr(persons[best], attribute)
            if current is None or item.score > current.score:
                setattr(persons[best], attribute, item)

    assign([d for d in detections if d.class_key == HELMET], head_zones, 'helmet')
    assign([d for d in detections if d.class_key == VEST], torso_zones, 'vest')
    return persons


def missing_ppe(persons: list[PersonPPE]) -> set[str]:
    """Union of missing PPE categories across all detected persons."""
    missing: set[str] = set()
    for person in persons:
        missing.update(person.missing)
    return missing


PPE_CATEGORIES = frozenset({HELMET, VEST})


def missing_checked(persons: list[PersonPPE], checked: frozenset[str]) -> set[str]:
    """Missing PPE limited to the categories the loaded model can actually see."""
    return {category for category in missing_ppe(persons) if category in checked}
