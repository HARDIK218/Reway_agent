from abc import ABC, abstractmethod
from ..schemas import Detection


class Detector(ABC):
    name = "base"

    @abstractmethod
    def detect(self, images: list[bytes]) -> list[Detection]:
        """Return grouped detections across all photos (one batch = one inventory)."""


def merge(dets: list[Detection]) -> list[Detection]:
    """Merge duplicate (category, condition) groups, summing counts."""
    out: dict[tuple, Detection] = {}
    for d in dets:
        k = (d.category, d.condition)
        if k in out:
            cur = out[k]
            total = cur.count + d.count
            cur.confidence = (cur.confidence * cur.count + d.confidence * d.count) / total
            cur.count = total
            if d.note and d.note not in cur.note:
                cur.note = (cur.note + "; " + d.note).strip("; ")[:200]
        else:
            out[k] = d.model_copy()
    return list(out.values())
