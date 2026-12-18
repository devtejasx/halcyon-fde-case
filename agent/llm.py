"""Minimal OpenAI-compatible chat client (no SDK needed).

DEFAULT: the local Ollama model, no API key and no internet needed.
    One-time setup (Ollama's default 4,096-token context silently cuts off the prompt, so use an 8k copy):
        ollama pull qwen2.5:7b
        printf "FROM qwen2.5:7b\nPARAMETER num_ctx 8192\n" > Modelfile && ollama create qwen2.5-7b-8k -f Modelfile

Override with environment variables only if you want another endpoint:
    LLM_BASE_URL   default http://localhost:11434/v1   (Ollama)
    LLM_API_KEY    default "ollama"                    (Ollama ignores it)
    LLM_MODEL      default qwen2.5-7b-8k
    LLM_TIMEOUT    seconds per request, default 600 (CPU inference is slow)

Keep the chat() signature: the agent depends on it.
"""
from __future__ import annotations
import json
import os
import time
import urllib.error
import urllib.request


DEFAULT_BASE_URL = "http://localhost:11434/v1"
DEFAULT_MODEL = "qwen2.5-7b-8k"


def settings() -> tuple[str, str, str]:
    """(base_url, api_key, model): local Ollama unless LLM_* variables say otherwise."""
    base = os.environ.get("LLM_BASE_URL") or DEFAULT_BASE_URL
    key = os.environ.get("LLM_API_KEY") or "ollama"
    model = os.environ.get("LLM_MODEL") or DEFAULT_MODEL
    return base.rstrip("/"), key, model


def chat(messages: list[dict], tools: list[dict] | None = None, temperature: float = 0.2,
         max_tokens: int | None = None) -> dict:
    """Send messages, return the assistant message dict: {"role":"assistant","content":..., "tool_calls":[...]}."""
    base, key, model = settings()
    body = {"model": model, "messages": messages, "temperature": temperature}
    if max_tokens:
        body["max_tokens"] = max_tokens
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"
    req = urllib.request.Request(f"{base}/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}",
                                          "User-Agent": "halcyon-agent/1.0"})  # some edges (Groq/Cloudflare) block urllib's default UA
    for attempt in range(6):
        try:
            with urllib.request.urlopen(req, timeout=float(os.environ.get("LLM_TIMEOUT", "600"))) as r:
                data = json.loads(r.read())
            msg = data["choices"][0]["message"]
            msg.setdefault("content", None)
            return msg
        except urllib.error.HTTPError as e:
            if e.code == 400 and attempt < 3:
                err = e.read()[:2000]
                if b"tool_use_failed" in err:      # the model wrote a malformed tool call: just ask again
                    continue
                raise RuntimeError(f"LLM HTTP 400: {err[:500]!r}") from e
            if e.code in (429, 500, 502, 503) and attempt < 5:
                ra = e.headers.get("retry-after") if e.headers else None
                time.sleep(min(30.0, float(ra)) if ra and ra.replace(".", "", 1).isdigit() else 3 * (attempt + 1))
                continue
            raise RuntimeError(f"LLM HTTP {e.code}: {e.read()[:500]!r}") from e
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt < 5:
                time.sleep(3 * (attempt + 1))
                continue
            raise RuntimeError(f"LLM unreachable: {e}") from e
    raise RuntimeError("LLM unreachable")
