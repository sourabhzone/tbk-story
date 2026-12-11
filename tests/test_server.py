from fastapi.testclient import TestClient

from storymaker import server, stories


def _client(cfg, monkeypatch):
    monkeypatch.setattr(server, "load_config", lambda: cfg)
    return TestClient(server.app)


def test_page_config_and_photos(cfg, monkeypatch):
    c = _client(cfg, monkeypatch)
    assert "Make stories" in c.get("/").text
    conf = c.get("/api/config").json()
    assert conf["name"] == "The Blue Kite" and conf["prefix"] == "tbk" and conf["claude"] is False
    assert conf["logo"] == "/files/assets/logo_white.png"
    photos = c.get("/api/photos").json()["photos"]
    assert len(photos) == 5
    assert c.get(photos[0]["src"]).status_code == 200


def test_stories_without_api_key_explains(cfg, monkeypatch):
    r = _client(cfg, monkeypatch).post("/api/stories", json={"request": "Christmas at the villa", "use_goa": False})
    assert r.status_code == 503 and r.json()["detail"]["code"] == "no_api_key"


def test_stories_and_revise(cfg, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    seen = {}

    def fake(prompt, cfg, images=None, **kw):
        seen.setdefault("prompts", []).append(prompt)
        seen["images"] = len(images or [])
        if "Change it as asked" in prompt:
            return {"photo": "lib2", "layout": "panel", "bg": "white", "kicker": "Shorter", "headline": "Lunch, slowly"}
        return {"stories": [
            {"photo": "lib1", "layout": "bleed", "kicker": "Slow Goa", "headline": "The pool keeps its own time"},
            {"photo": "nope", "layout": "weird", "bg": "pink", "kicker": "Home", "headline": "Long lunch"},
            {"photo": "up1", "layout": "panel", "bg": "slate", "kicker": "Yours", "headline": "From the team"}]}

    monkeypatch.setattr(stories.claude, "ask_json", fake)
    c = _client(cfg, monkeypatch)
    tiny = "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAP"
    r = c.post("/api/stories", json={"request": "Three Christmas stories", "count": 3, "look": "mix",
                                     "use_goa": False, "photo_ids": ["lib1", "lib2"],
                                     "uploads": [{"id": "up1", "name": "Upload 1", "b64": tiny}]})
    assert r.status_code == 200, r.text
    s = r.json()["stories"]
    assert [x["photo"] for x in s] == ["lib1", "lib1", "up1"]       # unknown photo falls back to first allowed
    assert s[1]["layout"] == "panel" and s[1]["bg"] == "teal"       # bad values cleaned
    assert 'id "lib1"' in seen["prompts"][0] and 'id "lib0"' not in seen["prompts"][0]
    assert "Make exactly 3 stories" in seen["prompts"][0]

    r = c.post("/api/revise", json={"story": s[1], "change": "shorter"})
    assert r.json()["story"]["headline"] == "Lunch, slowly"


def test_ideas_endpoint_caches(cfg, monkeypatch):
    calls = []
    monkeypatch.setattr(server.ideas, "weather", lambda c: calls.append(1) or None)
    c = _client(cfg, monkeypatch)
    a = c.get("/api/ideas").json()
    b = c.get("/api/ideas").json()
    assert a["ideas"] and a == b and len(calls) == 1
    c.get("/api/ideas?refresh=1")
    assert len(calls) == 2


def test_password(cfg, monkeypatch):
    monkeypatch.setenv("STUDIO_PASSWORD", "kite")
    c = _client(cfg, monkeypatch)
    assert c.get("/api/config").status_code == 401
    assert c.get("/api/config", auth=("team", "kite")).status_code == 200


def test_fetch_one_page_from_brand_site(cfg, monkeypatch, site_url):
    cfg["brand"]["website"] = site_url
    c = _client(cfg, monkeypatch)
    r = c.post("/api/fetch-page", json={"url": site_url + "/goa/villas/la-selva/"})
    assert r.status_code == 200, r.text
    assert r.json()["found"] == 1 and len(r.json()["ids"]) == 1      # just that page: the garden photo
    ids = [p["id"] for p in c.get("/api/photos").json()["photos"]]
    assert r.json()["ids"][0] in ids
    bad = c.post("/api/fetch-page", json={"url": "https://other.example/villa"})
    assert bad.status_code == 400


def test_auto_sync_on_start(cfg, monkeypatch, site_url):
    cfg["brand"]["website"] = site_url
    monkeypatch.setenv("AUTO_SYNC", "1")
    monkeypatch.setattr(server, "load_config", lambda: cfg)
    server._auto_sync()
    assert server._sync_state["last"]["found"] == 4
    assert sum(p["source"] == "website" for p in server.library.photos(cfg)) == 3


def test_openai_key_is_used_when_set(cfg, monkeypatch):
    from storymaker import claude
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", ' "sk-proj-test" ')
    sent = {}

    class R:
        status_code = 200
        text = ""
        def json(self):
            return {"choices": [{"message": {"content": '{"stories":[{"photo":"lib0","layout":"panel",'
                                                         '"bg":"teal","kicker":"Slow Goa","headline":"Hello"}]}'}}]}

    def fake_post(url, headers=None, json=None, timeout=None):
        sent.update(url=url, headers=headers, body=json)
        return R()

    monkeypatch.setattr(claude.requests, "post", fake_post)
    c = _client(cfg, monkeypatch)
    assert c.get("/api/config").json()["ai"] == "ChatGPT"
    r = c.post("/api/stories", json={"request": "One story", "use_goa": False, "photo_ids": ["lib0"]})
    assert r.status_code == 200 and r.json()["stories"][0]["headline"] == "Hello"
    assert sent["url"].endswith("/chat/completions")
    assert sent["headers"]["Authorization"] == "Bearer sk-proj-test"           # trimmed
    assert sent["body"]["model"] == "gpt-4o-mini" and sent["body"]["response_format"]["type"] == "json_object"
    parts = sent["body"]["messages"][-1]["content"]
    assert parts[0]["type"] == "image_url" and parts[0]["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_openai_no_quota_message(cfg, monkeypatch):
    from storymaker import claude
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-proj-test")

    class R:
        status_code = 429
        text = '{"error":{"code":"insufficient_quota"}}'
        def json(self):
            return {"error": {"message": "You exceeded your current quota", "code": "insufficient_quota"}}

    monkeypatch.setattr(claude.requests, "post", lambda *a, **k: R())
    r = _client(cfg, monkeypatch).post("/api/stories", json={"request": "x", "use_goa": False})
    assert r.json()["detail"]["code"] == "no_credit"


def test_rate_limit_waits_once_then_explains(cfg, monkeypatch):
    from storymaker import claude
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-proj-test")
    calls, sleeps = [], []

    class R:
        status_code = 429
        text = '{"error":{"code":"rate_limit_exceeded"}}'
        headers = {"retry-after": "3"}
        def json(self):
            return {"error": {"message": "Rate limit reached for gpt-4o-mini: Limit 3, Used 3, Requested 1.",
                              "code": "rate_limit_exceeded"}}

    monkeypatch.setattr(claude.requests, "post", lambda *a, **k: calls.append(1) or R())
    monkeypatch.setattr(claude.time, "sleep", sleeps.append)
    r = _client(cfg, monkeypatch).post("/api/stories", json={"request": "x", "use_goa": False})
    d = r.json()["detail"]
    assert r.status_code == 429 and d["code"] == "rate_limited" and "Limit 3" in d["message"]
    assert len(calls) == 2 and sleeps == [3.0]          # one polite wait, then a clear error


def test_page_load_ideas_do_not_call_ai(cfg, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-proj-test")
    monkeypatch.setattr(server.ideas, "weather", lambda c: None)
    called = []
    monkeypatch.setattr(server.ideas, "with_claude", lambda *a: called.append(1) or [])
    c = _client(cfg, monkeypatch)
    assert c.get("/api/ideas").json()["source"] == "templates" and not called
    c.get("/api/ideas?refresh=1")
    assert called
