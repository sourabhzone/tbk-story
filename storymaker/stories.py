"""Ask Claude to write a set of stories (copy + photo + layout) for a request."""
from __future__ import annotations

import json

from . import claude

LAYOUTS = ("panel", "bleed")
BGS = ("teal", "white", "slate")


def voice(cfg: dict) -> str:
    b = cfg["brand"]
    return f"""You write Instagram stories for {b['name']} ({b.get('handle', '')}). {b.get('description', '').strip()}
Audience: {b.get('audience', '')}.
Voice: {b.get('voice', '').strip()}
Never invent facts: no prices, discounts, dates, event details or villa names unless the request gives them. If a fact is needed and missing, keep the line general.
Each story has: kicker (2 to 5 words, shown in a small pill), headline (max 60 characters, the main line), body (optional, max 120 characters, use \\n to split two short lines), footer (optional, max 30 characters, e.g. "Link in bio" or "DM us to book"; use only when the request is about booking).
Layouts: "panel" puts the photo in a rounded frame on a solid background (bg "teal", "white" or "slate"); "bleed" puts the photo full screen with text over a dark fade (best with a tall, calm photo; keep text short)."""


def schema(n: int) -> str:
    many = f"Make exactly {n} stories." if n else "Make as many stories as the request needs, 1 to 5 (default 3)."
    return ('Reply with JSON only, no prose: {"stories":[{"photo":"<photo id>","layout":"panel"|"bleed",'
            '"bg":"teal"|"white"|"slate","kicker":"","headline":"","body":"","footer":""}]}. '
            f"{many} Use a different photo for each story when you can, and pick the photo that fits each story's mood.")


def look_text(look: str) -> str:
    if look == "bleed":
        return 'Use layout "bleed" for every story.'
    if look in BGS:
        return f'Use layout "panel" with bg "{look}" for every story.'
    return "Vary the looks across the set."


def clean(s: dict, ids: list[str]) -> dict:
    st = lambda v: v.strip() if isinstance(v, str) else ""  # noqa: E731
    return {"photo": s.get("photo") if s.get("photo") in ids else ids[0],
            "layout": "bleed" if s.get("layout") == "bleed" else "panel",
            "bg": s.get("bg") if s.get("bg") in BGS else "teal",
            "kicker": st(s.get("kicker"))[:48], "headline": st(s.get("headline"))[:120],
            "body": st(s.get("body"))[:240], "footer": st(s.get("footer"))[:40]}


def pick_stories(r) -> list[dict]:
    if isinstance(r, list):
        return r
    if not isinstance(r, dict):
        return []
    if isinstance(r.get("stories"), list):
        return r["stories"]
    if isinstance(r.get("story"), dict):
        return [r["story"]]
    if r.get("headline"):
        return [r]
    for v in r.values():
        if isinstance(v, list) and v and isinstance(v[0], dict):
            return v
    return []


def _catalog(photos: list[dict], numbered: dict[str, int] | None = None) -> str:
    numbered = numbered or {}
    return "\n".join(f'- id "{p["id"]}": {p.get("desc") or p["name"]}'
                     + (f" (image {numbered[p['id']]})" if p["id"] in numbered else "") for p in photos)


def _images(photos: list[dict], max_images: int = 8) -> tuple[list[dict], dict[str, int]]:
    """Small previews so Claude can see the photos. Returns (blocks, {photo id: image number})."""
    blocks, numbered = [], {}
    for p in photos:
        if len(blocks) >= max_images:
            break
        try:
            if p.get("b64"):
                block = claude.image_block_from_b64(p["b64"])
            elif p.get("path"):
                block = claude.image_block_from_path(p["path"], 512)
            else:
                continue
        except Exception:  # noqa: BLE001 - a bad image should not block the request
            continue
        blocks.append(block)
        numbered[p["id"]] = len(blocks)
    return blocks, numbered


def write(request: str, photos: list[dict], cfg: dict, count: int = 0, look: str = "mix",
          context: str = "") -> list[dict]:
    if not photos:
        raise claude.ClaudeError("No photos available. Run `storymaker sync` or upload some.", "no_photos")
    imgs, numbered = _images(photos)
    prompt = (f"{voice(cfg)}\n\nAvailable photos:\n{_catalog(photos, numbered)}\n\n"
              + (f"What's happening in Goa right now (use only if relevant):\n{context}\n\n" if context else "")
              + f'Request from the marketing manager:\n"""{request}"""\n\n{look_text(look)}\n{schema(count)}')
    try:
        r = claude.ask_json(prompt, cfg, images=imgs)
    except claude.ClaudeError as e:
        if e.code not in ("api_error", "invalid_json") or not imgs:
            raise
        plain = prompt.replace(_catalog(photos, numbered), _catalog(photos))
        r = claude.ask_json(plain, cfg)  # retry without images
    ids = [p["id"] for p in photos]
    out = [clean(s, ids) for s in pick_stories(r) if isinstance(s, dict) and (s.get("headline") or s.get("kicker"))]
    if not out:
        raise claude.ClaudeError("Claude answered, but not in the story format. Try again.", "empty_stories")
    return out[:5]


def revise(story: dict, change: str, photos: list[dict], cfg: dict) -> dict:
    cur = {k: story.get(k, "") for k in ("photo", "layout", "bg", "kicker", "headline", "body", "footer")}
    prompt = (f"{voice(cfg)}\n\nAvailable photos:\n{_catalog(photos)}\n\n"
              f"Here is one story as JSON:\n{json.dumps(cur)}\n\nChange it as asked: \"\"\"{change}\"\"\"\n"
              "Keep everything else. Reply with JSON only: one story object with the same keys.")
    got = pick_stories(claude.ask_json(prompt, cfg, max_tokens=800))
    if not got:
        raise claude.ClaudeError("Claude answered, but not in the story format.", "empty_stories")
    return clean(got[0], [p["id"] for p in photos])
