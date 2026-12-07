"""OpenAI-compatible Vision-Language Model detector (Gemini, OpenAI, HF Router, or local VLM).

Replaces box-only zero-shot counting when a VLM API key or local endpoint is configured,
enabling accurate recognition of partially occluded devices, lit screens (condition='working'),
brand/model text, and clutter rejection (notebooks, desks, cables).
"""
import base64
from concurrent.futures import ThreadPoolExecutor
import io
import json
import os
from typing import Literal

import httpx
from PIL import Image
from pydantic import BaseModel, Field, ValidationError

from .base import Detector, merge
from ..catalog import devices
from ..schemas import Detection

MAX_SIDE = 1568

VLM_PROVIDERS = {
    "gemini": {
        "key_env": "GEMINI_API_KEY",
        "url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "model": "gemini-2.5-flash",
    },
    "openai": {
        "key_env": "OPENAI_API_KEY",
        "url": "https://api.openai.com/v1/chat/completions",
        "model": "gpt-4o-mini",
    },
    "hf": {
        "key_env": "HF_TOKEN",
        "url": "https://router.huggingface.co/v1/chat/completions",
        "model": "Qwen/Qwen2.5-VL-7B-Instruct",
    },
}


def _prep_data_url(img_bytes: bytes) -> str:
    im = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    im.thumbnail((MAX_SIDE, MAX_SIDE))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=88)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def _extract_json(text: str) -> dict | None:
    a, b = text.find("{"), text.rfind("}")
    if a < 0 or b <= a:
        return None
    try:
        return json.loads(text[a:b + 1])
    except json.JSONDecodeError:
        return None


def resolve_vlm_config() -> tuple[str, str, str, str] | None:
    """Return (provider_name, chat_completions_url, api_key, model) or None if unconfigured."""
    custom_url = os.getenv("REWAY_VLM_URL", "").strip()
    if custom_url:
        url = custom_url.rstrip("/")
        if not url.endswith("/chat/completions"):
            url += "/chat/completions"
        return (
            "custom",
            url,
            os.getenv("REWAY_VLM_KEY", "local"),
            os.getenv("REWAY_VLM_MODEL", "qwen2.5-vl"),
        )
    pref = os.getenv("REWAY_VLM_PROVIDER", "").strip().lower()
    order = [pref] if pref in VLM_PROVIDERS else ["gemini", "openai", "hf"]
    for name in order:
        cfg = VLM_PROVIDERS[name]
        key = os.getenv(cfg["key_env"], "").strip()
        if key:
            return (
                name,
                cfg["url"],
                key,
                os.getenv("REWAY_VLM_MODEL", cfg["model"]),
            )
    return None


class VLMDetector(Detector):
    def __init__(self, provider: str | None = None, url: str | None = None, api_key: str | None = None, model: str | None = None):
        cfg = resolve_vlm_config()
        if not (url and model):
            if not cfg:
                raise RuntimeError("No VLM configured (set GEMINI_API_KEY, OPENAI_API_KEY, HF_TOKEN, or REWAY_VLM_URL)")
            p_name, p_url, p_key, p_model = cfg
            provider = provider or p_name
            url = url or p_url
            api_key = api_key or p_key
            model = model or p_model
        self.provider = provider or "vlm"
        self.name = f"vlm:{self.provider}"
        self.url = url
        self.api_key = api_key or ""
        self.model = model

    def detect(self, images: list[bytes]) -> list[Detection]:
        cats = "\n".join(f"- {k}: {v['label']}" for k, v in devices()["categories"].items())
        Category = Literal[tuple(devices()["categories"])]

        class Group(BaseModel):
            category: Category
            count: int = Field(ge=1, le=10000)
            condition: Literal["working", "damaged", "unknown"] = "unknown"
            confidence: float = Field(ge=0.0, le=1.0, default=0.8)
            note: str = Field(default="", max_length=200)

        class Inventory(BaseModel):
            groups: list[Group] = []

        prompt = (
            "You are an intake inspector at an e-waste recycling facility. "
            "List every group of electronic devices or appliances visible in this photo.\n"
            f"Use ONLY these category ids:\n{cats}\n\n"
            "Rules:\n"
            "- Look carefully at partially occluded laptops (e.g. a laptop screen behind a book/desk edge is a 'laptop', NOT a 'monitor_lcd').\n"
            "- Do NOT count a laptop's built-in keyboard/trackpad as 'keyboard_mouse', and ignore non-electronic items (notebooks, papers, pens, mugs).\n"
            "- Set condition='working' if the screen is visibly lit/running and undamaged, 'damaged' if cracked/broken/corroded, else 'unknown'.\n"
            "- Put any visible brand/model text (e.g. 'Dell') in 'note'.\n"
            "Reply with ONLY valid JSON: "
            '{"groups": [{"category": "...", "count": 1, "condition": "working|damaged|unknown", "confidence": 0.9, "note": ""}]}'
        )

        def _detect_one(img: bytes) -> list[Detection]:
            body = {
                "model": self.model,
                "temperature": 0.1,
                "max_tokens": 1200,
                "response_format": {"type": "json_object"},
                "messages": [{
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": _prep_data_url(img)}},
                        {"type": "text", "text": prompt},
                    ],
                }],
            }
            headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
            r = httpx.post(self.url, headers=headers, json=body, timeout=45.0)
            if r.status_code == 400 and "response_format" in body:
                body.pop("response_format")
                r = httpx.post(self.url, headers=headers, json=body, timeout=45.0)
            r.raise_for_status()
            text = r.json()["choices"][0]["message"].get("content") or ""
            raw = _extract_json(text)
            if not raw:
                return []
            try:
                inv = Inventory(**raw)
            except ValidationError:
                # Keep valid groups even if one malformed group slipped in.
                valid = []
                for g in raw.get("groups", []) if isinstance(raw.get("groups"), list) else []:
                    try:
                        valid.append(Group(**g))
                    except ValidationError:
                        continue
                inv = Inventory(groups=valid)
            return [
                Detection(
                    category=g.category,
                    count=g.count,
                    condition=g.condition,
                    confidence=g.confidence,
                    note=g.note[:200],
                )
                for g in inv.groups
            ]

        if len(images) <= 1:
            out = _detect_one(images[0]) if images else []
        else:
            with ThreadPoolExecutor(max_workers=min(4, len(images))) as pool:
                out = [d for group in pool.map(_detect_one, images) for d in group]
        return merge(out)
