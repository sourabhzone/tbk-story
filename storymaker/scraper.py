"""Crawl the brand website and download usable images into a local library.

Finds images from <img src/srcset/data-src>, <picture><source>, og:image /
twitter:image meta tags, JSON-LD product images and inline CSS backgrounds.
Keeps only images large enough for a 1080x1920 story and records them in
assets/brand/manifest.json so stories can pick images by keyword.
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import re
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib import robotparser
from urllib.parse import urldefrag, urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from PIL import Image

from .config import ROOT

log = logging.getLogger(__name__)

IMG_EXT = re.compile(r"\.(jpe?g|png|webp|avif)(\?|$)", re.I)
CSS_URL = re.compile(r"url\(\s*['\"]?([^'\")]+)['\"]?\s*\)", re.I)
SKIP_HINTS = ("sprite", "icon", "favicon", "placeholder", "spinner", "pixel",
              "badge", "payment", "1x1", "blank.")


@dataclass
class ImageRecord:
    url: str
    path: str
    width: int
    height: int
    page: str
    alt: str = ""
    kind: str = "image"          # image | og | logo | product
    keywords: list[str] = field(default_factory=list)
    name: str = ""
    desc: str = ""


def _best_from_srcset(srcset: str) -> str | None:
    best, best_w = None, -1.0
    # URLs may contain commas (e.g. Cloudflare's /cdn-cgi/image/width=630,fit=cover/...), so split only
    # on commas that follow a width/density descriptor.
    parts = re.split(r"(?<=\d[wx]),\s*|(?<=\d\.\d[wx]),\s*", srcset.strip()) if re.search(r"\d[wx]\s*,", srcset) \
        else [srcset]
    for part in parts:
        bits = part.strip().split()
        if not bits:
            continue
        url, w = bits[0], 0.0
        if len(bits) > 1:
            d = bits[1].lower()
            try:
                w = float(d[:-1]) * (1 if d.endswith("w") else 1000)
            except ValueError:
                w = 0.0
        if w >= best_w:
            best, best_w = url, w
    return best


def _upscale_cdn(url: str) -> str:
    """Ask common CDNs (Cloudflare, Shopify, WordPress, imgix) for the full-size image."""
    m = re.search(r".+?/(https?):/{1,2}(.+)$", url)                                       # an image URL wrapped
    if m and "/cdn-cgi/" in url or (m and "fit=" in url):                               # in a resizing URL
        url = f"{m.group(1)}://{m.group(2)}"
    """Ask common CDNs (Shopify, WordPress, Cloudinary, imgix) for a big version."""
    url = re.sub(r"_(\d{2,4}x\d{0,4}|\d{0,4}x\d{2,4})(?=\.(jpe?g|png|webp)(\?|$))", "", url)  # Shopify _400x
    url = re.sub(r"-\d{2,4}x\d{2,4}(?=\.(jpe?g|png|webp)(\?|$))", "", url)                  # WordPress -300x200
    url = re.sub(r"([?&])(w|width)=\d+", r"\1\2=2000", url)                                 # imgix / shopify ?width=
    return url


def _keywords(*texts: str) -> list[str]:
    words: set[str] = set()
    for t in texts:
        for w in re.split(r"[^a-z0-9]+", (t or "").lower()):
            if len(w) > 2 and not w.isdigit():
                words.add(w)
    return sorted(words)


class BrandScraper:
    def __init__(self, cfg: dict, out_dir: Path):
        self.cfg = cfg
        self.sc = cfg["scraper"]
        self.base = cfg["brand"]["website"].rstrip("/")
        if not self.base:
            raise ValueError("Set brand.website in config.yaml (or BRAND_WEBSITE env var).")
        self.host = urlparse(self.base).netloc.lower().removeprefix("www.")
        self.out = Path(out_dir)
        self.page_titles: dict[str, str] = {}
        self.out.mkdir(parents=True, exist_ok=True)
        self.session = requests.Session()
        self.session.headers["User-Agent"] = self.sc["user_agent"]
        self.robots = None
        if self.sc.get("respect_robots_txt", True):
            self.robots = robotparser.RobotFileParser()
            try:
                r = self.session.get(urljoin(self.base + "/", "/robots.txt"), timeout=10)
                self.robots.parse(r.text.splitlines() if r.ok else [])
            except requests.RequestException:
                self.robots.parse([])

    # ---------------------------------------------------------------- helpers
    def _allowed(self, url: str) -> bool:
        p = urlparse(url)
        if p.scheme not in ("http", "https"):
            return False
        if p.netloc.lower().removeprefix("www.") != self.host:
            return False
        if any(x in p.path for x in self.sc.get("exclude_paths", [])):
            return False
        inc = self.sc.get("include_paths") or []
        if inc and p.path not in ("", "/") and not any(x in p.path for x in inc):
            return False
        if self.robots and not self.robots.can_fetch(self.sc["user_agent"], url):
            return False
        return True

    def _fetch(self, url: str) -> requests.Response | None:
        try:
            r = self.session.get(url, timeout=20)
            r.raise_for_status()
            return r
        except requests.RequestException as e:
            log.warning("fetch failed %s: %s", url, e)
            return None

    # ---------------------------------------------------------------- parsing
    def extract(self, html: str, page_url: str) -> tuple[list[tuple[str, str, str]], list[str]]:
        """Return ([(img_url, alt, kind)], [links]) for one page."""
        soup = BeautifulSoup(html, "html.parser")
        found: list[tuple[str, str, str]] = []
        title = soup.title.get_text(strip=True) if soup.title else ""
        m = re.search(r"\bat\s+(.+?)\s+in\s+([A-Z][\w ]+?)(?:,|\s+By\b|$)", title)
        name = (f"{m.group(1)}, {m.group(2)}" if m else re.split(r"\s+[|–]\s+", title)[0].strip())
        self.page_titles[page_url] = re.sub(r"\s+by\s+the\s+blue\s+kite\b", "", name, flags=re.I)[:60]

        def add(u: str | None, alt: str = "", kind: str = "image"):
            if not u or u.startswith("data:"):
                return
            u = urljoin(page_url, u.strip())
            if any(h in u.lower() for h in SKIP_HINTS):
                return
            found.append((u, alt or title, kind))

        og = [m.get("content") for prop in ("og:image", "og:image:secure_url", "twitter:image")
              for m in soup.find_all("meta", attrs={"property": prop}) + soup.find_all("meta", attrs={"name": prop})]

        for img in soup.find_all("img"):
            alt = img.get("alt", "")
            src = None
            for attr in ("srcset", "data-srcset"):
                if img.get(attr):
                    src = _best_from_srcset(img[attr])
                    break
            src = src or img.get("data-src") or img.get("data-original") or img.get("data-lazy-src") or img.get("src")
            cls = " ".join(img.get("class", [])).lower()
            kind = "logo" if ("logo" in cls or "logo" in alt.lower() or "logo" in (src or "").lower()) else "image"
            if kind == "logo" and src:
                found.append((urljoin(page_url, src), alt, "logo"))
            else:
                add(src, alt, kind)

        for source in soup.select("picture source[srcset]"):
            add(_best_from_srcset(source["srcset"]))

        for el in soup.select("[style*='url(']"):
            for u in CSS_URL.findall(el.get("style", "")):
                if IMG_EXT.search(u):
                    add(u)

        for script in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(script.string or "")
            except (json.JSONDecodeError, TypeError):
                continue
            stack = [data]
            while stack:
                node = stack.pop()
                if isinstance(node, list):
                    stack.extend(node)
                elif isinstance(node, dict):
                    name = node.get("name", "") if isinstance(node.get("name"), str) else ""
                    img = node.get("image")
                    for u in (img if isinstance(img, list) else [img]):
                        if isinstance(u, str):
                            add(u, name, "product")
                        elif isinstance(u, dict) and isinstance(u.get("url"), str):
                            add(u["url"], name, "product")
                    stack.extend(v for v in node.values() if isinstance(v, (dict, list)))

        labelled = {_upscale_cdn(u) for u, _, _ in found}
        for u in og:  # the page's share image, unless it is already in the list with a label
            if u and _upscale_cdn(urljoin(page_url, u)) not in labelled:
                add(u, title, "og")

        links = []
        for a in soup.find_all("a", href=True):
            u, _ = urldefrag(urljoin(page_url, a["href"]))
            if self._allowed(u):
                links.append(u.rstrip("/"))
        return found, links

    # ---------------------------------------------------------------- download
    def _download(self, url: str, alt: str, kind: str, page: str) -> ImageRecord | None:
        r = None
        for cand in dict.fromkeys([_upscale_cdn(url), url]):  # bigger CDN version first, then the original
            r = self._fetch(cand)
            if r is not None and r.headers.get("content-type", "image").startswith(("image", "application/octet")):
                url = cand
                break
            r = None
        if r is None:
            return None
        try:
            im = Image.open(io.BytesIO(r.content))
            im.load()
        except Exception:  # noqa: BLE001 - unsupported/broken image
            return None
        w, h = im.size
        if kind != "logo" and (w < self.sc["min_width"] or h < self.sc["min_height"]):
            return None
        digest = hashlib.sha1(r.content).hexdigest()[:16]
        ext = "png" if (im.mode in ("RGBA", "LA", "P") or kind == "logo") else "jpg"
        path = self.out / f"{kind}-{digest}.{ext}"
        if not path.exists():
            im.thumbnail((1600, 1600), Image.LANCZOS)  # big enough for 1080x1920 stories, small on disk
            if ext == "jpg":
                im.convert("RGB").save(path, "JPEG", quality=85)
            else:
                im.convert("RGBA").save(path, "PNG")
        fname = Path(urlparse(url).path).stem
        try:
            rel = str(path.resolve().relative_to(ROOT))
        except ValueError:
            rel = str(path)
        page_bit = urlparse(page).path.strip("/").split("/")[-1].replace("-", " ").title()
        place = self.page_titles.get(page) or page_bit or "home page"
        room = alt if alt and alt != place and len(alt) < 60 else ""
        name = (f"{place}: {room}" if room else place or fname)[:60]
        desc = (f"{room} at {place}" if room else f"Photo from {place}") + \
            f", from the brand website page {urlparse(page).path or '/'}. ({w}x{h}, {'tall' if h > w else 'wide'})"
        return ImageRecord(url=url, path=rel, width=w, height=h, page=page, alt=alt,
                           kind=kind, keywords=_keywords(alt, fname, urlparse(page).path),
                           name=name, desc=desc)

    # ---------------------------------------------------------------- crawl
    def run(self, start: str | None = None, max_pages: int | None = None) -> list[ImageRecord]:
        """Crawl from `start` (default: the home page). max_pages=1 fetches just that page."""
        start = (start or self.base).split("#")[0].rstrip("/") or self.base
        if start != self.base and not self._allowed(start):
            raise ValueError(f"{start} is not a page on {self.host} that the crawler may open.")
        limit = max_pages or self.sc["max_pages"]
        follow = True
        seeds = [start]
        if start == self.base and self.sc.get("sitemap") and max_pages is None:
            found = self.sitemap_pages()
            if found:
                seeds, follow = found[:limit], self.sc.get("follow_links", False)
                log.info("sitemap: %d matching pages, crawling %d", len(found), len(seeds))
        queue, seen_pages, seen_imgs = deque(seeds), set(), set()
        records: list[ImageRecord] = []
        digests: set[str] = set()
        while queue and len(seen_pages) < limit and len(records) < self.sc["max_images"]:
            page = queue.popleft()
            if page in seen_pages or (page not in seeds and not self._allowed(page)):
                continue
            seen_pages.add(page)
            r = self._fetch(page)
            if r is None or "html" not in r.headers.get("content-type", "text/html"):
                continue
            log.info("page %s", page)
            imgs, links = self.extract(r.text, page)
            for u, alt, kind in imgs:
                key = _upscale_cdn(u)
                if key in seen_imgs or len(records) >= self.sc["max_images"]:
                    continue
                seen_imgs.add(key)
                rec = self._download(u, alt, kind, page)
                if rec and Path(rec.path).name not in digests:
                    digests.add(Path(rec.path).name)
                    records.append(rec)
                time.sleep(0.1)  # be polite
            if follow:
                queue.extend(l for l in links if l not in seen_pages)
        self.save_manifest(records)
        return records

    def sitemap_pages(self) -> list[str]:
        """Pages from the sitemap that match scraper.page_pattern, in a different order each day."""
        import datetime as _dt
        import random
        r = self._fetch(urljoin(self.base + "/", self.sc.get("sitemap") if isinstance(self.sc.get("sitemap"), str)
                                else "/sitemap.xml"))
        if r is None:
            return []
        locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", r.text)
        pat = re.compile(self.sc.get("page_pattern") or ".")
        pages = [u for u in dict.fromkeys(locs) if pat.search(urlparse(u).path) and self._allowed(u)]
        random.Random(_dt.date.today().toordinal()).shuffle(pages)  # rotate villas day by day
        return pages

    def save_manifest(self, records: list[ImageRecord]) -> Path:
        mf = self.out / "manifest.json"
        old = {i["path"]: i for i in load_manifest(self.out)}
        rows = []
        for r in records:
            d = asdict(r)
            prev = old.pop(r.path, None)
            if prev and prev.get("described"):
                d.update(name=prev["name"], desc=prev["desc"], described=True)
            rows.append(d)
        rows.extend(v for v in old.values() if (ROOT / v["path"]).exists())  # keep older photos
        mf.write_text(json.dumps({"website": self.base, "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                  "images": rows}, indent=2), encoding="utf-8")
        return mf


def load_manifest(assets_dir: Path) -> list[dict]:
    mf = Path(assets_dir) / "manifest.json"
    if not mf.exists():
        return []
    return json.loads(mf.read_text(encoding="utf-8")).get("images", [])
