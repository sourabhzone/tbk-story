"""Daily story ideas from what's happening in Goa.

Signals gathered every morning:
  * the Goa calendar (data/goa_calendar.yaml): feasts, festivals, season markers
  * the weather forecast for the brand's area (Open-Meteo, no key needed)
  * local headlines from news RSS feeds, with crime/politics/tragedy filtered out
  * the season (monsoon, peak season, mango season...)
Claude turns those into on-brand ideas; without an API key, built-in templates are used.
Each idea carries a ready-to-paste `request` for the story studio.
"""
from __future__ import annotations

import datetime as dt
import html
import json
import logging
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import requests
import yaml

from . import claude
from .config import resolve
from .stories import voice

log = logging.getLogger(__name__)

WMO = {0: "clear sky", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "fog",
       51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain",
       65: "heavy rain", 80: "rain showers", 81: "heavy showers", 82: "violent showers",
       95: "thunderstorms", 96: "thunderstorms", 99: "thunderstorms"}


IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def today_ist() -> dt.date:
    """Goa's date, even on a UTC server such as GitHub Actions."""
    return dt.datetime.now(IST).date()


# ------------------------------------------------------------------ signals
def calendar_events(cfg: dict, today: dt.date) -> tuple[list[dict], str]:
    path = resolve(cfg.get("calendar", "data/goa_calendar.yaml"))
    data = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    ahead = cfg["ideas"]["lookahead_days"]
    out = []

    def consider(name, start, end, tags):
        end = end or start
        if end < today or (start - today).days > ahead:
            return
        days = (start - today).days
        when = "today" if start <= today <= end else ("tomorrow" if days == 1 else f"in {days} days")
        if start < today <= end:
            when = "on now"
        approx = "approx" in name.lower()
        out.append({"name": re.sub(r"\s*\([^)]*approx[^)]*\)", "", name, flags=re.I).strip(), "approx": approx,
                    "start": start.isoformat(), "end": end.isoformat(),
                    "days_away": max(days, 0), "when": when, "tags": tags or []})

    for ev in data.get("fixed", []):
        for year in (today.year, today.year + 1):
            m, d = map(int, ev["date"].split("-"))
            start = dt.date(year, m, d)
            end = None
            if ev.get("end"):
                em, ed = map(int, ev["end"].split("-"))
                end = dt.date(year if (em, ed) >= (m, d) else year + 1, em, ed)
            consider(ev["name"], start, end, ev.get("tags"))
    for ev in data.get("dated", []):
        start = dt.date.fromisoformat(str(ev["date"]))
        end = dt.date.fromisoformat(str(ev["end"])) if ev.get("end") else None
        consider(ev["name"], start, end, ev.get("tags"))
    out.sort(key=lambda e: e["days_away"])
    season = (data.get("seasons") or {}).get(today.month, "")
    return out, season


def weather(cfg: dict) -> dict | None:
    ic = cfg["ideas"]
    try:
        r = requests.get("https://api.open-meteo.com/v1/forecast", timeout=15, params={
            "latitude": ic["latitude"], "longitude": ic["longitude"], "timezone": "Asia/Kolkata",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunset,sunrise",
            "forecast_days": 3})
        r.raise_for_status()
        d = r.json()["daily"]
    except (requests.RequestException, KeyError, ValueError) as e:
        log.warning("weather unavailable: %s", e)
        return None
    days = []
    for i in range(len(d["time"])):
        days.append({"date": d["time"][i], "sky": WMO.get(d["weather_code"][i], "mixed"),
                     "max_c": round(d["temperature_2m_max"][i]), "min_c": round(d["temperature_2m_min"][i]),
                     "rain_chance": d["precipitation_probability_max"][i],
                     "sunrise": d["sunrise"][i][-5:], "sunset": d["sunset"][i][-5:]})
    return {"place": ic["city"], "days": days}


def news(cfg: dict, limit: int = 12) -> list[dict]:
    blocked = [w.lower() for w in cfg["ideas"].get("blocked_words", [])]
    seen, out = set(), []
    for url in cfg["ideas"].get("news_feeds", []):
        try:
            r = requests.get(url, timeout=15, headers={"User-Agent": "Mozilla/5.0 StoryStudio"})
            r.raise_for_status()
            root = ET.fromstring(r.content)
        except (requests.RequestException, ET.ParseError) as e:
            log.warning("feed failed %s: %s", url, e)
            continue
        for item in root.iter("item"):
            title = html.unescape(item.findtext("title") or "").strip()
            title = re.sub(r"\s+-\s+[^-]+$", "", title)  # drop " - Publisher"
            low = title.lower()
            key = re.sub(r"[^a-z]", "", low)[:60]
            if not title or key in seen or any(re.search(rf"\b{re.escape(w)}", low) for w in blocked):
                continue
            seen.add(key)
            out.append({"title": title, "link": item.findtext("link") or "", "date": item.findtext("pubDate") or ""})
    return out[:limit]


def gather(cfg: dict, today: dt.date | None = None) -> dict:
    today = today or today_ist()
    events, season = calendar_events(cfg, today)
    return {"date": today.isoformat(), "weekday": today.strftime("%A"), "season": season,
            "events": events, "weather": weather(cfg), "news": news(cfg)}


def context_text(sig: dict) -> str:
    """Short plain-text summary of today's signals, for prompts."""
    parts = [f"Today is {sig['weekday']} {sig['date']}. Season: {sig['season']}"]
    if sig.get("weather"):
        t = sig["weather"]["days"][0]
        parts.append(f"Weather in {sig['weather']['place']}: {t['sky']}, {t['min_c']}–{t['max_c']}°C, "
                     f"{t['rain_chance']}% chance of rain, sunset {t['sunset']}.")
    for e in sig.get("events", [])[:6]:
        parts.append(f"Event: {e['name']} ({e['when']}).")
    for n in sig.get("news", [])[:8]:
        parts.append(f"Headline: {n['title']}")
    return "\n".join(parts)


# ------------------------------------------------------------------ ideas
IDEA_SCHEMA = ('Reply with JSON only: {"ideas":[{"title":"short name","why_now":"one line: the Goa signal behind it",'
               '"format":"e.g. 3-story set, poll, countdown, quiz, this-or-that","request":"a complete request a '
               'marketing manager would type into the story studio, 1-2 sentences, naming the mood and how many stories",'
               '"sticker":"suggested Instagram sticker or empty","post_time":"best time today, e.g. 6:30 pm"}]}')


def with_claude(sig: dict, cfg: dict) -> list[dict]:
    n = cfg["ideas"]["count"]
    prompt = (f"{voice(cfg)}\n\nYou are planning today's Instagram stories. Here is what is happening in and around Goa:\n"
              f"{context_text(sig)}\n\nSuggest {n} story ideas for today. Mix: at least one tied to an upcoming event "
              "or the season, one tied to today's weather or light, one interactive (poll, quiz, this-or-that), and "
              "one about everyday life at the villas. Only use a headline if it is upbeat and safe for a hospitality "
              "brand; never touch politics, crime or tragedy. Do not invent prices or offers.\n" + IDEA_SCHEMA)
    r = claude.ask_json(prompt, cfg, max_tokens=2500)
    ideas = r.get("ideas", r) if isinstance(r, dict) else r
    return [i for i in ideas if isinstance(i, dict) and i.get("request")][:n]


def _plain(name: str) -> str:
    """'Serendipity Arts Festival, Panaji (approx)' -> 'Serendipity Arts Festival, Panaji'."""
    return re.sub(r"\s*\([^)]*\)", "", name).strip()


def with_templates(sig: dict, cfg: dict) -> list[dict]:
    """No API key: simple, reliable ideas from the same signals."""
    out = []
    for ev in sig["events"][:3]:
        e = {**ev, "name": _plain(ev["name"])}
        days = e["days_away"]
        if days >= 2:
            out.append({"title": f"Countdown: {e['name']}", "why_now": f"{e['name']} is {e['when']}.",
                        "format": "countdown + 2 stories", "sticker": "Countdown",
                        "request": f"Two calm stories counting down to {e['name']} ({e['when']}): what the days "
                                   f"before feel like from the villa, and a gentle nudge to plan the stay.",
                        "post_time": "7:00 pm"})
        else:
            out.append({"title": e["name"], "why_now": f"{e['name']} is {e['when']}.", "format": "3-story set",
                        "sticker": "", "request": f"Three stories for {e['name']}: how it feels in Goa today, "
                                                  f"a quiet moment at the villa, and a warm wish to our guests.",
                        "post_time": "9:00 am"})
    w = sig.get("weather")
    if w:
        t = w["days"][0]
        rainy = t["rain_chance"] >= 50
        out.append({"title": "Today's light" if not rainy else "Rain day at the villa",
                    "why_now": f"{t['sky']}, {t['max_c']}°C, sunset {t['sunset']}.", "format": "single story",
                    "sticker": "", "post_time": "5:30 pm" if not rainy else "11:00 am",
                    "request": (f"One story about today's weather in Goa ({t['sky']}, sunset at {t['sunset']}): "
                                + ("a lazy rainy afternoon indoors, books and chai." if rainy
                                   else "golden-hour by the pool, use a full-bleed photo."))})
    out.append({"title": "This or that", "why_now": sig["season"], "format": "poll", "sticker": "Poll",
                "request": "Two stories asking followers to choose: pool morning or beach morning? Keep it playful.",
                "post_time": "1:00 pm"})
    out.append({"title": "Slow Goa, everyday", "why_now": f"It's {sig['weekday']}.", "format": "single story",
                "sticker": "Question box",
                "request": f"A {sig['weekday']} story about the small pleasures of a villa stay: late breakfast, "
                           "the caretaker's chai, the sound of the garden.", "post_time": "10:00 am"})
    if sig["news"]:
        n0 = sig["news"][0]
        out.append({"title": "In Goa this week", "why_now": n0["title"], "format": "single story",
                    "sticker": "Link", "post_time": "6:00 pm",
                    "request": f"A short story pointing guests to something happening in Goa this week: "
                               f"\"{n0['title']}\". Keep it factual and light."})
    return out[: cfg["ideas"]["count"]]


def generate(cfg: dict, today: dt.date | None = None, use_claude: bool = True) -> dict:
    sig = gather(cfg, today)
    source = "templates"
    ideas: list[dict] = []
    if use_claude and claude.available():
        try:
            ideas, source = with_claude(sig, cfg), "claude"
        except claude.ClaudeError as e:
            log.warning("Claude ideas failed (%s), using templates", e)
    if not ideas:
        ideas = with_templates(sig, cfg)
    return {"date": sig["date"], "source": source, "signals": sig, "ideas": ideas}


def to_markdown(res: dict, cfg: dict) -> str:
    sig = res["signals"]
    md = [f"# Story ideas for {sig['weekday']}, {res['date']}", "",
          f"_{cfg['brand']['name']} · ideas by {res['source']}_", ""]
    if sig.get("weather"):
        t = sig["weather"]["days"][0]
        md.append(f"**Weather ({sig['weather']['place']}):** {t['sky']}, {t['min_c']}–{t['max_c']}°C, "
                  f"rain {t['rain_chance']}%, sunrise {t['sunrise']}, sunset {t['sunset']}  ")
    md.append(f"**Season:** {sig['season']}  ")
    if sig["events"]:
        md.append("**Coming up:** " + "; ".join(f"{e['name']} ({e['when']})" for e in sig["events"][:6]))
    md += ["", "## Ideas", ""]
    for i, idea in enumerate(res["ideas"], 1):
        md += [f"### {i}. {idea.get('title', '')}",
               f"- **Why now:** {idea.get('why_now', '')}",
               f"- **Format:** {idea.get('format', '')}" + (f" · sticker: {idea['sticker']}" if idea.get("sticker") else ""),
               f"- **Post at:** {idea.get('post_time', '')}",
               f"- **Paste into the studio:** {idea.get('request', '')}", ""]
    if sig["news"]:
        md += ["## Goa headlines checked", ""] + [f"- [{n['title']}]({n['link']})" for n in sig["news"][:8]] + [""]
    return "\n".join(md)


def save(res: dict, cfg: dict) -> tuple[Path, Path]:
    out = resolve(cfg["ideas"]["output_dir"])
    out.mkdir(parents=True, exist_ok=True)
    j, m = out / f"{res['date']}.json", out / f"{res['date']}.md"
    j.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    m.write_text(to_markdown(res, cfg), encoding="utf-8")
    (out / "latest.json").write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    return j, m


def load_today(cfg: dict) -> dict | None:
    p = resolve(cfg["ideas"]["output_dir"]) / f"{today_ist().isoformat()}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
