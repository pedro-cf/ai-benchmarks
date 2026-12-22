# Frontier AI Benchmarks Matrix

Clean comparison matrix with **top frontier models as columns**, **benchmarks as rows**, and **per-row winners highlighted** (just like model release cards).

## How to customize
- **Models (columns):** Edit `data/models.json` -> `featured_models` (and `aliases` for name matching).
- **Benchmarks / CursorBench / custom scores:** Edit `data/manual_overrides.json`. Any scores you add there appear immediately and are preserved on daily updates.
- **Live feeds:** GitHub Actions runs `scripts/fetch.py` daily at `06:00 UTC` to pull live **SWE-bench** scores (and **Artificial Analysis** indices if you add a free `AA_API_KEY` secret in repo Settings).
