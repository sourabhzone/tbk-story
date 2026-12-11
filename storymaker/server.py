"""The story studio web app (FastAPI).

Run:  storymaker serve            ->  http://localhost:8000
Set STUDIO_PASSWORD to protect it with a password when you host it.
"""
from __future__ import annotations

import hmac
import logging
import os
import re
import threading
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import claude, ideas, library, stories
from .config import ROOT, load_config, resolve
from .scraper import BrandScraper

log = logging.getLogger(__name__)
security = HTTPBasic(auto_error=False)


def auth(creds: HTTPBasicCredentials | None = Depends(security)):
    pw = os.environ.get("STUDIO_PASSWORD")
    if not pw:
        return
    if not creds or not hmac.compare_digest(creds.password.encode(), pw.encode()):
        raise HTTPException(401, "Password required", headers={"WWW-Authenticate": "Basic"})


@asynccontextmanager
async def lifespan(_app):
    threading.Thread(target=_auto_sync, daemon=True).start()  # defined below
    yield


app = FastAPI(title="Story Studio", dependencies=[Depends(auth)], lifespan=lifespan)
app.mount("/files/assets", StaticFiles(directory=ROOT / "assets"), name="assets")

_ideas_cache: dict = {}
_ideas_lock = threading.Lock()


class Upload(BaseModel):
    id: str
    name: str = "Upload"
    desc: str = "Photo uploaded by the team."
    b64: str = ""


class StoryRequest(BaseModel):
    request: str = Field(min_length=1, max_length=2000)
    count: int = Field(0, ge=0, le=5)
    look: str = "mix"
    use_goa: bool = True
    photo_ids: list[str] = []
    uploads: list[Upload] = []


class ReviseRequest(BaseModel):
    story: dict
    change: str = Field(min_length=1, max_length=500)
    uploads: list[Upload] = []


def _fail(e: claude.ClaudeError):
    status = 503 if e.code in ("no_api_key", "bad_api_key") else 429 if e.code == "rate_limited" else 502
    raise HTTPException(status, {"code": e.code, "message": str(e)})


def _upload_photos(ups: list[Upload]) -> list[dict]:
    out = []
    for u in ups:
        if u.b64 and not re.match(r"^data:image/(jpeg|png|webp);base64,", u.b64):
            u.b64 = ""  # not an image preview: Claude still gets the description
        out.append({"id": u.id, "name": u.name, "desc": u.desc, "b64": u.b64, "path": ""})
    return out


@app.get("/")
def index():
    return FileResponse(ROOT / "web" / "index.html")


@app.get("/api/config")
def get_config():
    cfg = load_config()
    lp = library.logo_path(cfg)
    rel = None
    if lp:
        try:
            rel = "/files/" + str(lp.resolve().relative_to(ROOT)).replace("\\", "/")
        except ValueError:
            rel = None
    name = cfg["brand"]["name"]
    prefix = "".join(w[0] for w in re.findall(r"[A-Za-z]+", name)).lower() or "story"
    return {"name": name, "handle": cfg["brand"].get("handle"), "colors": cfg["brand"]["colors"],
            "logo": rel, "prefix": prefix, "claude": claude.available(), "ai": claude.provider_name(), "website": cfg["brand"]["website"]}


@app.get("/api/photos")
def get_photos():
    cfg = load_config()
    return {"photos": [{k: p[k] for k in ("id", "name", "desc", "src", "source")} for p in library.photos(cfg)]}


@app.post("/api/stories")
def make_stories(req: StoryRequest):
    cfg = load_config()
    lib = library.photos(cfg)
    # The browser sends the photos that are allowed: ticked library ids plus ticked uploads.
    pool = [p for p in lib if p["id"] in set(req.photo_ids)] + _upload_photos(req.uploads)
    if not pool:
        pool = lib
    context = ""
    if req.use_goa:
        today = ideas.load_today(cfg) or _ideas_cache.get("data")
        if today:
            context = ideas.context_text(today["signals"])
    try:
        out = stories.write(req.request, pool, cfg, count=req.count, look=req.look, context=context)
    except claude.ClaudeError as e:
        _fail(e)
    return {"stories": out}


@app.post("/api/revise")
def revise_story(req: ReviseRequest):
    cfg = load_config()
    pool = library.photos(cfg) + _upload_photos(req.uploads)
    try:
        return {"story": stories.revise(req.story, req.change, pool, cfg)}
    except claude.ClaudeError as e:
        _fail(e)


@app.get("/api/ideas")
def get_ideas(refresh: int = 0):
    cfg = load_config()
    with _ideas_lock:
        today = ideas.today_ist().isoformat()
        if not refresh:
            if _ideas_cache.get("date") == today:
                return _ideas_cache["data"]
            saved = ideas.load_today(cfg)
            if saved:
                _ideas_cache.update(date=today, data=saved)
                return saved
        # Page loads use the built-in ideas; "Refresh ideas" asks the AI. Keeps the AI's limits for stories.
        res = ideas.generate(cfg, use_claude=bool(refresh))
        ideas.save(res, cfg)
        _ideas_cache.update(date=today, data=res)
        return res


_sync_lock = threading.Lock()
_sync_state: dict = {"running": False, "last": None, "error": None}


def _do_sync(cfg: dict, start: str | None = None, max_pages: int | None = None) -> dict:
    recs = BrandScraper(cfg, resolve(cfg["photos"]["library_dir"])).run(start=start, max_pages=max_pages)
    described = library.describe_new(cfg) if cfg["scraper"].get("describe_with_claude") else 0
    return {"found": len(recs), "described": described, "ids": ["web-" + r.path.rsplit("-", 1)[-1].split(".")[0]
                                                                for r in recs if r.kind != "logo"]}


class FetchPage(BaseModel):
    url: str = Field(min_length=8, max_length=500)


@app.post("/api/sync")
def sync_photos():
    """Crawl the whole brand website for photos."""
    if not _sync_lock.acquire(blocking=False):
        raise HTTPException(409, "A photo sync is already running. Try again in a minute.")
    _sync_state["running"] = True
    try:
        return _do_sync(load_config())
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    finally:
        _sync_state["running"] = False
        _sync_lock.release()


@app.post("/api/fetch-page")
def fetch_page(req: FetchPage):
    """Fetch the photos on one page of the brand website, e.g. a single villa."""
    cfg = load_config()
    url = req.url.strip()
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    if not _sync_lock.acquire(timeout=60):
        raise HTTPException(409, "A photo sync is running. Try again in a minute.")
    try:
        res = _do_sync(cfg, start=url, max_pages=1)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    finally:
        _sync_lock.release()
    if not res["found"]:
        raise HTTPException(404, "No usable photos found on that page. It may load its photos with JavaScript; "
                                 "upload them instead.")
    return res


@app.get("/api/sync")
def sync_status():
    return _sync_state


def _auto_sync():
    """On start-up, fetch the website photos once if the library has none (e.g. a fresh server)."""
    cfg = load_config()
    if not cfg["brand"].get("website") or os.environ.get("AUTO_SYNC", "1") == "0":
        return
    if any(p["source"] == "website" for p in library.photos(cfg)):
        return
    if not _sync_lock.acquire(blocking=False):
        return
    _sync_state["running"] = True
    try:
        _sync_state["last"] = _do_sync(cfg)
        _sync_state["error"] = None
    except Exception as e:  # noqa: BLE001 - never crash the app over a sync
        log.warning("auto sync failed: %s", e)
        _sync_state["error"] = str(e)
    finally:
        _sync_state["running"] = False
        _sync_lock.release()





@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):  # pragma: no cover
    log.exception("unhandled error on %s", request.url.path)
    return JSONResponse({"detail": {"code": "server_error", "message": str(exc)}}, status_code=500)

