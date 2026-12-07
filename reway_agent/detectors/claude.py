"""Claude vision detector: structured inventory extraction via structured outputs (forced tool use is rejected by Sonnet 5.5)."""
import base64
from concurrent.futures import ThreadPoolExecutor
import io
import os
from typing import Literal

from PIL import Image
from pydantic import BaseModel, Field

from .base import Detector, merge
from ..catalog import devices
from ..schemas import Detection

MAX_SIDE = 1568


def _prep(img_bytes: bytes) -> dict:
    im = Image.open(io.BytesIO(img_bytes))
    im = im.convert("RGB")
    im.thumbnail((MAX_SIDE, MAX_SIDE))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=88)
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                         "data": base64.b64encode(buf.getvalue()).decode()}}


class ClaudeDetector(Detector):
    name = "claude"

    def __init__(self, model: str | None = None):
        import anthropic  # lazy: only needed for this backend
        self.client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY
        self.model = model or os.getenv("REWAY_CLAUDE_MODEL", "claude-sonnet-5-5")

    def detect(self, images: list[bytes]) -> list[Detection]:
        cats = "\n".join(f"- {k}: {v['label']}" for k, v in devices()["categories"].items())
        Category = Literal[tuple(devices()["categories"])]  # enum in the JSON schema: model can't invent categories

        class Group(BaseModel):
            category: Category
            count: int = Field(ge=1, description="Units in this group; best estimate if stacked or partly hidden.")
            condition: Literal["working", "damaged", "unknown"] = Field(
                description="'damaged' only if visibly cracked/crushed/corroded/swollen; 'working' only if clearly intact; else 'unknown'.")
            confidence: float = Field(ge=0, le=1)
            note: str = Field(default="", description="Visible brand/model text or hazard remarks. Empty if none.")

        class Inventory(BaseModel):
            groups: list[Group]

        def _detect_one(img: bytes) -> list[Detection]:
            resp = self.client.messages.parse(
                model=self.model, max_tokens=4000, output_format=Inventory,
                messages=[{"role": "user", "content": [
                    _prep(img),
                    {"type": "text", "text": (
                        "You are the intake inspector at an e-waste recycling facility. List every group of electronic "
                        f"devices in this photo using only these categories:\n{cats}\n"
                        "Ignore non-electronic items. Do not invent items you cannot see. Be conservative with condition.")},
                ]}],
            )
            return [Detection(category=g.category, count=g.count, condition=g.condition,
                              confidence=g.confidence, note=g.note[:200])
                    for g in (resp.parsed_output.groups if resp.parsed_output else [])]

        # Run one call per photo concurrently to keep counts attributable while avoiding sequential latency.
        if len(images) <= 1:
            out = _detect_one(images[0]) if images else []
        else:
            with ThreadPoolExecutor(max_workers=min(4, len(images))) as pool:
                out = [d for group in pool.map(_detect_one, images) for d in group]
        return merge(out)
