"""Command line: storymaker <command>

  serve    run the web story studio (http://localhost:8000)
  sync     fetch photos from the brand website into the library
  photos   list the photo library
  make     ask Claude for stories and save them as PNGs
  render   lay out one story yourself (no Claude needed)
  ideas    today's story ideas from what's happening in Goa
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import sys
from pathlib import Path

from . import claude, ideas, library, stories
from .config import load_config, resolve
from .renderer import render, slug


def _out_dir(cfg: dict, out: str | None, sub: str = "") -> Path:
    d = Path(out) if out else resolve(cfg["story"]["output_dir"]) / (sub or ideas.today_ist().isoformat())
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_stories(items: list[dict], cfg: dict, out: Path, prefix: str = "story") -> list[Path]:
    photos = {p["id"]: p for p in library.photos(cfg)}
    logo = library.logo_path(cfg)
    paths = []
    for i, s in enumerate(items, 1):
        p = photos.get(s["photo"]) or next(iter(photos.values()))
        path = out / f"{prefix}-{i}-{slug(s.get('headline', ''))}.png"
        render(s, p["path"], cfg, logo).save(path, "PNG")
        paths.append(path)
    (out / f"{prefix}.json").write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")
    return paths


def cmd_serve(a, cfg):
    import uvicorn
    print(f"Story studio running on http://{a.host}:{a.port}")
    uvicorn.run("storymaker.server:app", host=a.host, port=a.port, reload=a.reload)


def cmd_sync(a, cfg):
    from .scraper import BrandScraper
    recs = BrandScraper(cfg, resolve(cfg["photos"]["library_dir"])).run()
    print(f"Found {len(recs)} usable images on {cfg['brand']['website']}")
    if not a.no_describe and cfg["scraper"].get("describe_with_claude"):
        n = library.describe_new(cfg)
        print(f"Claude described {n} new photos" if n else "No new photos described (no API key or nothing new)")


def cmd_photos(a, cfg):
    for p in library.photos(cfg):
        print(f"{p['id']:<22} {p['source']:<8} {p['name']:<28} {p['desc'][:70]}")


def cmd_make(a, cfg):
    pool = library.photos(cfg)
    if a.photos:
        want = set(a.photos.split(","))
        pool = [p for p in pool if p["id"] in want] or pool
    context = ""
    if not a.no_goa:
        today = ideas.load_today(cfg)
        context = ideas.context_text(today["signals"]) if today else ""
    items = stories.write(a.request, pool, cfg, count=a.count, look=a.look, context=context)
    out = _out_dir(cfg, a.out, ideas.today_ist().isoformat() + "-" + slug(a.request)[:30])
    for p in save_stories(items, cfg, out):
        print(p)


def cmd_render(a, cfg):
    photos = library.photos(cfg)
    photo = next((p for p in photos if p["id"] == a.photo), photos[0] if photos else None)
    if a.photo and Path(a.photo).exists():
        photo = {"id": "file", "path": a.photo}
    if not photo:
        sys.exit("No photos. Run `storymaker sync` or pass --photo path/to/image.jpg")
    s = {"layout": a.layout, "bg": a.bg, "kicker": a.kicker, "headline": a.headline,
         "body": a.body.replace("\\n", "\n"), "footer": a.footer}
    out = Path(a.out) if a.out else _out_dir(cfg, None, "manual") / f"{slug(a.headline)}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    render(s, photo["path"], cfg, library.logo_path(cfg)).save(out, "PNG")
    print(out)


def cmd_ideas(a, cfg):
    day = dt.date.fromisoformat(a.date) if a.date else None
    res = ideas.generate(cfg, day, use_claude=not a.no_claude)
    j, m = ideas.save(res, cfg)
    print(m.read_text(encoding="utf-8") if not a.quiet else m)
    if a.render and claude.available():
        out = _out_dir(cfg, None, res["date"] + "-drafts")
        for i, idea in enumerate(res["ideas"][: a.render], 1):
            try:
                items = stories.write(idea["request"], library.photos(cfg), cfg,
                                      context=ideas.context_text(res["signals"]))
                for p in save_stories(items, cfg, out, prefix=f"idea{i}"):
                    print(p)
            except claude.ClaudeError as e:
                print(f"Could not draft idea {i}: {e}", file=sys.stderr)
    elif a.render:
        print("Skipping drafts: set ANTHROPIC_API_KEY to draft stories from ideas.", file=sys.stderr)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="storymaker", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", help="path to config.yaml")
    ap.add_argument("-v", "--verbose", action="store_true")
    sp = ap.add_subparsers(dest="cmd", required=True)

    s = sp.add_parser("serve", help="run the web studio")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s.add_argument("--reload", action="store_true")
    s.set_defaults(fn=cmd_serve)

    s = sp.add_parser("sync", help="fetch photos from the brand website")
    s.add_argument("--no-describe", action="store_true", help="skip Claude photo descriptions")
    s.set_defaults(fn=cmd_sync)

    sp.add_parser("photos", help="list the photo library").set_defaults(fn=cmd_photos)

    s = sp.add_parser("make", help="ask Claude for stories, save PNGs")
    s.add_argument("request", help='e.g. "Three calm stories for Christmas at the villa"')
    s.add_argument("--count", type=int, default=0, help="number of stories (0 = Claude decides)")
    s.add_argument("--look", default="mix", choices=["mix", "teal", "white", "slate", "bleed"])
    s.add_argument("--photos", help="comma-separated photo ids allowed (see `storymaker photos`)")
    s.add_argument("--no-goa", action="store_true", help="don't add today's Goa context")
    s.add_argument("--out", help="output folder")
    s.set_defaults(fn=cmd_make)

    s = sp.add_parser("render", help="lay out one story yourself")
    s.add_argument("--headline", required=True)
    s.add_argument("--kicker", default="")
    s.add_argument("--body", default="", help=r"use \n for a line break")
    s.add_argument("--footer", default="")
    s.add_argument("--layout", default="panel", choices=["panel", "bleed"])
    s.add_argument("--bg", default="teal", choices=["teal", "white", "slate"])
    s.add_argument("--photo", help="photo id or path to an image file")
    s.add_argument("--out", help="output PNG path")
    s.set_defaults(fn=cmd_render)

    s = sp.add_parser("ideas", help="today's story ideas from Goa")
    s.add_argument("--no-claude", action="store_true", help="use built-in templates only")
    s.add_argument("--render", type=int, default=0, metavar="N", help="also draft stories for the top N ideas")
    s.add_argument("--date", help="YYYY-MM-DD (default: today in Goa)")
    s.add_argument("--quiet", action="store_true")
    s.set_defaults(fn=cmd_ideas)

    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO if a.verbose else logging.WARNING, format="%(levelname)s %(message)s")
    cfg = load_config(a.config)
    try:
        a.fn(a, cfg)
    except claude.ClaudeError as e:
        sys.exit(f"Claude: {e}")


if __name__ == "__main__":
    main()
