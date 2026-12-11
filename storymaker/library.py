"""The photo library: built-in starter photos + photos synced from the brand website."""
from __future__ import annotations

import json
import logging
from pathlib import Path

from . import claude
from .config import resolve
from .scraper import load_manifest

log = logging.getLogger(__name__)


def photos(cfg: dict) -> list[dict]:
    """Every usable photo as {id, name, desc, path, src}. `src` is the URL the web app serves."""
    out: list[dict] = []
    for i, p in enumerate(cfg["photos"].get("starter", [])):
        path = resolve(p["file"])
        if path.exists():
            out.append({"id": f"lib{i}", "name": p.get("name", path.stem), "desc": p.get("desc", ""),
                        "path": str(path), "src": "/files/" + p["file"], "source": "starter"})
    lib = resolve(cfg["photos"]["library_dir"])
    for rec in load_manifest(lib):
        if rec.get("kind") == "logo":
            continue
        path = resolve(rec["path"])
        if not path.exists():
            continue
        out.append({"id": "web-" + path.stem.split("-")[-1], "name": rec.get("name") or path.stem,
                    "desc": rec.get("desc", ""), "path": str(path),
                    "src": "/files/" + rec["path"].replace("\\", "/"), "source": "website",
                    "page": rec.get("page", "")})
    return out


def describe_new(cfg: dict, limit: int = 40) -> int:
    """Caption website photos with Claude so it can pick the right one for each story."""
    if not claude.available():
        log.info("ANTHROPIC_API_KEY not set: keeping alt-text descriptions.")
        return 0
    lib = resolve(cfg["photos"]["library_dir"])
    mf = lib / "manifest.json"
    if not mf.exists():
        return 0
    data = json.loads(mf.read_text(encoding="utf-8"))
    todo = [r for r in data["images"] if r.get("kind") != "logo" and not r.get("described")][:limit]
    done = 0
    for rec in todo:
        try:
            res = claude.ask_json(
                "This photo is from a holiday-villa brand's website. Reply with JSON only: "
                '{"name": "2-4 word label, e.g. Pool at dusk", "desc": "one factual sentence, max 30 words, '
                'describing what is in the photo, the light and the mood, and whether it is tall or wide"}. '
                f"Alt text, if any: {rec.get('alt', '')!r}",
                cfg, images=[claude.image_block_from_path(resolve(rec["path"]))], max_tokens=300)
            rec["name"] = str(res.get("name", rec.get("name", "")))[:40]
            rec["desc"] = str(res.get("desc", rec.get("desc", "")))[:300]
            rec["described"] = True
            done += 1
        except claude.ClaudeError as e:
            log.warning("could not describe %s: %s", rec["path"], e)
            if e.code in ("no_api_key", "bad_api_key", "rate_limited"):
                break
    mf.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return done


def logo_path(cfg: dict) -> Path | None:
    p = cfg["brand"].get("logo")
    if p and resolve(p).exists():
        return resolve(p)
    for rec in load_manifest(resolve(cfg["photos"]["library_dir"])):
        if rec.get("kind") == "logo" and resolve(rec["path"]).exists():
            return resolve(rec["path"])
    return None
