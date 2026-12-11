from pathlib import Path

from storymaker import library
from storymaker.config import resolve
from storymaker.scraper import BrandScraper, _best_from_srcset, _upscale_cdn, load_manifest


def test_srcset_picks_largest():
    assert _best_from_srcset("/a.jpg 400w, /b.jpg 1200w, /c.jpg 800w") == "/b.jpg"
    assert _best_from_srcset("/a.jpg 1x, /b.jpg 2x") == "/b.jpg"


def test_cdn_upscale():
    assert _upscale_cdn("https://cdn.shopify.com/x/pool_400x.jpg?v=1") == "https://cdn.shopify.com/x/pool.jpg?v=1"
    assert _upscale_cdn("https://site.com/wp/pool-300x200.jpg") == "https://site.com/wp/pool.jpg"
    assert "width=2000" in _upscale_cdn("https://img.example.com/a.jpg?width=300")


def test_crawl_fake_brand_site(cfg, site_url):
    cfg["brand"]["website"] = site_url
    out = resolve(cfg["photos"]["library_dir"])
    recs = BrandScraper(cfg, out).run()
    kinds = sorted(r.kind for r in recs)
    names = {Path(r.url).name for r in recs}
    # og:image, srcset (largest), CSS background / JSON-LD on a linked page, and the logo
    assert {"veranda.jpg", "pool_1200x.jpg", "garden.jpg", "logo.png"} <= names
    assert "icon-cart.png" not in names           # icons are skipped
    assert kinds.count("logo") == 1
    pool = next(r for r in recs if r.url.endswith("pool_1200x.jpg"))
    assert pool.alt == "Private pool at La Zamora" and "pool" in pool.keywords
    assert len(load_manifest(out)) == len(recs)

    photos = library.photos(cfg)
    ids = [p["id"] for p in photos]
    assert ids[:5] == ["lib0", "lib1", "lib2", "lib3", "lib4"]   # starter photos first
    assert sum(p["source"] == "website" for p in photos) == 3   # logo is not a story photo
    assert all(p["src"].startswith("/files/") for p in photos)


def test_crawl_respects_excludes(cfg, site_url):
    cfg["brand"]["website"] = site_url
    s = BrandScraper(cfg, resolve(cfg["photos"]["library_dir"]))
    assert not s._allowed(site_url + "/checkout")
    assert not s._allowed("https://other.example/x")
    assert not s._allowed(site_url + "/private/page")       # robots.txt
    assert s._allowed(site_url + "/goa/villas/la-selva")


def test_srcset_with_commas_in_urls():
    s = ("https://cdn.x.com/cdn-cgi/image/format=auto,width=630,fit=cover/https://cdn.x.com/a.webp 630w, "
         "https://cdn.x.com/cdn-cgi/image/format=auto,width=1200,fit=cover/https://cdn.x.com/a.webp 1200w")
    best = _best_from_srcset(s)
    assert "width=1200" in best
    assert _upscale_cdn(best) == "https://cdn.x.com/a.webp"
    assert _upscale_cdn("https://site.com/goa/villas/fit=cover/https:/cdn.x.com/b.webp") == "https://cdn.x.com/b.webp"


def test_sitemap_mode_visits_only_matching_pages(cfg, site_url, tmp_path):
    sm = Path(__file__).parent / "fixtures" / "site" / "sitemap.xml"
    original = sm.read_text()
    sm.write_text(original.replace("SITE", site_url))
    try:
        cfg["brand"]["website"] = site_url
        cfg["scraper"].update(sitemap="/sitemap.xml", page_pattern="^/goa/villas/", follow_links=False, max_pages=5)
        recs = BrandScraper(cfg, resolve(cfg["photos"]["library_dir"])).run()
    finally:
        sm.write_text(original)
    assert [Path(r.url).name for r in recs] == ["garden.jpg"]          # only the villa page, not the home page
    assert recs[0].name.startswith("La Selva 09, Assagao")
    assert "La Selva 09, Assagao" in recs[0].desc
