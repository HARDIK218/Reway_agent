import importlib.util
import os
from .base import Detector, merge  # noqa: F401


class NoDetector(Detector):
    """Used when no real backend is available. Never fabricate an inventory for a client-facing quote."""
    name = "none"

    def detect(self, images):
        raise RuntimeError("No photo-analysis backend configured (set ANTHROPIC_API_KEY, or install torch+transformers for owlv2)")


def get_detector(name: str | None = None) -> Detector:
    """Default: claude if ANTHROPIC_API_KEY exists, else vlm if a VLM key/URL is set,
    else owlv2 if torch+transformers are installed, else NoDetector.
    `mock` (fake output) only runs when asked for explicitly."""
    if not name:
        name = os.getenv("REWAY_DETECTOR")
    if not name:
        from .vlm import resolve_vlm_config
        if os.getenv("ANTHROPIC_API_KEY"):
            name = "claude"
        elif resolve_vlm_config() is not None:
            name = "vlm"
        elif all(importlib.util.find_spec(m) for m in ("torch", "transformers")):
            name = "owlv2"
        else:
            return NoDetector()
    name = name.lower()
    if name == "claude":
        from .claude import ClaudeDetector
        return ClaudeDetector()
    if name == "vlm":
        from .vlm import VLMDetector
        return VLMDetector()
    if name == "owlv2":
        from .owlv2 import OwlV2Detector
        return OwlV2Detector()
    if name == "mock":
        from .mock import MockDetector
        return MockDetector()
    raise ValueError(f"unknown detector '{name}' (use claude | vlm | owlv2 | mock)")
