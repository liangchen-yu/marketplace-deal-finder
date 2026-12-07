# marketplace-deal-finder

[![CI](https://github.com/liangchen-yu/marketplace-deal-finder/actions/workflows/ci.yml/badge.svg)](https://github.com/liangchen-yu/marketplace-deal-finder/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

Run your saved Facebook Marketplace searches for your area and get a short,
clickable list of listings worth checking by hand: **free items, big price
cuts, prices far under similar listings, and prices far under what the thing
costs new.**

![Example report from the bundled sample data](docs/report.png)

> [!WARNING]
> Meta's terms of service don't allow automated collection from Facebook.
> Using this tool can get your account rate limited, checkpointed or banned.
> It is built to keep that risk low (see [How it stays gentle](#how-it-stays-gentle)),
> but the risk is yours. Use it for yourself and don't publish what you collect.

## Quick start

```bash
git clone https://github.com/liangchen-yu/marketplace-deal-finder
cd marketplace-deal-finder
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e '.[browser]'
playwright install chromium

mpdeals demo      # see a report from made-up sample data, no Facebook needed
mpdeals init      # creates config.toml: set your area and searches
mpdeals login     # log in to Facebook once, by hand, in the window that opens
mpdeals scan      # run your searches and open the report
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

## The report

Each scan writes `reports/finds-<time>.html` and a `.csv`. In the page you can
filter by search, minimum score, free only, new since last scan, or title,
and sort by score, price, biggest cut, or most under the new price.

Raw cards are saved to `~/.mpdeals/data/snapshot-*.json`, so you can tune the
scoring without scanning again:

```bash
mpdeals rescore ~/.mpdeals/data/snapshot-20261207-180000.json -c config.toml --threshold 25
```

## Setting your area

Open Marketplace, choose your location, and look at the URL:
`facebook.com/marketplace/dublin/...` means `location = "dublin"`. Some places
show a long number instead, so use that. If a filter doesn't seem to apply, set the
search up by hand on Marketplace and paste the whole URL into `url`.

## How it stays gentle

- Uses your own login in a normal, visible browser. It stores no password and uses no hidden APIs.
- One search at a time, with random 3 to 8 second pauses and a few scrolls per search.
- Caps listings per search, and won't run more than once every 30 minutes.
- Only reads what's on screen. It never clicks into listings or messages anyone.

## Status

Early. The card parser and URL filters are based on how Marketplace looked in
late 2026 and will need fixing when Meta changes things. If a scan comes back
empty, please [open an issue](https://github.com/liangchen-yu/marketplace-deal-finder/issues/new/choose).
See [CONTRIBUTING.md](CONTRIBUTING.md) to help.

## License

[MIT](LICENSE)
