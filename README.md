# marketplace-deal-finder

[![CI](https://github.com/liangchen-yu/marketplace-deal-finder/actions/workflows/ci.yml/badge.svg)](https://github.com/liangchen-yu/marketplace-deal-finder/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

Type what you're looking for, like **microphone**, and get the listings in your
area worth checking by hand: **free items, big price cuts, prices far under
similar listings, and prices far under what the thing costs new.**

![Example report from the bundled sample data](docs/report.png)

> [!WARNING]
> Meta's terms of service don't allow automated collection from Facebook.
> Using this tool can get your account rate limited, checkpointed or banned.
> It is built to keep that risk low (see [How it stays gentle](#how-it-stays-gentle)),
> and by default it doesn't use an account at all, but the risk is yours. Use it for yourself and don't publish what you collect.

## Quick start

You need [Python 3.11+](https://www.python.org/downloads/) and
[Git](https://git-scm.com/downloads). On Windows, tick **"Add python.exe to PATH"**
in the Python installer.

**Windows (PowerShell)**

```powershell
git clone https://github.com/liangchen-yu/marketplace-deal-finder
cd marketplace-deal-finder
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[browser]"
python -m playwright install chromium
mpdeals doctor
```

If `Activate.ps1` is blocked ("running scripts is disabled"), run this once and
then try again: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`

**macOS / Linux**

```bash
git clone https://github.com/liangchen-yu/marketplace-deal-finder
cd marketplace-deal-finder
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[browser]"
python -m playwright install chromium
mpdeals doctor
```

Then, on any system, just run:

```
mpdeals
```

It opens in your browser. The first time, it asks for your area once. Then type
what you want and press **Find deals**. `mpdeals demo` shows a report from made-up
sample data, with no Facebook needed.

`mpdeals doctor` checks everything (Python, browser, settings, optional extras)
and prints the exact command to fix anything missing. No Facebook account is
needed by default. Already have Chrome or Edge? Set `channel = "chrome"` (or
`"msedge"`) under `[browser]` and skip `playwright install chromium`.

Each new terminal: `cd` into the folder and activate again
(`.\.venv\Scripts\Activate.ps1` or `source .venv/bin/activate`) before using `mpdeals`.

## Searching

Type a word or two and press **Find deals**. You can also write:

- `free sofa`: only free listings
- `bike under 100`: nothing over €100

It looks at 5 Marketplace pages for those words, one at a time with pauses: the
newest listings, the free ones, then price ranges worked out from the prices it
saw (say €1 to €35, €35 to €80 and €80 up). Without an account, Facebook shows only
the first screen of each page, so narrow price ranges show far more listings than
one page does. That takes about a minute. Then you see the **good deals** first,
with **Everything** a click away, sorted by best deal or lowest price.

A browser window opens while it looks. Facebook asks visitors to log in there: you
don't need to, so leave it alone. mpdeals reads the listings Facebook already shows
and closes the window by itself. It never logs in for you or gets around that
message. If the window bothers you, click "Don't show this window next time" (or
turn it off in Settings). If searches then come back empty, turn it back on.

Searching the same words again within 10 minutes shows the same results instead of
asking Facebook again ("Look again now" asks anyway), recent searches are one click
away, and it stops at 60 Marketplace pages an hour to go easy on Facebook.

In a terminal, `mpdeals find microphone` does the same and opens the results.

## Settings

**Settings** (top right in the app, or `mpdeals settings`) has the few things most
people change: your area, how many pages each search looks at, whether you see the
browser window, and whether to use a Facebook account. Everything else is under
**Advanced**: saved searches for scanning on a schedule, new prices to compare with
and eBay, photo recognition, and storage. The page checks your changes before
saving and tells you what to fix.

The app only works on your own computer (it's served from 127.0.0.1) and stops when
you press Ctrl+C in the window where you started it. Settings are saved to
`config.toml`, and the previous version is kept as `config.toml.bak`. You can still
edit `config.toml` by hand if you prefer: `mpdeals init` creates a commented one.

## Logged out or logged in

| | `mode = "logged_out"` (default) | `mode = "logged_in"` |
| --- | --- | --- |
| Account | None | Yours, logged in once by hand with `mpdeals login` |
| What it reads | The first screen of each search (Facebook asks visitors to log in after that) | Several screens per search |
| How it covers more | Splits each search into narrow slices with `price_bands` and `categories`, newest first, and you run it regularly | Scrolling |
| Risk | No account at risk; Facebook may still block visitors from time to time | Your account could be rate limited or restricted |

Logged out, the tool reads only what Facebook shows before its login wall.
It never closes, hides or works around that wall. The search box splits each search
into price ranges by itself. Saved searches (Settings > Advanced) let you set the
slices yourself:

```toml
[[search]]
name = "Bikes Dublin"
location = "dublin"
query = "bike"
max_price = 600
price_bands = [0, 50, 150, 300]   # 4 slices: 0-50, 50-150, 150-300, 300-600
```

## What counts as a find

Every listing gets a score and plain-English reasons. 35 or more is a find.

| Signal | Points (default) |
| --- | --- |
| Free | +70 |
| Seller cut the price (Marketplace shows the old price) | +0.9 per % cut, from 15% |
| Below the median of similar listings in the same scan | +0.9 per % under, from 30% |
| Far under the new price elsewhere | +1.5 per % over 50%, from 55% under |
| At or under your `deal_price` for that search | +30 |
| Price dropped since your last scan | +20 |
| "must go", "moving", "job lot", "bnib"... | +3 to +12 |
| Placeholder prices (€1, €123, €1234) | -40 |
| "for parts", "broken", "swap" | -10 to -25 |
| Pending / sold / rentals | -50 to -100 |
| "wanted", "looking for" | -100 |

"Similar" means titles that share key words, with rare words (brands,
models) counting more than common ones. All weights are in `WEIGHTS` in
[`src/mpdeals/score.py`](src/mpdeals/score.py). They're starting values, so tune them to taste.

## Comparing with new prices

Used things normally sell for 50 to 70% of new, so only bigger gaps add
points. Smaller gaps still show as a note on the card. Two optional sources:

**Your own prices** in `config.toml`. Every word in `match` must be in the title:

```toml
[[reference]]
match = "dyson v11"
new_price = 449
source = "Argos"
```

**eBay new-item prices**, looked up automatically through eBay's official
Browse API. Create a free account at [developer.ebay.com](https://developer.ebay.com),
make an app, and put its Production keys in `config.toml` (or in
`EBAY_CLIENT_ID` / `EBAY_CLIENT_SECRET`):

```toml
[ebay]
enabled = true
client_id = "..."
client_secret = "..."
marketplace = "EBAY_IE"
```

It searches for the cleaned-up listing title, takes the median price of new
items, and caches results for a week. Marketplace titles are messy, so treat
these as ballparks.

## Filter by what the photo shows

Lots of sellers write "for sale" or "as pictured" and never choose a category.
Turn on a photo tagger and each saved photo gets a tag like `bicycle` or
`sofa`. You can then filter the report by it, or keep only matching listings
in a search:

```toml
[photos]
tagger = "clip"

[[search]]
name = "Free bikes, however they're listed"
location = "dublin"
category = "free"
photo_shows = ["bicycle"]
```

| Tagger | Install | Speed | Cost | Notes |
| --- | --- | --- | --- | --- |
| `clip` | `python -m pip install -e ".[photos]"`, about 1.5 GB, plus a one-off 600 MB model download | about 0.1 to 0.3 s per photo on a laptop CPU | Free | Runs offline, so photos stay on your computer. Good at broad categories, weaker at fine detail |
| `probe` | same as `clip` | same | Free | **Your own model**, trained on your labels. See [learn/](learn/README.md) |
| `claude` | `python -m pip install -e ".[claude]"`, small | about 1 to 3 s per photo | about $2 per 1,000 photos on Opus 5.5, or about 5 cents on Haiku 5.5 (`claude_model`) | Most accurate. Photos are sent to Anthropic. Sign in with `ant auth login` or set `ANTHROPIC_API_KEY` |

Costs are rough estimates for small (384 px) photos. Tags are cached, so each
photo is only tagged once. When a title is too vague to compare, the price
is compared with listings whose photos show the same thing.

The `clip` tagger compares each photo with six phrasings per category ("a photo of
sofa for sale.", "a close-up photo of sofa.", ...) and averages them, which is
steadier than a single sentence. Photos are tagged 16 at a time.

```
mpdeals tag         # tag photos saved by earlier scans too
mpdeals evaluate    # how often the tagger agrees with photos you labelled
```

`evaluate` needs a few labelled photos (`mpdeals label`, see below). It prints
accuracy, how often the tagger is sure enough to tag at all, each category's
accuracy, and the most common mix-ups. With the paid `claude` tagger, `tag` and
`evaluate` ask for `--yes` before sending photos.

## Train your own model

New to ML? [learn/README.md](learn/README.md) walks you through it in plain words:
label your saved photos with `mpdeals label`, export them with `mpdeals dataset`,
train a linear probe and fine-tune a small network on a CPU, and compare each
with off-the-shelf CLIP. Then switch the tool to `tagger = "probe"` to use your
own model.

## The report

Search box results open in the app, and are also saved as
`reports/find-<area>-<words>.html` and `.json`. Saved-search scans write a report:
each scan writes `reports/finds-<time>.html` and a `.csv`, and also copies the page
to `reports/latest.html`: bookmark that one. `mpdeals open` opens it again.

In the page you can filter by search, what the photo shows, minimum score, free
only, new since the last scan, or title, and sort by score, price, biggest cut,
most under the new price, or newest. Each listing shows when a scan first saw it.

Click ☆ to star a listing you want to keep an eye on, or ✕ to hide one you're
not interested in. The browser remembers both, so they carry over to the next
report. Use "Starred only" and "Show hidden" to find them again.

Raw cards are saved to `~/.mpdeals/data/snapshot-*.json`, so you can tune the
scoring without scanning again:

```bash
mpdeals rescore ~/.mpdeals/data/snapshot-20261207-180000.json -c config.toml --threshold 25
```

## Scan regularly

Good deals go fast, and in logged-out mode each search only reads its first screen,
so scanning every couple of hours catches more than one long scan. This runs your
saved searches: add them in the app under Settings > Advanced first.

**While a window is open:**

```
mpdeals watch --every 120 --quiet-hours 23-7
```

It scans about every 2 hours (a few minutes either way, never more often than
`min_minutes_between_runs`), skips 23:00 to 07:00, and opens the report when there's
something new. Press Ctrl+C to stop.

**In the background:** `mpdeals schedule --every 120` prints a command for Windows
Task Scheduler (PowerShell) or a cron line on macOS/Linux. It only prints it: paste
it yourself if you want it. Scheduled scans write `reports/latest.html` and append
to `reports/scan.log`. On Windows they run while you're logged in, and a browser
window appears during each scan. cron has no screen, so set `headless = true`
under `[browser]` there.

Any scan can keep a log: `mpdeals scan --log reports/scan.log`.

## When a search comes back empty

The app says why, and "How it searched" under the results lists each Marketplace
page it read, with a link to open it on Facebook yourself. Saved-search scans print
the same in the terminal: each page prints a status line, such as `[Bikes Dublin [0-150]] 18 listings, 12 new
photos`, or with a reason when it found nothing: `... 0 listings, 0 new photos
(login_wall: A login wall covers the page and no listings were visible.)`. When a
page shows nothing, mpdeals saves what the browser saw in
`~/.mpdeals/data/debug/`: a screenshot (`.png`), the page (`.html`) and what it
detected (`.json`). `mpdeals scan --debug` saves them for every page.

- **Login wall, nothing visible**: normal now and then when logged out. Try fewer
  or narrower searches, or scan less often. mpdeals never tries to get around it.
- **No listing links found**: check the screenshot. If listings are visible there,
  Marketplace changed its layout: please
  [open an issue](https://github.com/liangchen-yu/marketplace-deal-finder/issues/new/choose)
  and attach the `.json` (and the `.html` only from logged-out mode: in logged-in
  mode it can contain your name).

## Setting your area

Open Marketplace, choose your location, and look at the URL:
`facebook.com/marketplace/dublin/...` means your area is `dublin`. Some places show a
long number instead, so use that. The app takes either, or the whole address pasted
in. For saved searches it's their `location`. If a filter doesn't seem to apply, set
the search up by hand on Marketplace and paste the whole URL into `url`.

## How it stays gentle

- Needs no account by default. In logged-in mode it uses your own login in a normal
  browser, with no stored password and no hidden APIs.
- One page at a time, with random 3 to 8 second pauses. It never runs searches in parallel.
- The search box reads 5 pages per search, reuses results for 10 minutes and stops at
  60 pages an hour. Saved-search scans run at most once every 30 minutes.
- Only reads what's on screen. It never clicks into listings or messages anyone.

## Status

Early. The card parser and URL filters are based on how Marketplace looked in
late 2026 and will need fixing when Meta changes things. If a scan comes back
empty, please [open an issue](https://github.com/liangchen-yu/marketplace-deal-finder/issues/new/choose).
See [CONTRIBUTING.md](CONTRIBUTING.md) to help.

## License

[MIT](LICENSE)
