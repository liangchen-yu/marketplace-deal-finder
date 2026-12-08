# Contributing

Thanks for helping! The most valuable contributions are:

1. **Parser fixes** when Marketplace changes its layout (`src/mpdeals/parse.py`,
   `COLLECT_JS` in `src/mpdeals/browser.py`). Add a small made-up page that copies
   the new structure to `tests/fixtures/marketplace/` (no real listings or names)
   and a test in `tests/test_browser.py`. The debug snapshot that `mpdeals scan`
   saves when it finds nothing shows the structure.
2. **Scoring ideas** that surface better finds (`src/mpdeals/score.py`).
   Include a before/after from `mpdeals demo` or a snapshot.
3. **Reference price sources** for "what does it cost new" (`src/mpdeals/reference.py`).
   Only official APIs or data the user supplies; no scraping of other sites.

## Setup

```bash
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev,browser]"
python -m playwright install chromium
pytest
ruff check src tests learn scripts
ruff format src tests learn scripts
```

## Ground rules

- Keep it a personal, low-rate tool: no parallel scanning, no proxies or
  detection evasion, no features for collecting data at scale or reselling it.
- Never commit real listing data, snapshots, or anything from a personal
  Facebook profile. Tests use made-up cards.
- Keep the core free of required dependencies; Playwright stays optional.
