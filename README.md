# Model Benchmarks

Comparison matrix with distinct flagship models as columns, benchmarks as rows, observed-score winners highlighted, and explicit per-cell provenance (`live`, `snapshot`, `estimated`) so every cell is populated honestly with zero blanks.

## Pipeline (`scripts/fetch.py`)
Runs daily via GitHub Actions (`.github/workflows/update.yml`) using a 3-tier merge precedence (`live > snapshot > estimated`):
1. **Live sources**
   - **Artificial Analysis API v2** (`/api/v2/language/models/free`, fallback `/models`) via `AA_API_KEY` secret — ingests Intelligence, Finance & Accounting, Strategy & Ops, Legal, Healthcare, Engineering, Economics, Coding, and Agentic indices.
   - **Epoch AI** (`https://epoch.ai/data/benchmark_data.zip`, no key required) — ingests 16 public CSV benchmarks including CursorBench 4.1, OTIS Mock AIME, FrontierMath Tiers 1–3 & Tier 4 v2, SimpleQA Verified, GPQA Diamond, APEX-Agents, CritPt v2, ARC-AGI-2, GDP.pdf, ALE-Bench, FrontierSWE, MirrorCode, Chess Puzzles, Mystery Game Puzzles, and Furniture Assembly.
   - **SWE-bench** (`SWE-bench/swe-bench.github.io` `data/leaderboards.json`) — checks `model_display`, `name`, `model`, and `agent` fields (upstream currently ends at 2026-02-26 and will auto-populate when newer models are added).
2. **Verified snapshots**
   - `data/aa_snapshot.json`: Verified AA API fallback captured by GitHub Actions (commit `9341653`), automatically upgraded to `live` when `AA_API_KEY` is present.
   - `data/manual_overrides.json`: Curated system-card scores (automatically upgraded per cell when live feeds cover them).
3. **Deterministic calibrated estimates**
   - Fills only remaining unmeasured cells using the matching AA domain index as anchor (ridge OLS for `n >= 5`, damped power-law anchor curve for `n = 3..4`, proportional anchor ratio for `n <= 2`). Every estimated cell is labeled `estimated` in JSON/CSV and rendered with `~` and a dashed underline in `index.html`.

## Customize
- **Models, aliases & tier priority:** `data/models.json`
- **Verified AA snapshot fallback:** `data/aa_snapshot.json`
- **Curated / system-card scores:** `data/manual_overrides.json`
- **UI & exports:** `index.html` (supports `Hide estimated`, `Complete only (8/8)`, CSV export with status columns, and raw JSON).
