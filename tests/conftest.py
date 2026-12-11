import functools
import http.server
import shutil
import threading
from pathlib import Path

import pytest

from storymaker.config import load_config

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def site_url():
    """Serve tests/fixtures/site on a local port (a fake brand website)."""
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(FIXTURES / "site"))
    handler.log_message = lambda *a, **k: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    """Config with a temporary photo library and output folders."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    c = load_config()
    c["photos"]["library_dir"] = str(tmp_path / "brand")
    c["story"]["output_dir"] = str(tmp_path / "stories")
    c["ideas"]["output_dir"] = str(tmp_path / "ideas")
    c["ideas"]["news_feeds"] = []
    c["scraper"]["describe_with_claude"] = False
    # requests must not use the machine's proxy for the local test site
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    yield c
    shutil.rmtree(tmp_path, ignore_errors=True)


@pytest.fixture(autouse=True)
def _no_auto_sync(monkeypatch):
    monkeypatch.setenv("AUTO_SYNC", "0")
