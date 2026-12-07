"""Chat-model access through OpenAI-compatible endpoints serving OPEN-WEIGHT models.

Providers (first available wins, or set REWAY_LLM=groq|hf):
  groq : GROQ_API_KEY, default model openai/gpt-oss-20b (open weights), https://api.groq.com/openai/v1
  hf   : HF_TOKEN, default Qwen/Qwen2.5-7B-Instruct via Hugging Face Inference Providers
Override the model with REWAY_LLM_MODEL. The agent only needs `chat(messages) -> str`, so any backend can be swapped in.
"""
import os
import time

import httpx

PROVIDERS = {
    "groq": {"key_env": "GROQ_API_KEY", "base": "https://api.groq.com/openai/v1", "model": "openai/gpt-oss-20b"},
    "hf": {"key_env": "HF_TOKEN", "base": "https://router.huggingface.co/v1", "model": "Qwen/Qwen2.5-7B-Instruct"},
}


class OpenAICompatChat:
    def __init__(self, provider: str, model: str | None = None, timeout: float = 60.0, retries: int = 3, json_mode: bool = False):
        cfg = PROVIDERS[provider]
        self.name, self.token = provider, os.getenv(cfg["key_env"], "")
        if not self.token:
            raise RuntimeError(f"{cfg['key_env']} is not set")
        self.model = model or os.getenv("REWAY_LLM_MODEL") or cfg["model"]
        self.url = os.getenv("REWAY_LLM_URL", cfg["base"]).rstrip("/") + "/chat/completions"
        self.timeout = timeout
        self.retries = retries
        self.json_mode = json_mode

    def chat(self, messages: list[dict]) -> str:
        body = {"model": self.model, "messages": messages, "temperature": 0.1, "max_tokens": 2000}
        if self.json_mode:
            body["response_format"] = {"type": "json_object"}
        if "gpt-oss" in self.model:
            body["reasoning_effort"] = "low"  # short reasoning keeps latency down; the task is simple extraction
        headers = {"Authorization": f"Bearer {self.token}"}
        for attempt in range(self.retries + 1):
            r = httpx.post(self.url, headers=headers, json=body, timeout=self.timeout)
            if r.status_code == 400 and ("reasoning_effort" in body or "response_format" in body):
                # Some open-weight models/providers reject optional parameters; drop and retry immediately.
                body.pop("reasoning_effort", None)
                body.pop("response_format", None)
                continue
            if r.status_code == 429 and attempt < self.retries:                  # free tiers rate-limit: wait as told, then retry
                try:
                    wait = float(r.headers.get("retry-after", 5))
                except ValueError:
                    wait = 5
                time.sleep(min(max(wait, 1), 25))
                continue
            break
        r.raise_for_status()
        return r.json()["choices"][0]["message"].get("content") or ""


class FallbackLLM:
    """Try several models in turn. Free tiers rate-limit per model, so moving to the next model beats waiting."""
    def __init__(self, models: list[OpenAICompatChat]):
        self.models = models
        self.name = "+".join(sorted({m.name for m in models}))
        self.model = models[0].model

    def chat(self, messages: list[dict]) -> str:
        last = None
        for m in self.models:
            try:
                return m.chat(messages)
            except httpx.HTTPStatusError as e:
                last = e
                if e.response.status_code not in (429, 500, 502, 503, 504):
                    raise
            except httpx.TransportError as e:
                last = e
        raise last


def groq_chain(models: list[str], json_mode: bool = False) -> FallbackLLM:
    """Groq models in order of preference, each retried once on a rate limit before moving on."""
    return FallbackLLM([OpenAICompatChat("groq", m, retries=1, json_mode=json_mode) for m in models])


def guard_score(text: str) -> float | None:
    """Prompt-injection probability from Meta's open Llama Prompt Guard 2 (on Groq). None when unavailable."""
    token = os.getenv("GROQ_API_KEY")
    if not token or os.getenv("REWAY_GUARD") == "off":
        return None
    try:
        r = httpx.post(PROVIDERS["groq"]["base"] + "/chat/completions", headers={"Authorization": f"Bearer {token}"}, timeout=10,
                       json={"model": "meta-llama/llama-prompt-guard-2-86m", "messages": [{"role": "user", "content": text[:2000]}]})
        r.raise_for_status()
        return float(r.json()["choices"][0]["message"]["content"])
    except Exception as e:
        print("guard unavailable:", repr(e)[:120])
        return None


class NoLLM:
    name = "none"

    def chat(self, messages):
        raise RuntimeError("No chat model configured: set GROQ_API_KEY or HF_TOKEN to enable the assistant")


def get_llm(name: str | None = None):
    name = (name or os.getenv("REWAY_LLM") or "").lower()
    if not name:
        name = next((p for p, c in PROVIDERS.items() if os.getenv(c["key_env"])), "none")
    return OpenAICompatChat(name) if name in PROVIDERS else NoLLM()
