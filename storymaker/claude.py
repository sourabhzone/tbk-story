"""AI client for story writing: Claude (Anthropic) or ChatGPT (OpenAI).

Whichever key is set is used:
  ANTHROPIC_API_KEY  ->  Claude   (model: claude.model in config.yaml, or ANTHROPIC_MODEL)
  OPENAI_API_KEY     ->  OpenAI   (model: openai.model in config.yaml, or OPENAI_MODEL)
If both are set, AI_PROVIDER=anthropic|openai picks one (default: anthropic).
Images are passed in Anthropic's block format and converted for OpenAI.
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import time
from pathlib import Path

import requests
from PIL import Image

ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
OPENAI_URL = "https://api.openai.com/v1/chat/completions"
API_URL = ANTHROPIC_URL  # kept for backwards compatibility


class ClaudeError(RuntimeError):
    def __init__(self, message: str, code: str = "error"):
        super().__init__(message)
        self.code = code


AIError = ClaudeError


def _clean(v: str | None) -> str:
    """Remove stray spaces, line breaks and quotes from a pasted key."""
    return (v or "").strip().strip("'\"").strip()


def provider() -> str | None:
    a, o = _clean(os.environ.get("ANTHROPIC_API_KEY")), _clean(os.environ.get("OPENAI_API_KEY"))
    want = os.environ.get("AI_PROVIDER", "").strip().lower()
    if want == "openai" and o:
        return "openai"
    if want == "anthropic" and a:
        return "anthropic"
    return "anthropic" if a else "openai" if o else None


def provider_name() -> str:
    return {"anthropic": "Claude", "openai": "ChatGPT"}.get(provider() or "", "AI")


def api_key() -> str:
    p = provider()
    return _clean(os.environ.get("OPENAI_API_KEY" if p == "openai" else "ANTHROPIC_API_KEY"))


def available() -> bool:
    return provider() is not None


def image_block_from_path(path: str | Path, max_side: int = 768) -> dict:
    im = Image.open(path).convert("RGB")
    im.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=80)
    return image_block_from_b64(base64.b64encode(buf.getvalue()).decode(), "image/jpeg")


def image_block_from_b64(data: str, media_type: str = "image/jpeg") -> dict:
    if data.startswith("data:"):
        head, data = data.split(",", 1)
        media_type = head[5:].split(";")[0] or media_type
    return {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": data}}


def parse_loose(text: str):
    """Pull the first JSON object/array out of a model reply."""
    if not text:
        return None
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if m:
        text = m.group(1)
    a = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=-1)
    b = max(text.rfind("}"), text.rfind("]"))
    if a < 0 or b < a:
        return None
    try:
        return json.loads(text[a:b + 1])
    except json.JSONDecodeError:
        return None


def _post(url: str, headers: dict, body: dict, retries: int, who: str) -> requests.Response:
    for attempt in range(retries + 1):
        try:
            r = requests.post(url, headers=headers, json=body, timeout=120)
        except requests.RequestException as e:
            if attempt == retries:
                raise ClaudeError(f"Could not reach {who}: {e}", "network") from e
            time.sleep(2 * (attempt + 1))
            continue
        if r.status_code == 429:
            if "insufficient_quota" in r.text or attempt >= 1:
                return r  # out of credit, or still limited after one polite wait
            try:
                wait = float(r.headers.get("retry-after") or r.headers.get("x-ratelimit-reset-requests", "20s").rstrip("s"))
            except ValueError:
                wait = 20.0
            if wait > 25:
                return r
            time.sleep(max(wait, 2.0))
            continue
        if r.status_code in (500, 502, 503, 529) and attempt < retries:
            time.sleep(3 * (attempt + 1))
            continue
        return r
    raise ClaudeError(f"{who} did not answer.", "api_error")


def _raise_for(r: requests.Response, key: str, who: str, key_hint: str):
    try:
        err = r.json().get("error", {})
        reason = err.get("message", "") if isinstance(err, dict) else str(err)
        etype = (err.get("code") or err.get("type") or "") if isinstance(err, dict) else ""
    except ValueError:
        reason, etype = r.text[:300], ""
    code = {401: "bad_api_key", 403: "bad_api_key", 429: "rate_limited"}.get(r.status_code, "api_error")
    low = (reason + " " + str(etype)).lower()
    if "credit balance" in low or "insufficient_quota" in low or "exceeded your current quota" in low:
        code = "no_credit"
    elif r.status_code == 404 and "model" in low:
        code = "bad_model"
    hint = ""
    if code == "bad_api_key":
        hint = (f" The key in use starts with '{key[:10]}…' and is {len(key)} characters long; "
                f"a normal key starts with '{key_hint}'.")
    raise ClaudeError(f"{who} said ({r.status_code}): {reason}{hint}", code)


def _ask_anthropic(prompt, cfg, images, system, max_tokens, retries, key) -> str:
    content = list(images or []) + [{"type": "text", "text": prompt}]
    body = {"model": cfg["claude"]["model"], "max_tokens": max_tokens or cfg["claude"]["max_tokens"],
            "messages": [{"role": "user", "content": content}]}
    if system:
        body["system"] = system
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    r = _post(ANTHROPIC_URL, headers, body, retries, "Anthropic")
    if r.status_code >= 400:
        _raise_for(r, key, "Anthropic", "sk-ant-api03-")
    data = r.json()
    return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")


def _ask_openai(prompt, cfg, images, system, max_tokens, retries, key, json_mode) -> str:
    content: list[dict] = []
    for b in images or []:
        src = b.get("source", {})
        content.append({"type": "image_url", "image_url": {
            "url": f"data:{src.get('media_type', 'image/jpeg')};base64,{src.get('data', '')}", "detail": "low"}})
    content.append({"type": "text", "text": prompt})
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": content}]
    model = os.environ.get("OPENAI_MODEL") or cfg.get("openai", {}).get("model", "gpt-4o-mini")
    body = {"model": model, "messages": messages,
            "max_completion_tokens": max_tokens or cfg.get("openai", {}).get("max_tokens", 4000)}
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    headers = {"Authorization": f"Bearer {key}", "content-type": "application/json"}
    r = _post(OPENAI_URL, headers, body, retries, "OpenAI")
    if r.status_code >= 400:
        _raise_for(r, key, "OpenAI", "sk-")
    choices = r.json().get("choices") or [{}]
    return (choices[0].get("message") or {}).get("content") or ""


def ask(prompt: str, cfg: dict, images: list[dict] | None = None, system: str | None = None,
        max_tokens: int | None = None, retries: int = 2, json_mode: bool = False) -> str:
    p = provider()
    if not p:
        raise ClaudeError("Add ANTHROPIC_API_KEY (Claude) or OPENAI_API_KEY (ChatGPT) to write stories.",
                          "no_api_key")
    key = api_key()
    if p == "openai":
        return _ask_openai(prompt, cfg, images, system, max_tokens, retries, key, json_mode)
    return _ask_anthropic(prompt, cfg, images, system, max_tokens, retries, key)


def ask_json(prompt: str, cfg: dict, images: list[dict] | None = None, **kw):
    text = ask(prompt, cfg, images=images, json_mode=True, **kw)
    data = parse_loose(text)
    if data is None:
        raise ClaudeError(f"{provider_name()} answered, but not in JSON.", "invalid_json")
    return data
