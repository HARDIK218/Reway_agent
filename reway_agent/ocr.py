"""Read a device label/sticker photo into brand + model via Claude vision, OpenAI-compatible VLM, or Tesseract OCR."""
import base64
import io
import json
import os
import re
import shutil

import httpx
from PIL import Image

from .detectors.vlm import _prep_data_url, resolve_vlm_config
from .schemas import LabelInfo


def _prep(img: bytes) -> dict:
    im = Image.open(io.BytesIO(img)).convert("RGB")
    im.thumbnail((1568, 1568))
    buf = io.BytesIO(); im.save(buf, "JPEG", quality=90)
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(buf.getvalue()).decode()}}


class ClaudeLabelReader:
    name = "claude_vision"

    def __init__(self, model: str | None = None):
        import anthropic
        self.client = anthropic.Anthropic()
        self.model = model or os.getenv("REWAY_CLAUDE_MODEL", "claude-sonnet-5-5")

    def read(self, image: bytes) -> LabelInfo:
        resp = self.client.messages.parse(
            model=self.model, max_tokens=1000, output_format=LabelInfo,
            messages=[{"role": "user", "content": [_prep(image), {"type": "text", "text": (
                "This is a photo of a device label, sticker or screen. Read the brand and the exact model name/number "
                "(e.g. 'Dell Latitude 5420', 'Apple iPhone 12 A2403'). Set legible=false and leave fields empty if you "
                "cannot read a model with confidence. Do not guess. Ignore serial numbers.")}]}])
        return resp.parsed_output or LabelInfo()


BRANDS = ["Dell", "HP", "Hewlett-Packard", "Lenovo", "ThinkPad", "Apple", "Samsung", "Acer", "Asus", "MSI", "Toshiba", "Huawei", "Xiaomi",
          "OnePlus", "Oppo", "Vivo", "Realme", "Motorola", "Nokia", "Sony", "LG", "Google", "Microsoft", "Cisco", "Juniper", "Netgear",
          "TP-Link", "D-Link", "Canon", "Epson", "Brother", "Ricoh", "Xerox", "APC", "Eaton", "Fujitsu", "Panasonic", "Philips"]
_LABELLED = re.compile(r"(?:model|type|product|mod\.?|m/n|p/n|part)\s*(?:no\.?|number|name)?\s*[:#\-]?\s*([A-Za-z0-9][A-Za-z0-9 \-/._]{2,40})", re.I)
_TOKEN = re.compile(r"\b(?=[A-Za-z0-9\-]*\d)[A-Za-z]{0,4}-?\d{3,}[A-Za-z0-9\-]*\b")
_SKIP = re.compile(r"serial|s/n|service tag|imei|mac|fcc|\bsn\b|made in|input|output|rated|date", re.I)


def parse_label_text(text: str) -> LabelInfo:
    """Pick brand and model out of raw OCR text. Heuristic: serial/IMEI/MAC lines are ignored on purpose."""
    lines = list(dict.fromkeys(ln.strip() for ln in text.splitlines() if ln.strip()))  # de-duplicate across OCR passes
    keep = [ln for ln in lines if not _SKIP.search(ln)]
    blob = "\n".join(keep)
    brand = next((b for b in BRANDS if re.search(rf"\b{re.escape(b)}\b", blob, re.I)), "")
    model = ""
    for ln in lines:                              # prefer explicit "Model: XYZ" lines (even though they may share a line with other words)
        if re.match(r"\s*(serial|s/n|service tag|imei)", ln, re.I):
            continue
        m = _LABELLED.search(ln)
        if m:
            model = re.split(r"\s{2,}|serial|s/n|service", m.group(1), flags=re.I)[0].strip(" -:._")
            if re.search(r"\d", model):
                break
            model = ""
    if not model:
        tokens = [t for ln in keep for t in _TOKEN.findall(ln)]
        model = tokens[0] if tokens else ""
    year_m = re.search(r"\b(20[0-2]\d)\b", blob)
    return LabelInfo(brand=brand, model=model[:80], year=int(year_m.group(1)) if year_m else None,
                     legible=bool(model), raw=blob[:300])


class TesseractLabelReader:
    """Open-source OCR (Tesseract, runs locally, no network). Needs the `tesseract` binary: brew install tesseract."""
    name = "tesseract"

    def read(self, image: bytes) -> LabelInfo:
        import pytesseract
        from PIL import ImageOps
        im = ImageOps.autocontrast(Image.open(io.BytesIO(image)).convert("L"))
        if max(im.size) < 1600:
            f = 1600 / max(im.size)
            im = im.resize((int(im.width * f), int(im.height * f)), Image.LANCZOS)
        text = "\n".join(pytesseract.image_to_string(im, config=f"--psm {p}") for p in (6, 11))
        return parse_label_text(text)


class VLMLabelReader:
    """Read a device label/sticker photo via any configured OpenAI-compatible VLM (Gemini, OpenAI, HF, Ollama)."""

    def __init__(self, provider: str | None = None, url: str | None = None, api_key: str | None = None, model: str | None = None):
        cfg = resolve_vlm_config()
        if not (url and model):
            if not cfg:
                raise RuntimeError("No VLM configured for OCR")
            p_name, p_url, p_key, p_model = cfg
            provider, url, api_key, model = provider or p_name, url or p_url, api_key or p_key, model or p_model
        self.name = f"vlm:{provider or 'vlm'}"
        self.url, self.api_key, self.model = url, api_key or "", model

    def read(self, image: bytes) -> LabelInfo:
        prompt = (
            "This is a photo of an electronic device label, sticker, or bezel/screen. "
            "Extract the brand and exact model name/number (e.g. 'Dell Latitude 5420', 'Apple iPhone 12 A2403'). "
            "Ignore serial numbers, service tags, IMEI, and MAC addresses. "
            "Set legible=false and leave brand/model empty if you cannot read a model clearly. "
            'Reply with ONLY valid JSON: {"brand": str, "model": str, "year": int|null, "legible": bool, "raw": str}'
        )
        body = {
            "model": self.model,
            "temperature": 0.1,
            "max_tokens": 500,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": _prep_data_url(image)}},
                {"type": "text", "text": prompt},
            ]}],
        }
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        r = httpx.post(self.url, headers=headers, json=body, timeout=30.0)
        if r.status_code == 400 and "response_format" in body:
            body.pop("response_format")
            r = httpx.post(self.url, headers=headers, json=body, timeout=30.0)
        r.raise_for_status()
        text = r.json()["choices"][0]["message"].get("content") or ""
        a, b = text.find("{"), text.rfind("}")
        if a < 0 or b <= a:
            return LabelInfo(raw=text[:300])
        try:
            raw = json.loads(text[a:b + 1])
            yr = raw.get("year")
            return LabelInfo(
                brand=str(raw.get("brand", ""))[:60],
                model=str(raw.get("model", ""))[:80],
                year=yr if isinstance(yr, int) and 1995 <= yr <= 2035 else None,
                legible=bool(raw.get("legible")) and bool(str(raw.get("model", "")).strip()),
                raw=str(raw.get("raw", ""))[:300],
            )
        except (json.JSONDecodeError, TypeError, ValueError):
            return LabelInfo(raw=text[:300])


class NoOcr:
    name = "none"

    def read(self, image: bytes) -> LabelInfo:
        raise RuntimeError("OCR unavailable: install tesseract or configure a VLM/Claude API key")


def get_reader(name: str | None = None):
    if not name:
        name = os.getenv("REWAY_OCR")
    if not name:
        if os.getenv("ANTHROPIC_API_KEY"):
            name = "claude"
        elif resolve_vlm_config() is not None:
            name = "vlm"
        else:
            name = "tesseract"
    name = name.lower()
    if name == "claude":
        return ClaudeLabelReader()
    if name == "vlm":
        return VLMLabelReader()
    if name == "tesseract":
        return TesseractLabelReader() if shutil.which("tesseract") else NoOcr()
    return NoOcr()


def read_document_text(image: bytes, prompt: str = "Transcribe all printed numbers, weights (gross, tare, net in kg), and slip/ticket numbers verbatim from this document photo.") -> str:
    """Read raw text from a weighbridge slip / receipt photo using the active OCR backend (dedicated prompt for VLM/Claude)."""
    rdr = get_reader()
    if isinstance(rdr, TesseractLabelReader):
        import pytesseract
        from PIL import ImageOps
        im = ImageOps.autocontrast(Image.open(io.BytesIO(image)).convert("L"))
        if max(im.size) < 1600:
            f = 1600 / max(im.size)
            im = im.resize((int(im.width * f), int(im.height * f)), Image.LANCZOS)
        return pytesseract.image_to_string(im, config="--psm 6")
    if isinstance(rdr, VLMLabelReader):
        body = {
            "model": rdr.model,
            "temperature": 0.0,
            "max_tokens": 500,
            "messages": [{"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": _prep_data_url(image)}},
                {"type": "text", "text": prompt},
            ]}],
        }
        headers = {"Authorization": f"Bearer {rdr.api_key}"} if rdr.api_key else {}
        r = httpx.post(rdr.url, headers=headers, json=body, timeout=30.0)
        r.raise_for_status()
        return r.json()["choices"][0]["message"].get("content") or ""
    if isinstance(rdr, ClaudeLabelReader):
        resp = rdr.client.messages.create(
            model=rdr.model, max_tokens=500,
            messages=[{"role": "user", "content": [_prep(image), {"type": "text", "text": prompt}]}],
        )
        return "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
    raise RuntimeError("OCR unavailable: install tesseract or configure a VLM/Claude API key")
