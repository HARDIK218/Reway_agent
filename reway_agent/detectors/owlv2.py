"""Open-source zero-shot detector (OWLv2). Runs locally, no API key.

Requires: pip install torch transformers   (heavy; not in base requirements)
Counts boxes per category after per-class NMS. Condition is not inferable from
a zero-shot box detector, so it returns 'unknown' (the user confirms in the UI).
"""
import io

from PIL import Image

from .base import Detector, merge
from ..schemas import Detection

QUERIES = {  # several phrasings per category; boxes from all of them are pooled per category before NMS
    "smartphone": ["a smartphone", "a mobile phone"], "tablet": ["a tablet computer"], "laptop": ["a laptop computer", "an open laptop computer"],
    "desktop_pc": ["a desktop computer tower", "a computer case"], "server": ["a rack server", "a server rack unit"],
    "monitor_lcd": ["a flat computer monitor"], "monitor_crt": ["a CRT monitor"], "tv_flat": ["a flat screen television"],
    "printer": ["a printer"], "network_gear": ["a network router", "a network switch"], "ups_lead_acid": ["an uninterruptible power supply"],
    "keyboard_mouse": ["a computer keyboard", "a computer mouse"], "loose_pcb": ["a green printed circuit board"],
    "li_ion_battery": ["a lithium ion battery pack", "a battery"],
    "window_ac": ["a window air conditioner"], "split_ac": ["a split air conditioner indoor unit", "an air conditioner outdoor unit"],
    "washing_machine": ["a washing machine"], "refrigerator": ["a refrigerator"], "geyser": ["an electric water heater"],
    "ceiling_fan": ["a ceiling fan"], "microwave": ["a microwave oven"], "air_cooler": ["an air cooler"],
    "bluetooth_device": ["wireless headphones", "a bluetooth speaker"],
}
# Score threshold per category, chosen from the 90-photo evaluation (tools/eval_detector.py). Small sample: re-tune with more data.
THRESHOLDS = {"smartphone": 0.3, "laptop": 0.3, "loose_pcb": 0.3, "tv_flat": 0.3, "monitor_lcd": 0.3, "li_ion_battery": 0.2,
              "keyboard_mouse": 0.3, "desktop_pc": 0.4, "network_gear": 0.3, "server": 0.3, "ups_lead_acid": 0.45}
DEFAULT_THRESHOLD = 0.25
# Categories where measured precision/recall was poor: their counts are flagged for the client to confirm.
UNRELIABLE = {"server", "desktop_pc", "network_gear", "keyboard_mouse", "window_ac", "split_ac", "washing_machine", "refrigerator",
              "geyser", "ceiling_fan", "microwave", "air_cooler", "bluetooth_device"}   # new categories: not yet evaluated


def _iou(a, b):
    x1, y1, x2, y2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, x2 - x1) * max(0, y2 - y1)
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua > 0 else 0.0


def _inside(a, b):
    """Fraction of box a's area that lies inside box b."""
    x1, y1, x2, y2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    area = (a[2] - a[0]) * (a[3] - a[1])
    return max(0, x2 - x1) * max(0, y2 - y1) / area if area > 0 else 0.0


def nms(boxes, scores, thr=0.5):
    order = sorted(range(len(boxes)), key=lambda i: -scores[i])
    keep = []
    for i in order:
        if all(_iou(boxes[i], boxes[j]) < thr for j in keep):
            keep.append(i)
    return keep


class OwlV2Detector(Detector):
    name = "owlv2"

    def __init__(self, threshold: float = 0.25, model_id: str = "google/owlv2-base-patch16-ensemble"):
        import torch
        from transformers import Owlv2ForObjectDetection, Owlv2Processor
        self.torch = torch
        self.threshold = threshold
        self.processor = Owlv2Processor.from_pretrained(model_id)
        self.model = Owlv2ForObjectDetection.from_pretrained(model_id).eval()
        self.cats = list(QUERIES)
        self.queries = [(c, q) for c in self.cats for q in QUERIES[c]]  # flat list; label index -> category

    def predict(self, raw: bytes, threshold: float | None = None) -> dict[str, tuple[list, list]]:
        """Per-category (boxes, scores) after score threshold, before NMS. Low thresholds are used for threshold sweeps."""
        im = Image.open(io.BytesIO(raw)).convert("RGB")
        inputs = self.processor(text=[[q for _, q in self.queries]], images=im, return_tensors="pt")
        with self.torch.no_grad():
            outputs = self.model(**inputs)
        side = max(im.size)  # OWLv2 pads to a square; rescale boxes against the padded side
        post = getattr(self.processor, "post_process_object_detection", None) or self.processor.post_process_grounded_object_detection  # renamed in transformers 5
        res = post(
            outputs=outputs, threshold=self.threshold if threshold is None else threshold,
            target_sizes=self.torch.tensor([[side, side]]))[0]
        by_cls: dict[str, tuple[list, list]] = {}
        for box, score, label in zip(res["boxes"].tolist(), res["scores"].tolist(), res["labels"].tolist()):
            b, sc = by_cls.setdefault(self.queries[label][0], ([], []))
            b.append(box); sc.append(score)
        return by_cls

    def detect(self, images: list[bytes]) -> list[Detection]:
        out = []
        for raw in images:
            kept: dict[str, list] = {}   # category -> [(box, score)] after threshold and NMS
            for cat, (boxes, scores) in self.predict(raw, 0.05).items():
                th = THRESHOLDS.get(cat, DEFAULT_THRESHOLD)
                idx = [k for k, sc in enumerate(scores) if sc >= th]
                if idx:
                    kept[cat] = [(boxes[idx[k]], scores[idx[k]]) for k in nms([boxes[k] for k in idx], [scores[k] for k in idx])]
            # A laptop's own keyboard is part of the laptop, not a separate keyboard to buy.
            if "keyboard_mouse" in kept and "laptop" in kept:
                kept["keyboard_mouse"] = [(b, s) for b, s in kept["keyboard_mouse"]
                                          if not any(_inside(b, lb) >= 0.6 for lb, _ in kept["laptop"])]
            # An occluded laptop screen often triggers monitor/TV queries on the same box: prefer laptop, and dedupe screen classes.
            if "laptop" in kept:
                for sc_cat in ("monitor_lcd", "monitor_crt", "tv_flat"):
                    if sc_cat in kept:
                        kept[sc_cat] = [(b, s) for b, s in kept[sc_cat]
                                        if not any(_iou(b, lb) >= 0.5 or _inside(b, lb) >= 0.7 for lb, _ in kept["laptop"])]
            screen_boxes = [(s, cat, b) for cat in ("monitor_lcd", "monitor_crt", "tv_flat") for b, s in kept.get(cat, [])]
            if len(screen_boxes) > 1:
                screen_boxes.sort(reverse=True)
                accepted: list[tuple[str, list]] = []
                for s, cat, b in screen_boxes:
                    if all(_iou(b, ab) < 0.5 for _, ab in accepted):
                        accepted.append((cat, b))
                    else:
                        kept[cat] = [(kb, ks) for kb, ks in kept[cat] if kb != b]
            for cat, found in kept.items():
                if not found:
                    continue
                conf = sum(s for _, s in found) / len(found)
                if cat in UNRELIABLE:
                    conf = min(conf, 0.45)  # engine warns "please review" below 0.5
                out.append(Detection(category=cat, count=len(found), condition="unknown", confidence=round(conf, 3),
                                     note="count may be off: please confirm" if cat in UNRELIABLE else ""))
        return merge(out)
