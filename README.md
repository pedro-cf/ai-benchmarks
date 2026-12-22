# AI Benchmarks Aggregator (Free GitHub Pages + Actions)

A zero-cost, automated AI benchmark aggregator that collects scores from neutral public sources daily via GitHub Actions and publishes a searchable dashboard on GitHub Pages.

## Setup

1. Extract this ZIP and push it to a **public** GitHub repository.
2. In your repo, go to **Settings → Pages → Build and deployment → Source** and choose **GitHub Actions**.
3. Go to **Actions → Update Benchmarks & Deploy → Run workflow** to generate the initial `data/benchmarks.json` and deploy the site.
4. *(Optional)* Add an `AA_API_KEY` secret in **Settings → Secrets and variables → Actions** to also pull Artificial Analysis indices.

## Structure

- `.github/workflows/update.yml` — Daily cron + manual dispatch workflow
- `scripts/fetch.py` — Multi-source collector with deduplication and per-source fault tolerance
- `data/aliases.json` — Model name normalization map
- `data/benchmarks.json` — Generated snapshot (created on first run)
- `index.html` — Static filterable, sortable dashboard with CSV export
