from storymaker import library
from storymaker.renderer import font, render, wrap


def _story(**kw):
    s = {"layout": "panel", "bg": "teal", "kicker": "Slow Goa", "headline": "December light, slow mornings",
         "body": "Late breakfast on the veranda.\nNowhere to be.", "footer": "Link in bio"}
    s.update(kw)
    return s


def test_all_layouts_render_story_size(cfg):
    photo = library.photos(cfg)[0]["path"]
    logo = library.logo_path(cfg)
    for s in (_story(), _story(bg="white"), _story(bg="slate"), _story(layout="bleed")):
        im = render(s, photo, cfg, logo)
        assert im.size == (1080, 1920) and im.mode == "RGB"


def test_panel_background_colour(cfg):
    im = render(_story(bg="slate"), library.photos(cfg)[0]["path"], cfg)
    assert im.getpixel((10, 1900)) == (0x22, 0x28, 0x29)


def test_wrap_respects_width_and_newlines():
    f = font(700, 76)
    ls = wrap("A long headline that will certainly need to wrap onto more lines\nSecond", f, 960)
    assert len(ls) >= 3 and ls[-1] == "Second"
    assert all(f.getlength(l) <= 960 for l in ls)
