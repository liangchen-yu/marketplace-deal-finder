# marketplace-deal-finder (`mpdeals`)

Run your saved Facebook Marketplace searches for your area and get a short list
of listings worth checking by hand: free items, big price cuts, and things
priced well under similar listings.

It is a personal tool. It drives **your own** logged-in browser, slowly, and
only reads what you would see by scrolling yourself.

![Example report from the bundled sample data](docs/report.png)

## ⚠️ Read this first

Meta's terms of service do not allow automated collection from Facebook.
Using this tool can get your account rate limited, checkpointed, or banned.
To keep the risk low it:

- uses your own login in a normal visible browser (no passwords stored, no APIs)
- runs one search at a time with random 3-8 second pauses
- caps scrolls and listings per search, and refuses to run more than once every 30 minutes
- never messages sellers or clicks anything but scroll

Use it for yourself, keep runs small and rare, and don't publish the data you
collect. You are responsible for how you use it.

## How a listing is scored

| Signal | Points (default) |
| --- | --- |
| Free | +70 |
| Seller cut the price (card shows old price) | +0.9 per % cut, from 15% |
| Below the median of similar listings in the same scan | +0.9 per % under, from 30% |
| At or under your `deal_price` | +30 |
| Price dropped since your last scan | +20 |
| Words like "must go", "moving", "job lot", "bnib" | +3 to +12 |
| Placeholder prices (€1, €123, €1234) | -40 |
| "for parts", "broken", "swap" | -10 to -25 |
| "wanted", "looking for", "for rent" | -60 to -100 |

Listings scoring 35 or more are reported. "Similar" means titles that share
the same key words, with rare words (brands, models) counting more than
common ones (the search term itself). All weights live in
`src/mpdeals/score.py` (`WEIGHTS`) and are a first guess to tune.

## Install

```bash
git clone https://github.com/liangchen-yu/marketplace-deal-finder
cd marketplace-deal-finder
python -m venv .venv && source .venv/bin/activate
pip install -e '.[browser]'
playwright install chromium
```

Try the scoring without Facebook at all:

```bash
mpdeals demo
```

## Use

```bash
cp config.example.toml config.toml   # set your area and searches
mpdeals login                        # log in once in the window that opens
mpdeals scan                         # run searches, open the HTML report
```

Each scan writes `reports/finds-<time>.html` (cards you can click) and a
`.csv`. Raw cards are saved under `~/.mpdeals/data/` so you can re-tune the
scoring without scanning again:

```bash
mpdeals rescore ~/.mpdeals/data/snapshot-20261207-1800.json --threshold 25
```

### Setting your area

Open Marketplace, pick your location, and look at the URL:
`facebook.com/marketplace/dublin/...` means `location = "dublin"`. Some areas
show a long number instead; use that. If a filter doesn't seem to apply, set
the search up by hand on Marketplace and paste the whole URL into `url`.

## Status

Early version. The card parser and URL filters are based on how Marketplace
looked in late 2026 and may need fixing when Meta changes the page.
Run `pytest` before sending changes.

## License

MIT
