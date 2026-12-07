"""Deterministic fake detector for demos and tests (no API key / GPU needed)."""
import hashlib
from .base import Detector, merge
from ..schemas import Detection

_SAMPLES = [
    ("laptop", 12, "working"), ("monitor_lcd", 8, "working"), ("desktop_pc", 4, "damaged"),
    ("smartphone", 25, "unknown"), ("printer", 2, "damaged"), ("network_gear", 6, "working"),
    ("keyboard_mouse", 20, "unknown"), ("li_ion_battery", 3, "damaged"), ("server", 2, "working"),
]


class MockDetector(Detector):
    name = "mock"

    def detect(self, images: list[bytes]) -> list[Detection]:
        out = []
        for img in images:
            h = hashlib.sha256(img).digest()
            for i in range(3):
                cat, cnt, cond = _SAMPLES[h[i] % len(_SAMPLES)]
                out.append(Detection(category=cat, count=1 + h[i + 3] % cnt, condition=cond, confidence=0.5))
        return merge(out)
