# Changelog

## 0.2.0

- **The app**: run `mpdeals` and it opens in your browser with one search box. Type
  what you want ("microphone", "free sofa", "bike under 100"); it looks at 5
  Marketplace pages in your area (newest, free, then price ranges worked out from
  the prices it saw) and shows the good deals first, with everything else a click
  away. Your area is asked once. Progress shows page by page, with a plain note
  about the Facebook window (no need to log in, it closes by itself) and a link to
  stop showing it. Results for the same words are reused for 10 minutes, recent
  searches are one click away, and there's a gentle limit of 60 pages an hour.
  `mpdeals find WORDS` does the same in a terminal.
- Settings are shorter: area, pages per search, the browser window and the account
  choice up front; saved searches, new prices, photos and storage under Advanced.
  Saved searches are now optional.
- Clearer messages: a scan of saved searches says when they last ran and when to try
  again, and with no saved searches it points to the search box.
- Photo recognition never stops a search or scan: when it can't run (say its add-on
  isn't installed), it's skipped with a short note.
- The pages use one light look, so they stay readable in browsers that paint the
  page white behind a dark theme.
- Logged-out mode, now the default: no Facebook account needed. Reads only the
  first screen of each search and gets coverage by splitting searches into
  `price_bands` and `categories` slices, newest first. Logged-in mode stays
  available as `mode = "logged_in"`.
- Photo tagging: free local CLIP model, your own trained probe, or the Claude
  vision API. Use `photo_shows` to filter searches by what the photo shows, and a
  "Photo shows" filter in the report. Vague titles are compared by photo.
- Learn ML with your own data: `mpdeals label` (a local labelling page), `mpdeals
  dataset` (export ImageFolder train/val), and `learn/` beginner scripts (zero-shot
  vs linear probe vs fine-tuned MobileNet, CPU-friendly).
- Pictures: demo listings have sample drawings; scans save listing photos and
  embed them in reports, because Facebook photo links expire.
- `channel = "chrome"` uses an installed Chrome or Edge instead of Playwright's browser.
- Compare listings against what they cost new: your own `[[reference]]` prices
  in config, or eBay new-item prices through eBay's official API (optional, free key).
- Interactive report: filter by search, minimum score, free only, new only, title;
  sort by score, price, biggest cut or most under new price; dark mode.
- `mpdeals init` creates a starter config; clearer errors for config typos.
- Parser skips badges like "Just listed", and flags pending, sold and rental listings.
- CI on GitHub (tests and lint on Python 3.11 to 3.13), issue and PR templates.
- Sturdier scanning: listings are found three ways (links, their labels and photo
  text, and the listing data in the page), the EU cookie dialog is declined (or
  left alone with `cookie_banner = "leave"`), each page prints a status line with
  the reason when it finds nothing, and empty pages leave a debug snapshot in
  `data/debug/` (`scan --debug` for every page). One retry on a timeout,
  `max_pages_per_run` caps a run, and it stops early after 3 login walls with
  nothing visible. It never gets around a login wall.
- `mpdeals doctor` checks Python, the virtual environment, the browser, your config
  and the optional extras, and prints the command to fix each problem.
- Windows: files are always read and written as UTF-8 (€ signs), configs saved by
  Notepad load, a hint for backslashes in paths, the CSV opens right in Excel, and
  CI runs the tests on Windows too.
- The report is also saved as `reports/latest.html`; `mpdeals open` opens it.
  Star or hide listings (remembered across reports), see when each was first
  seen, and sort by newest.
- `mpdeals watch` scans every so often while a window is open (with quiet hours);
  `mpdeals schedule` prints a Task Scheduler or cron command; `--log` keeps a log.
- Photo tagging averages six phrasings per category (prompt ensembling) and runs
  in batches. `mpdeals tag` tags photos from earlier scans; `mpdeals evaluate`
  measures the tagger against your labels (accuracy, coverage, mix-ups).
- Tests run made-up Marketplace pages in a real browser, in CI.
- `mpdeals settings`: change your searches and every other setting in a page in
  your browser instead of editing config.toml. It checks changes before saving
  (keeping config.toml.bak), shows the Marketplace pages each search loads, and
  can start a scan and open the latest report. Local only, with a per-session token.

## 0.1.0

- First version: scan saved Marketplace searches in your own browser, score
  free, price cuts and below-similar prices, HTML and CSV report.
