"""Minimal Claude (Anthropic Messages API) client with image support and loose JSON parsing."""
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

API_URL = "https://api.anthropic.com/v1/messages"


class ClaudeError(RuntimeError):
    def __init__(self, message: str, code: str = "error"):
        super().__init__(message)
        self.code = code


def api_key() -> str:
    """The key with stray spaces, line breaks and quotes from copy-paste removed."""
    return os.environ.get("ANTHROPIC_API_KEY", "").strip().strip("'\"").strip()


def available() -> bool:
    return bool(api_key())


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


def ask(prompt: str, cfg: dict, images: list[dict] | None = None, system: str | None = None,
        max_tokens: int | None = None, retries: int = 2) -> str:
    key = api_key()
    if not key:
        raise ClaudeError("Set ANTHROPIC_API_KEY to let Claude write stories.", "no_api_key")
    content = list(images or []) + [{"type": "text", "text": prompt}]
    body = {"model": cfg["claude"]["model"], "max_tokens": max_tokens or cfg["claude"]["max_tokens"],
            "messages": [{"role": "user", "content": content}]}
    if system:
        body["system"] = system
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    for attempt in range(retries + 1):
        try:
            r = requests.post(API_URL, headers=headers, json=body, timeout=120)
        except requests.RequestException as e:
            if attempt == retries:
                raise ClaudeError(f"Could not reach Claude: {e}", "network") from e
            time.sleep(2 * (attempt + 1))
            continue
        if r.status_code in (429, 500, 502, 503, 529) and attempt < retries:
            time.sleep(3 * (attempt + 1))
            continue
        if r.status_code >= 400:
            try:
                reason = r.json().get("error", {}).get("message", "")
            except ValueError:
                reason = r.text[:300]
            code = {401: "bad_api_key", 403: "bad_api_key", 429: "rate_limited"}.get(r.status_code, "api_error")
            if "credit balance" in reason.lower():
                code = "no_credit"
            elif r.status_code == 404 and "model" in reason.lower():
                code = "bad_model"
            hint = ""
            if code == "bad_api_key":
                hint = (f" The key in use starts with '{key[:10]}…' and is {len(key)} characters long; "
                        "a normal key starts with 'sk-ant-api03-'.")
            raise ClaudeError(f"Anthropic said ({r.status_code}): {reason}{hint}", code)
        data = r.json()
        return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
    raise ClaudeError("Claude did not answer.", "api_error")


def ask_json(prompt: str, cfg: dict, images: list[dict] | None = None, **kw):
    text = ask(prompt, cfg, images=images, **kw)
    data = parse_loose(text)
    if data is None:
        raise ClaudeError("Claude answered, but not in JSON.", "invalid_json")
    return data
