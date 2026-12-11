"""Load config.yaml with defaults and environment overrides."""
from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent

DEFAULTS: dict[str, Any] = {
    "brand": {"name": "Your Brand", "website": "", "handle": "", "description": "",
              "voice": "warm and friendly", "audience": "",
              "colors": {"teal": "#168d9c", "sky": "#6bb3bc", "slate": "#222829", "white": "#ffffff"},
              "logo": ""},
    "photos": {"starter": [], "library_dir": "assets/brand"},
    "scraper": {"max_pages": 25, "min_width": 700, "min_height": 500, "max_images": 150,
                "include_paths": [], "exclude_paths": [], "respect_robots_txt": True,
                "user_agent": "StoryStudio/1.0", "describe_with_claude": True},
    "story": {"width": 1080, "height": 1920, "output_dir": "output/stories"},
    "ideas": {"count": 6, "lookahead_days": 21, "city": "Panaji", "latitude": 15.4909,
              "longitude": 73.8278, "news_feeds": [], "blocked_words": [], "output_dir": "ideas"},
    "claude": {"model": "claude-sonnet-5-5", "max_tokens": 4000},
    "openai": {"model": "gpt-4o-mini", "max_tokens": 4000},
    "calendar": "data/goa_calendar.yaml",
}


def _merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load_dotenv(path: Path = ROOT / ".env") -> None:
    """Read KEY=value lines from .env into the environment (existing variables win)."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            if v.strip() and k.strip() not in os.environ:
                os.environ[k.strip()] = v.strip().strip('"').strip("'")


def load_config(path: str | os.PathLike | None = None) -> dict[str, Any]:
    load_dotenv()
    path = Path(path or os.environ.get("STORY_CONFIG", ROOT / "config.yaml"))
    data = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    cfg = _merge(DEFAULTS, data or {})
    if os.environ.get("BRAND_WEBSITE"):
        cfg["brand"]["website"] = os.environ["BRAND_WEBSITE"]
    if os.environ.get("ANTHROPIC_MODEL"):
        cfg["claude"]["model"] = os.environ["ANTHROPIC_MODEL"]
    return cfg


def resolve(p: str | os.PathLike) -> Path:
    """Resolve a repo-relative path."""
    p = Path(p)
    return p if p.is_absolute() else ROOT / p
