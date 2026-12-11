import datetime as dt

from storymaker import ideas


def test_calendar_finds_upcoming_goa_events(cfg):
    events, season = ideas.calendar_events(cfg, dt.date(2026, 12, 11))
    names = [e["name"] for e in events]
    assert "Goa Liberation Day" in names and "Christmas Day" in names
    assert "Christmas" in season or "Festive" in season
    lib = next(e for e in events if e["name"] == "Goa Liberation Day")
    assert lib["days_away"] == 8 and lib["when"] == "in 8 days"


def test_calendar_wraps_into_new_year(cfg):
    events, _ = ideas.calendar_events(cfg, dt.date(2026, 12, 28))
    assert any(e["name"] == "New Year's Day" and e["start"] == "2027-01-01" for e in events)


def test_news_filter_blocks_unsafe_headlines(cfg, monkeypatch):
    rss = b"""<rss><channel>
      <item><title>Serendipity Arts Festival opens in Panaji - Herald</title><link>http://a</link></item>
      <item><title>Tourist killed in road accident - Times</title><link>http://b</link></item>
      <item><title>Minister announces new beach policy - X</title><link>http://c</link></item>
      <item><title>Serendipity Arts Festival opens in Panaji - Another paper</title><link>http://d</link></item>
    </channel></rss>"""

    class R:
        content = rss
        def raise_for_status(self): pass

    monkeypatch.setattr(ideas.requests, "get", lambda *a, **k: R())
    cfg["ideas"]["news_feeds"] = ["http://feed"]
    got = ideas.news(cfg)
    assert [n["title"] for n in got] == ["Serendipity Arts Festival opens in Panaji"]


def test_template_ideas_and_markdown(cfg, monkeypatch):
    monkeypatch.setattr(ideas, "weather", lambda c: {"place": "Assagao", "days": [
        {"date": "2026-12-11", "sky": "clear sky", "max_c": 33, "min_c": 21, "rain_chance": 0,
         "sunrise": "06:58", "sunset": "18:05"}]})
    res = ideas.generate(cfg, dt.date(2026, 12, 11))
    assert res["source"] == "templates" and len(res["ideas"]) == cfg["ideas"]["count"]
    assert all(i["request"] for i in res["ideas"])
    assert not any("(approx" in i["request"] for i in res["ideas"])
    j, m = ideas.save(res, cfg)
    md = m.read_text()
    assert "Goa Liberation Day" in md and "sunset 18:05" in md and "Paste into the studio" in md


def test_claude_ideas_used_when_key_set(cfg, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setattr(ideas, "weather", lambda c: None)
    monkeypatch.setattr(ideas.claude, "ask_json", lambda *a, **k: {"ideas": [
        {"title": "Liberation Day walk", "why_now": "19 Dec", "format": "3 stories", "request": "Three stories...",
         "sticker": "", "post_time": "9 am"}]})
    res = ideas.generate(cfg, dt.date(2026, 12, 11))
    assert res["source"] == "claude" and res["ideas"][0]["title"] == "Liberation Day walk"
