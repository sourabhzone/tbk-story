# Blue Kite Story Studio

Make finished Instagram stories (1080 × 1920) on request, using photos from the brand website, and get fresh story ideas every morning based on what's happening in Goa.

It has the same look and flow as The Blue Kite story studio: a teal request band, a photo tray, and finished stories in a row that you can edit, revise and download.

```
┌──────────────── web studio (storymaker serve) ────────────────┐
│ Ask for a story  →  Claude writes copy + picks photos          │
│ Today in Goa     →  weather · Goa calendar · news → ideas      │
│ Photos           →  starter set + synced from thebluekite.com  │
│ Stories          →  edit / revise / Download PNG / zip         │
└────────────────────────────────────────────────────────────────┘
        GitHub Actions: daily ideas 07:00 IST · weekly photo sync · stories on request
```

## Put it online (a web app your team opens by link)

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/sourabhzone/tbk-story)

1. Click the button and sign in to Render (a free account works).
2. Render asks for these values:
   - **one AI key** (the app uses whichever you fill in):
     - `OPENAI_API_KEY`: a ChatGPT API key from https://platform.openai.com/api-keys, or
     - `ANTHROPIC_API_KEY`: a Claude API key from https://console.anthropic.com
   - `STUDIO_PASSWORD`: the password your team will type to open the studio
3. Click **Apply**. After about 3 minutes you get a link like `https://tbk-story-studio.onrender.com`.
   Open it, type any user name and the password, and you're in.

When the app starts, it fetches photos from thebluekite.com by itself. To use a particular villa, paste its page link into **Fetch photos**: the app pulls that page's photos and ticks them for the next stories.

On Render's free plan the app sleeps after 15 minutes without visitors, so the first visit after a break takes about a minute to wake up. Choose the Starter plan if you want it always awake.

## Run it on your computer

```bash
git clone <this repo> && cd bluekite-story-studio
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e .
cp .env.example .env                                     # add your ANTHROPIC_API_KEY
storymaker sync                                          # pull photos from the website
storymaker serve                                         # open http://localhost:8000
```

Use either AI: set `OPENAI_API_KEY` (ChatGPT, default model `gpt-4o-mini`) or `ANTHROPIC_API_KEY` (Claude). Both are pay-as-you-go APIs, billed separately from ChatGPT Plus or Claude Pro subscriptions, so the account needs a little credit. Without a key, the studio still opens, shows today's Goa ideas (from built-in templates) and lets you lay out stories from the command line. Only the writing needs Claude.

## The web studio

| Section | What it does |
|---|---|
| **Request** | Type what the story is for, choose how many and the look (teal, white or slate panel, full-bleed, or a mix). Tick *Use what's happening in Goa today* to give Claude the day's weather, events and headlines. |
| **Today in Goa** | Weather in Assagao, upcoming Goa events, the season, safe local headlines, and 6 ideas. *Use this idea* fills in the request. The ideas also appear as chips under the request box. |
| **Photos** | The 5 starter villa photos plus everything fetched from the website. **Fetch photos** takes a page link (for example one villa) and adds its photos, already ticked. **Sync whole website** crawls up to 25 pages. You can also upload your own: uploads stay in the browser, and Claude only sees a small preview. |
| **Stories** | Each story is drawn in the browser. You can edit any line, change the layout, colour or photo, ask Claude for a change ("warmer", "shorter"), download a PNG, or download everything as a zip. |

Other hosts: run it with Docker (`docker build -t studio . && docker run -p 8000:8000 -e ANTHROPIC_API_KEY=... -e STUDIO_PASSWORD=... studio`) on any small server or a service such as Render, Railway or Fly.io. **Set `STUDIO_PASSWORD`** so only your team can use it.

## Command line

```bash
storymaker make "Three calm stories for Christmas week at the villa" --look mix
storymaker make "One story: monsoon is over, December light is here" --count 1 --look bleed --photos lib1
storymaker render --headline "December light, slow mornings" --kicker "Slow Goa" \
                  --body "Late breakfast on the veranda.\nNowhere to be." --footer "Link in bio" --photo lib0
storymaker ideas                 # today's ideas → ideas/YYYY-MM-DD.md + .json
storymaker ideas --render 2      # …and draft finished stories for the top 2
storymaker photos                # list photo ids
storymaker sync                  # crawl the website for new photos
```

PNGs are saved in `output/stories/<date>-<request>/`, with a `story.json` that holds the copy.

## Running it automatically on GitHub

Push the repo to GitHub, then add your key under **Settings → Secrets and variables → Actions → New repository secret** as `ANTHROPIC_API_KEY`.

| Workflow | When | What you get |
|---|---|---|
| **Daily Goa story ideas** | every day 07:00 IST (or *Run workflow*) | `ideas/<date>.md` committed, a GitHub issue with the ideas (so you get notified by email or in the app), and draft stories for the top 2 ideas as a downloadable artifact |
| **Make stories on request** | *Actions → Make stories on request → Run workflow*, type your request | a zip of finished PNGs under the run's *Artifacts* |
| **Sync photos from the brand website** | Mondays, or on demand | new photos committed to `assets/brand/` with Claude-written descriptions |
| **Tests** | every push | a green tick |

## How the pieces work

- **`storymaker/scraper.py`** crawls the brand site (it follows `robots.txt` and stays on the same domain, up to 25 pages). It collects `<img>`/`srcset`/lazy `data-src`, `og:image`, CSS backgrounds and JSON-LD product images, asks Shopify and WordPress CDNs for the largest version, skips icons and small images, and writes `assets/brand/manifest.json`.
- **`storymaker/library.py`** merges the starter photos and the website photos. Claude writes a one-line description of each new photo so it can pick the right one for each story.
- **`storymaker/stories.py`** holds the prompts. It sets the brand voice from `config.yaml`, never invents prices, dates or offers, and sends Claude small previews of the photos so it can see them.
- **`storymaker/renderer.py`** is a Pillow copy of the browser renderer, so stories from the CLI and from Actions look the same as stories from the web studio.
- **`storymaker/ideas.py`** gathers the day's signals: `data/goa_calendar.yaml`, the Open-Meteo forecast (no key needed), and Google News RSS for Goa. Headlines about crime, politics or tragedy are dropped (`ideas.blocked_words`). Claude, or the built-in templates when there's no key, turns the signals into ideas, each with a ready-to-paste request.

## Make it yours

- **`config.yaml`**: brand name, website, voice, colours, logo, starter photos, crawl limits, the location used for weather, news feeds and blocked words.
- **`data/goa_calendar.yaml`**: feasts and festivals. **Update the `dated:` section every year** (Carnival, Shigmo, Ganesh Chaturthi and Diwali move). Entries marked *approx* are typical windows, so check them.
- If photos are missing after a sync, the site may load images with JavaScript. Set `include_paths` to the villa pages, raise `max_pages`, or upload photos in the studio.

Fonts: Inter, © The Inter Project Authors, SIL Open Font License (`assets/fonts/OFL-Inter.txt`).
Check every story before posting: Claude only uses the facts you give it.
