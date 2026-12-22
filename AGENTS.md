# AGENTS.md

Guidelines for agents working on `pedro-cf/ai-benchmarks`.

## Overview
Static GitHub Pages dashboard (`index.html`) displaying an 8-model benchmark comparison matrix (`data/benchmarks.json`), refreshed daily via GitHub Actions (`.github/workflows/update.yml`) by `scripts/fetch.py`.

## Key Files
- `scripts/fetch.py` — 3-tier hybrid fetcher (`live > snapshot > estimated`). Uses stdlib + `requests` only (no extra packages). Loads `.env` locally via `load_dotenv()` without overriding environment variables (CI uses `secrets.AA_API_KEY`).
- `data/models.json` — canonical `featured_models` (8), `tier_priority` (flagship slug ranking), and `aliases`.
- `data/aa_snapshot.json` — verified Artificial Analysis API fallback snapshot (commit `9341653`), superseded cell-by-cell whenever live `AA_API_KEY` succeeds.
- `data/manual_overrides.json` — curated system-card benchmark scores (`snapshot` tier), upgraded automatically per cell if a live feed covers them.
- `data/benchmarks.json` — generated output consumed by `index.html`; contains `models`, `coverage`, `sources`, and `rows` with `scores`, `provenance`, `cell_notes`, and `provenance_counts`.
- `index.html` — single-file dashboard with light/dark theme, provenance legend/badges, `Hide estimated` & `Complete only (8/8)` filters, observed-score winner highlighting, CSV export (numeric columns + `<Model> (status)` columns), and raw JSON link.
- `.github/workflows/update.yml` — daily `06:00 UTC` + `workflow_dispatch` job running `python scripts/fetch.py`, committing `data/benchmarks.json`, and deploying to GitHub Pages.

## Data Sources & Constraints
- **Artificial Analysis API v2:** Use `/api/v2/language/models/free` first (returns HTTP 200 with `AA_API_KEY`; full `/api/v2/language/models` returns 403 on free keys). Paginate with `page`/`page_size=200` until `pagination.has_more` is false. Currently exposes 7 non-null domain indices for the 8 models (`coding` and `agentic` are null on `/free`).
- **Epoch AI:** `https://epoch.ai/data/benchmark_data.zip` (public, no key). Uses `model_metadata.csv` to map `model_version` → `model_group` → canonical name; deprioritizes `-fallback` variants.
- **SWE-bench:** `https://raw.githubusercontent.com/SWE-bench/swe-bench.github.io/master/data/leaderboards.json` (public, no key). Checks `model_display`, `name`, `model`, and `agent`. Upstream entries currently end at `2026-02-26`, so 0 matches is expected until upstream adds the featured cohort.

## Commands
```bash
# Refresh data/benchmarks.json (reads .env locally if present)
python scripts/fetch.py
```

## Conventions & Safety
- **Never read, print, log, or commit `.env` or `AA_API_KEY`.** `.gitignore` excludes `.env`; verify `git status` before committing.
- **Never fabricate scores or mislabel provenance.** Maintain strict precedence `live > snapshot > estimated`; every cell must carry `provenance` (`live`, `snapshot`, or `estimated`) and a descriptive `cell_notes` entry.
- **No blank/`—` cells in default view.** Unmeasured cells are filled deterministically via anchor-calibrated estimates (matching AA domain index), clearly marked `~` / dashed in `index.html`, and hideable via `Hide estimated`.
- **Keep dependencies minimal.** `scripts/fetch.py` should stay stdlib + `requests` to match `.github/workflows/update.yml`.
- **Do not touch `data/aliases.json`** unless asked — it is a legacy unused file; active aliases live in `data/models.json`.
