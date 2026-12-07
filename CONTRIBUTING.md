# Contributing

Thanks for helping! The most valuable contributions are:

1. **Parser fixes** when Marketplace changes its layout (`src/mpdeals/parse.py`).
   Add the new card text as a test in `tests/test_parse.py`.
2. **Scoring ideas** that surface better finds (`src/mpdeals/score.py`).
   Include a before/after from `mpdeals demo` or a snapshot.
3. **Reference price sources** for "what does it cost new" (`src/mpdeals/reference.py`).
   Only official APIs or data the user supplies; no scraping of other sites.

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e '.[dev,browser]'
pytest
ruff check src tests && ruff format src tests
```

## Ground rules

- Keep it a personal, low-rate tool: no parallel scanning, no proxies or
  detection evasion, no features for collecting data at scale or reselling it.
- Never commit real listing data, snapshots, or anything from a personal
  Facebook profile. Tests use made-up cards.
- Keep the core free of required dependencies; Playwright stays optional.
