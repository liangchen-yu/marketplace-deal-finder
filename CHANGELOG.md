# Changelog

## 0.2.0

- Logged-out mode, now the default: no Facebook account needed. Reads only the
  first screen of each search and gets coverage by splitting searches into
  `price_bands` and `categories` slices, newest first. Logged-in mode stays
  available as `mode = "logged_in"`.
- `channel = "chrome"` uses an installed Chrome or Edge instead of Playwright's browser.
- Compare listings against what they cost new: your own `[[reference]]` prices
  in config, or eBay new-item prices through eBay's official API (optional, free key).
- Interactive report: filter by search, minimum score, free only, new only, title;
  sort by score, price, biggest cut or most under new price; dark mode.
- `mpdeals init` creates a starter config; clearer errors for config typos.
- Parser skips badges like "Just listed", and flags pending, sold and rental listings.
- CI on GitHub (tests and lint on Python 3.11 to 3.13), issue and PR templates.

## 0.1.0

- First version: scan saved Marketplace searches in your own browser, score
  free, price cuts and below-similar prices, HTML and CSV report.
