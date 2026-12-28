# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Static GitHub Pages dashboard (`index.html`) comparing featured AI models across benchmarks. `scripts/fetch.py` generates its data, `data/benchmarks.json`, and `.github/workflows/update.yml` runs that on a schedule and on relevant pushes to `main`, commits the result, and deploys.

## Rules

- **Never read, print, log, or commit `.env` or `AA_API_KEY`.** `fetch.py` loads `.env` itself; CI uses `secrets.AA_API_KEY`.
- **Never fabricate or estimate scores.** Leave unmeasured cells blank. Live data takes precedence over snapshots.
- **Do not show live/snapshot indicators or a footer in the dashboard.** The author link ("by pedro-cf"; only its icon on phones) and Sponsor sit in the page header, in one row with the filters, where using a filter must not move anything; "Last updated" is in the (i) panel. The (i) panel there tells visitors how scores, Overall and updates work: keep it true when that behavior changes.
- **Keep explanations in the (i) panel, and keep it short.** Do not add taglines or explanatory text to the visible page. Descriptions for search engines go in the meta tags.
- **Keep the `google-site-verification` tag and the GoatCounter script in `index.html`.** Search Console access and the visitor statistics depend on them.
- **Do not rename the repository.** That changes the page's address, and GitHub Pages does not redirect the old one.
- **Keep `fetch.py` to stdlib + `requests`**, which is all CI installs (pinned in `requirements.txt`). Once a month run `python -m pre_commit run pip-audit --all-files`, which looks for known security holes in them.
- **Leave `data/aliases.json` alone** unless asked. It is unused; active aliases are in `data/models.json`.

## Commands

```bash
pip install -r requirements.txt  # requests and what it needs (CI uses Python 3.12)
python scripts/fetch.py       # regenerate data/benchmarks.json (hits the network)
python -m http.server 8000    # serve the dashboard; index.html fetches JSON, so file:// won't work
```

`preview.png` is a dark-theme screenshot of the page (1280x672 at 1.875x scale, 2400x1260 pixels), used in the README and link previews. CI retakes it for every deploy with `scripts/preview.sh`, without committing it; the committed copy is only the fallback.

There is no build step. Ruff, vulture, gitleaks, a check for copied code and the unit tests run at each commit through pre-commit (`python -m pre_commit install` once per clone). `python -m pytest -q` tests only the helper scripts in `.claude/scripts/`. To check a pipeline change, run the fetcher and review its `[OK]`/`[WARN]` lines and the `data/benchmarks.json` diff.

## How the pipeline fits together

`main()` in `scripts/fetch.py` builds one in-memory `matrix`, keyed by lowercased benchmark name, in this order: AA snapshot, manual overrides, AA API, Epoch AI, Terminal-Bench, Anthropic announcement, Arena, SWE-bench, `finalize_rows`. All cell writes go through `upsert_cell`.

- **Rows merge by benchmark name.** A label in `AA_INDICES` or `EPOCH_BENCHMARKS` must match the `benchmark` string in the snapshot/override JSON (ignoring case), or you get two rows instead of an upgraded one.
- **The page says "categories"; the JSON files and the code say `tags`,** so users of the data are not broken. Links use `?category=`, and old `?tag=` links still work.
- **`data/benchmark_info.json` holds each benchmark's tags and link, and its order is the row order** (most important first). Tags name the subject tested (Coding, Legal, Math), never how a model is run: no "Agents", "Reasoning" or "Knowledge work". The link is the only place the dashboard shows a source, so point it at the page with the scores. An unlisted benchmark gets a `[WARN]` and is shown last. Unit and `source` come from whichever source writes the row first; Epoch AI adjusts `source` separately.
- **A write replaces a cell of equal or lower provenance rank**, so between sources of the same tier the later one wins.
- **There are no estimates.** A cell without a published score is omitted from `scores` and rendered blank.
- **The deployed page has the scores in its HTML.** `scripts/prerender.py` fills the empty table in CI's copy of `index.html`, for crawlers that do not run JavaScript, and writes `sitemap.xml`. Its markup and column order must match `renderHead`, `renderRow` and `sortModels` in `index.html`. It runs after `scripts/preview.sh`, which looks for the table to tell that the page loaded its data.
- **"Copy image" (`chartImage`) adds a title, model names, scores and the address** to the copied picture only, not to the chart on the page.
- **Provenance is internal.** `provenance` and `cell_notes` stay in the JSON but are not shown in the dashboard or CSV.
- **New model versions are reported, never switched to automatically.** `fetch.py` writes `new_versions.json` (not committed) and `scripts/version_check.py` opens one GitHub issue per new version in CI. Closing the issue dismisses it for good.
- **`overall` is an average head-to-head win rate**, computed from pairs of published scores in `overall_scores`. Do not replace it with an average of normalized scores: models have very different coverage, so that penalizes whoever appears in the frontier-only rows. `counts_in_overall` leaves out rows published by a model maker (`MAKER_SOURCES`: add any new announcement or system card there) and all Artificial Analysis indices except the Intelligence Index, which overlap. They stay in the table.
- **Filters recalculate Overall and the chart in the browser.** `winRate` in `index.html` must match `win_rate` in `fetch.py`, except that it skips opponents without a shared benchmark instead of returning nothing. It uses each row's `counts_in_overall` and, for older models, the scores in `releases`. Models without a counted score in the filter are left out, also as opponents. If a filter leaves no counted row, its Artificial Analysis indices are used; model makers' rows never are. There is no minimum for the Overall row, because most categories have only one or two counted rows; older models in the chart need `MIN_PAST` scores. While every counted row is shown, the published `overall` and `progress` are used unchanged.
- **Columns run from best to worst published Overall** (`sortModels`). Filters never reorder them. Colors belong to the model, by its place in `featured_models`, not to the column.
- **`data/history.json` is permanent.** It holds each UTC day's `overall`; a later run replaces only its own day. Never delete, regenerate or backfill it. Overall counted every row until 2026-12-23, so that day is not comparable with later ones. The page does not use it yet.
- **The chart (`progress`) is Overall over time:** each column's model family (`families` in `data/models.json`, matched against the start of the model name) by release date. `family_progress` gives older models the same win rate against the other featured models, so each line ends exactly on the Overall row. It is rebuilt on every run from downloads the table already made; if one of them fails (such as the AA quota), the previous points (and `releases`) are kept. Keep notes and legends out of the chart, and its grid faint.
- **Aliases must name the same model.** `same_model` aborts the run otherwise ("Muse Wonder" and "Muse Wonder Full" are different models that were once mixed).
- **Safety checks:** impossible percentages are ignored, and the run stops without writing if over 20% of published scores vanish. Large jumps, and sources failing for 3 days, go to `alerts.json` (not committed), which `version_check.py` turns into GitHub issues.
- **The AA key has a request quota** (100 when last checked), shared by local runs and CI. A 429 is not retried.
- **Live source failures do not fail the run.** They are recorded in `sources` with `ok: false`, the script exits 0, and `carry_forward` keeps that source's last published scores (as `snapshot`) from the previous `data/benchmarks.json`. It recognises them by the `Live <tag> (` / `Last known <tag> (` prefix in `cell_notes`, so keep those prefixes in sync with the `tag` values in `main()`. A successful CI run does not mean all sources were live.

## Data sources

- **Artificial Analysis:** `/api/v2/language/models/free` is tried first because free keys get a 403 from `/api/v2/language/models`. The free endpoint returns null for the coding and agentic indices, so those rows are absent.
- **Epoch AI:** public zip, no key. `model_metadata.csv` maps `model_version` to `model_group`; `-fallback` variants are used only when a model has no other score.
- **Terminal-Bench and the Anthropic announcement:** parsed from the page HTML, so a redesign breaks them (last scores are kept). Do not mix Epoch's `frontiercode_external.csv` into FrontierCode 2.0: it is an older version of the test.
- **Arena:** its own Hugging Face dataset through the datasets-server API, no key.
- **SWE-bench:** public JSON, no key. Its latest entry is 2026-02-26, before the featured models, so 0 matches is expected for now.

## Common changes

- **Featured models:** edit `featured_models`, `families`, `links` (the official page each model name opens), `tier_priority`, and `aliases` together in `data/models.json`. Alias values and the model keys in the snapshot/override JSON must match the `featured_models` name exactly; unmatched models there are skipped with a `[WARN]`, and a bad alias or tier name aborts the run. `index.html` reads its columns from the JSON.
- **Hand-written facts:** when models or benchmarks change, also update what is typed into `index.html` (title, meta and `og:` tags, (i) panel) and `README.md`: the number of models, companies and benchmarks, the model names, and how many models Anthropic makes.
- **Epoch AI benchmarks:** add a tuple to `EPOCH_BENCHMARKS` and an entry to `data/benchmark_info.json`. `score_col` must match the CSV header, and `scale` converts fractions to percentages.
- **Curated scores:** edit `data/manual_overrides.json`, never `data/benchmarks.json`, which is overwritten on every run.
