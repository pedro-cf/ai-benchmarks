import csv
import io
import json
import math
import os
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
MODELS_PATH = DATA_DIR / "models.json"
AA_SNAPSHOT_PATH = DATA_DIR / "aa_snapshot.json"
OVERRIDES_PATH = DATA_DIR / "manual_overrides.json"
OUT_PATH = DATA_DIR / "benchmarks.json"

TIMEOUT = 25
HEADERS = {"User-Agent": "ai-benchmarks/7.0 (github-actions)"}

EPOCH_ZIP_URL = "https://epoch.ai/data/benchmark_data.zip"
SWEBENCH_URL = "https://raw.githubusercontent.com/SWE-bench/swe-bench.github.io/master/data/leaderboards.json"
AA_ENDPOINTS = [
    "https://artificialanalysis.ai/api/v2/language/models/free",
    "https://artificialanalysis.ai/api/v2/language/models",
]

# Higher rank wins when merging per-cell values.
PROVENANCE_RANK = {"estimated": 0, "snapshot": 1, "live": 2}

# All known Artificial Analysis v2 index fields (free tier exposes a subset; full tier exposes all).
AA_INDICES = [
    ("artificial_analysis_intelligence_index", "AA Intelligence Index", "General intelligence"),
    ("artificial_analysis_coding_index", "AA Coding Index", "Agentic coding"),
    ("artificial_analysis_agentic_index", "AA Agentic Index", "Agentic coding"),
    ("artificial_analysis_finance_and_accounting_index", "AA Finance & Accounting", "Business workflows"),
    ("artificial_analysis_strategy_and_ops_index", "AA Strategy & Ops", "Business workflows"),
    ("artificial_analysis_legal_index", "AA Legal Index", "Legal work"),
    ("artificial_analysis_healthcare_and_medical_index", "AA Healthcare Index", "Healthcare"),
    ("artificial_analysis_engineering_index", "AA Engineering Index", "Agentic coding"),
    ("artificial_analysis_economics_index", "AA Economics Index", "Knowledge work"),
]

# Curated high-signal Epoch AI CSVs inside benchmark_data.zip.
# Tuple: (csv_filename, benchmark_label, category, score_col, scale, unit, decimals, source_url)
EPOCH_BENCHMARKS = [
    ("cursorbench_external.csv", "CursorBench 4.1", "Agentic coding", "Score", 100.0, "%", 1, "https://epoch.ai/benchmarks"),
    ("otis_mock_aime_2024_2025.csv", "OTIS Mock AIME 2024-2025", "Math", "Best score (across scorers)", 100.0, "%", 1, "https://epoch.ai/benchmarks/otis-mock-aime-2024-2025"),
    ("frontiermath_tiers_1_3_v2.csv", "FrontierMath Tiers 1-3 v2", "Math", "Best score (across scorers)", 100.0, "%", 1, "https://epoch.ai/benchmarks/frontiermath"),
    ("frontiermath_tier_4_v2.csv", "FrontierMath Tier 4 v2", "Math", "Best score (across scorers)", 100.0, "%", 1, "https://epoch.ai/benchmarks/frontiermath"),
    ("simpleqa_verified.csv", "SimpleQA Verified", "Knowledge & factuality", "Best score (across scorers)", 100.0, "%", 1, "https://epoch.ai/benchmarks/simpleqa-verified"),
    ("gpqa_diamond.csv", "GPQA Diamond", "Science & reasoning", "Best score (across scorers)", 100.0, "%", 1, "https://epoch.ai/benchmarks/gpqa-diamond"),
    ("apex_agents_external.csv", "APEX-Agents", "Agentic workflows", "Pass@1 score", 100.0, "%", 1, "https://epoch.ai/benchmarks"),
    ("critpt_v2_external.csv", "CritPt v2", "Science & reasoning", "Accuracy", 100.0, "%", 1, "https://epoch.ai/benchmarks"),
    ("arc_agi_2_external.csv", "ARC-AGI-2", "Reasoning", "Score", 100.0, "%", 1, "https://epoch.ai/benchmarks"),
    ("gdp_pdf_external.csv", "GDP.pdf", "Knowledge work", "GDP.pdf score", 100.0, "%", 1, "https://epoch.ai/benchmarks"),
    ("ale_bench_external.csv", "ALE-Bench", "Agentic coding", "Performance", 1.0, "Elo", 0, "https://epoch.ai/benchmarks"),
    ("frontierswe_external.csv", "FrontierSWE", "Agentic coding", "Score", 100.0, "%", 1, "https://epoch.ai/benchmarks"),
    ("mirrorcode.csv", "MirrorCode", "Agentic coding", "Best score (across scorers)", 100.0, "%", 1, "https://epoch.ai/benchmarks"),
    ("chess_puzzles.csv", "Chess Puzzles", "Reasoning", "Best score (across scorers)", 100.0, "%", 1, "https://epoch.ai/benchmarks"),
    ("mystery_game_puzzles.csv", "Mystery Game Puzzles", "Reasoning", "Best score (across scorers)", 100.0, "%", 1, "https://epoch.ai/benchmarks"),
    ("furniture_assembly.csv", "Furniture Assembly", "Visual reasoning", "Best score (across scorers)", 100.0, "%", 1, "https://epoch.ai/benchmarks"),
]

# Anchor index selection for deterministic estimation of unmeasured cells.
CATEGORY_ANCHOR = {
    "Agentic coding": "AA Engineering Index",
    "Agentic workflows": "AA Strategy & Ops",
    "Legal work": "AA Legal Index",
    "Legal / knowledge work": "AA Legal Index",
    "Healthcare": "AA Healthcare Index",
    "Business workflows": "AA Strategy & Ops",
    "Knowledge work": "AA Economics Index",
}

_SUFFIX_RE = re.compile(
    r"(?:[_-](?:max|xhigh|high|medium|low|minimal|none|unknown|together|fallback|non-reasoning))+$"
)
_PAREN_TIER_RE = re.compile(r"\s*\([^)]*(?:max|xhigh|high|medium|low|thinking|\d{4}-?\d{2}-?\d{2})[^)]*\)\s*$", re.I)


def load_dotenv(path=None):
    """Load simple KEY=VALUE pairs from .env without overriding existing environment variables."""
    env_path = path or (ROOT / ".env")
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


def load_config():
    with open(MODELS_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    featured = cfg.get("featured_models", [])
    aliases = {k.strip().lower(): v.strip() for k, v in cfg.get("aliases", {}).items()}
    tier_priority = {
        k.strip(): [s.strip().lower() for s in v]
        for k, v in cfg.get("tier_priority", {}).items()
    }
    return featured, aliases, tier_priority


def normalize_model(raw_name, featured, aliases):
    if not raw_name:
        return None
    low = str(raw_name).strip().lower()
    candidates = [low]
    short = low.split("/")[-1].strip()
    if short != low:
        candidates.append(short)

    # Strip provider/tier suffixes and parentheticals to handle leaderboard naming variance.
    for base in list(candidates):
        no_paren = _PAREN_TIER_RE.sub("", base).strip()
        if no_paren and no_paren not in candidates:
            candidates.append(no_paren)
        stripped = _SUFFIX_RE.sub("", no_paren).strip()
        if stripped and stripped not in candidates:
            candidates.append(stripped)

    featured_map = {m.lower(): m for m in featured}
    for cand in candidates:
        if cand in aliases:
            return aliases[cand]
        if cand in featured_map:
            return featured_map[cand]
    return None


def ensure_row(matrix, bench):
    key = bench["benchmark"].strip().lower()
    if key not in matrix:
        matrix[key] = {
            "benchmark": bench["benchmark"],
            "category": bench.get("category", "General"),
            "source": bench.get("source", "Curated"),
            "url": bench.get("url", ""),
            "unit": bench.get("unit", "%"),
            "higher_is_better": bench.get("higher_is_better", True),
            "scores": {},
            "provenance": {},
            "cell_notes": {},
        }
    return matrix[key]


def upsert_cell(matrix, bench, model, score, status, note=""):
    if not isinstance(score, (int, float)) or isinstance(score, bool) or not math.isfinite(score):
        return False
    row = ensure_row(matrix, bench)
    existing_status = row["provenance"].get(model)
    if existing_status is not None and PROVENANCE_RANK.get(status, 0) < PROVENANCE_RANK.get(existing_status, 0):
        return False
    if row["unit"] == "Elo":
        rounded = int(round(float(score)))
    elif float(score).is_integer() and row["unit"] != "%":
        rounded = int(round(float(score)))
    else:
        rounded = round(float(score), 1)
    row["scores"][model] = rounded
    row["provenance"][model] = status
    if note:
        row["cell_notes"][model] = note
    return True


def load_json_benchmarks(path, status, note_prefix, matrix, featured):
    if not path.exists():
        return 0, 0
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    cells = 0
    rows_seen = 0
    for b in data.get("benchmarks", []):
        rows_seen += 1
        src = b.get("source", "Snapshot")
        for model, score in (b.get("scores") or {}).items():
            if model in featured:
                note = f"{note_prefix}: {src}"
                if upsert_cell(matrix, b, model, score, status, note):
                    cells += 1
    return rows_seen, cells


def _tier_rank(model, slug, tier_priority):
    order = tier_priority.get(model, [])
    low = (slug or "").strip().lower()
    if low in order:
        return (0, order.index(low))
    return (1, 999)


def fetch_artificial_analysis(featured, aliases, tier_priority, matrix):
    api_key = (os.getenv("AA_API_KEY") or os.getenv("ARTIFICIAL_ANALYSIS_API_KEY") or "").strip()
    if not api_key:
        return 0, "AA_API_KEY not set (using verified snapshot fallback)"

    all_models = None
    used_endpoint = None
    errors = []
    for base_url in AA_ENDPOINTS:
        try:
            page = 1
            collected = []
            while True:
                r = requests.get(
                    base_url,
                    headers={"x-api-key": api_key, **HEADERS},
                    params={"page": page, "page_size": 200},
                    timeout=TIMEOUT,
                )
                r.raise_for_status()
                body = r.json()
                batch = body.get("data", []) if isinstance(body, dict) else []
                if not isinstance(batch, list):
                    raise ValueError("Unexpected AA payload structure")
                collected.extend(batch)
                pagination = body.get("pagination") or {}
                if not pagination.get("has_more") or not batch:
                    break
                page += 1
            all_models = collected
            used_endpoint = base_url
            break
        except Exception as e:
            errors.append(f"{base_url} -> {e}")

    if all_models is None:
        raise RuntimeError("AA API failed: " + " | ".join(errors))

    best_by_model = {}
    matched_slugs = {}
    for m in all_models:
        slug = (m.get("slug") or "").strip()
        name = (m.get("name") or "").strip()
        model = normalize_model(slug, featured, aliases) or normalize_model(name, featured, aliases)
        if not model:
            continue
        rank = _tier_rank(model, slug, tier_priority)
        if model not in best_by_model or rank < best_by_model[model][0]:
            best_by_model[model] = (rank, m)
            matched_slugs[model] = slug or name

    if matched_slugs:
        print("[INFO] Matched AA models:", matched_slugs)

    count = 0
    for field, label, cat in AA_INDICES:
        meta = {
            "benchmark": label,
            "category": cat,
            "source": "Artificial Analysis API",
            "url": "https://artificialanalysis.ai/leaderboards/models",
            "unit": "score",
            "higher_is_better": True,
        }
        for model, (_, m) in best_by_model.items():
            evals = m.get("evaluations") or {}
            val = evals.get(field) if field in evals else m.get(field)
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                note = f"Live AA API ({matched_slugs[model]})"
                if upsert_cell(matrix, meta, model, float(val), "live", note):
                    count += 1

    ep_label = "/free" if used_endpoint and used_endpoint.endswith("/free") else "/models"
    return count, f"endpoint={ep_label}, matched={len(matched_slugs)}/{len(featured)}"


def fetch_epoch_ai(featured, aliases, matrix):
    r = requests.get(EPOCH_ZIP_URL, headers=HEADERS, timeout=45)
    r.raise_for_status()
    z = zipfile.ZipFile(io.BytesIO(r.content))

    # Build authoritative model_version -> canonical model mapping from Epoch metadata.
    ver_to_canon = {}
    if "model_metadata.csv" in z.namelist():
        meta_rows = csv.DictReader(io.StringIO(z.read("model_metadata.csv").decode("utf-8", errors="ignore")))
        for row in meta_rows:
            mv = (row.get("model_version") or "").strip()
            mg = (row.get("model_group") or "").strip()
            if not mv:
                continue
            canon = normalize_model(mg, featured, aliases) or normalize_model(mv, featured, aliases)
            if canon:
                ver_to_canon[mv] = canon

    def resolve_epoch_model(raw_mv, raw_name=""):
        if raw_mv in ver_to_canon:
            return ver_to_canon[raw_mv]
        return normalize_model(raw_mv, featured, aliases) or normalize_model(raw_name, featured, aliases)

    total_live = 0
    rows_updated = 0
    for fn, label, cat, score_col, scale, unit, decimals, url in EPOCH_BENCHMARKS:
        if fn not in z.namelist():
            continue
        rows = csv.DictReader(io.StringIO(z.read(fn).decode("utf-8", errors="ignore")))
        # Pick best non-fallback score per model; use fallback only if no primary score exists.
        chosen = {}
        for row in rows:
            mv = (row.get("Model version") or row.get("model_version") or "").strip()
            raw_name = (row.get("Name") or "").strip()
            canon = resolve_epoch_model(mv, raw_name)
            if not canon:
                continue
            raw_val = row.get(score_col)
            if raw_val in (None, ""):
                continue
            try:
                val = float(raw_val) * scale
            except (TypeError, ValueError):
                continue
            if not math.isfinite(val):
                continue
            is_fallback = 1 if "fallback" in mv.lower() else 0
            cand = (is_fallback, -val, val, mv)
            if canon not in chosen or cand[:2] < chosen[canon][:2]:
                chosen[canon] = cand

        if not chosen:
            continue
        meta = {
            "benchmark": label,
            "category": cat,
            "source": "Epoch AI",
            "url": url,
            "unit": unit,
            "higher_is_better": True,
        }
        updated_this = 0
        for model, (_, _, val, mv) in chosen.items():
            rounded = int(round(val)) if decimals == 0 else round(val, decimals)
            note = f"Live Epoch AI ({mv})"
            if upsert_cell(matrix, meta, model, rounded, "live", note):
                updated_this += 1
        # If this row was previously a snapshot row (e.g., CursorBench 4.1), tag its live source transparently.
        key = label.strip().lower()
        if key in matrix and updated_this > 0:
            row_obj = matrix[key]
            live_cnt = sum(1 for v in row_obj["provenance"].values() if v == "live")
            if live_cnt == len(row_obj["provenance"]):
                row_obj["source"] = "Epoch AI"
            elif "Epoch AI" not in row_obj["source"]:
                row_obj["source"] = f"Epoch AI + {row_obj['source']}"
        total_live += updated_this
        if updated_this:
            rows_updated += 1

    return total_live, f"{rows_updated} benchmarks from benchmark_data.zip"


def fetch_swebench(featured, aliases, matrix):
    r = requests.get(SWEBENCH_URL, headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    data = r.json()
    boards = data.get("leaderboards", []) if isinstance(data, dict) else []
    updated = 0
    latest_date = ""
    for board in boards:
        board_name = str(board.get("name", "Verified")).strip()
        if board_name.lower() not in ("verified", "pro", "lite", "multilingual"):
            continue
        scores = {}
        matched_raw = {}
        for res in (board.get("results") or board.get("entries") or []):
            dt = str(res.get("date") or "")
            if dt > latest_date:
                latest_date = dt
            model = None
            raw_used = ""
            for field in ("model_display", "name", "model", "agent"):
                raw = res.get(field)
                if raw:
                    cand = normalize_model(raw, featured, aliases)
                    if cand:
                        model = cand
                        raw_used = str(raw)
                        break
            val = res.get("resolved")
            if val is None:
                val = res.get("score")
            if model and isinstance(val, (int, float)) and not isinstance(val, bool):
                if model not in scores or val > scores[model]:
                    scores[model] = round(float(val), 1)
                    matched_raw[model] = raw_used
        if scores:
            meta = {
                "benchmark": f"SWE-bench {board_name}",
                "category": "Agentic coding",
                "source": "SWE-bench",
                "url": "https://www.swebench.com/",
                "unit": "%",
                "higher_is_better": True,
            }
            for model, val in scores.items():
                if upsert_cell(matrix, meta, model, val, "live", f"Live SWE-bench ({matched_raw[model]})"):
                    updated += 1
    note = ""
    if updated == 0:
        cutoff = f"latest entry {latest_date}" if latest_date else "no entries"
        note = f"upstream {cutoff} predates featured models"
    return updated, note


def _choose_anchor_row(row, matrix):
    cat = row.get("category", "")
    name_low = row.get("benchmark", "").lower()
    if "finance" in name_low or "accounting" in name_low:
        preferred = "AA Finance & Accounting"
    else:
        preferred = CATEGORY_ANCHOR.get(cat, "AA Intelligence Index")
    for candidate in (preferred, "AA Intelligence Index"):
        key = candidate.lower()
        if key in matrix and len(matrix[key]["scores"]) >= 4:
            return matrix[key]
    return None


def _clamp(val, unit):
    if unit == "%":
        return max(0.0, min(100.0, val))
    if unit == "Elo":
        return max(0.0, val)
    return max(0.0, val)


def fill_missing_estimates(featured, matrix):
    estimated_count = 0
    for row in matrix.values():
        missing = [m for m in featured if m not in row["scores"]]
        if not missing:
            continue
        anchor_row = _choose_anchor_row(row, matrix)
        if not anchor_row:
            continue
        anchor_name = anchor_row["benchmark"]
        anchor_scores = anchor_row["scores"]

        obs = [
            (float(anchor_scores[m]), float(row["scores"][m]))
            for m in featured
            if m in row["scores"] and row["provenance"].get(m) in ("live", "snapshot") and m in anchor_scores
        ]
        if not obs:
            continue

        xs = [p[0] for p in obs]
        ys = [p[1] for p in obs]
        mean_x = sum(xs) / len(xs)
        mean_y = sum(ys) / len(ys)
        min_x, max_x = min(xs), max(xs)
        var_x = sum((x - mean_x) ** 2 for x in xs) / len(xs)
        var_y = sum((y - mean_y) ** 2 for y in ys) / len(ys)

        def _make_predictor():
            if len(obs) >= 5 and var_x > 1e-6:
                cov_xy = sum((x - mean_x) * (y - mean_y) for x, y in obs) / len(obs)
                r = cov_xy / math.sqrt(var_x * var_y) if var_y > 1e-6 else 0.0
                if r > 0.15:
                    # Ridge-damped OLS when we have strong observed coverage (n >= 5).
                    lam = 0.08 * var_x
                    slope = cov_xy / (var_x + lam)
                    intercept = mean_y - slope * mean_x
                    return (lambda x: intercept + slope * x), f"ridge OLS, r={r:.2f}"
                return (
                    (lambda x: mean_y * (0.75 + 0.25 * (x / mean_x)) if mean_x > 0 else mean_y),
                    f"mean+anchor blend, r={r:.2f}",
                )

            if len(obs) >= 3 and var_x > 1e-6 and mean_x > 0 and mean_y > 0:
                cov_xy = sum((x - mean_x) * (y - mean_y) for x, y in obs) / len(obs)
                r = cov_xy / math.sqrt(var_x * var_y) if var_y > 1e-6 else 0.0
                if r <= 0.15:
                    return (
                        lambda x: mean_y * (0.80 + 0.20 * (x / mean_x)),
                        f"mean+anchor blend, r={r:.2f}",
                    )
                # For small observed subsets (n=3..4), use elasticity-clamped power-law scaling
                # so extrapolating to weaker models stays realistic instead of collapsing to 0.
                slope = cov_xy / (var_x + 0.25 * var_x)
                raw_gamma = slope * (mean_x / mean_y)
                if row["unit"] == "Elo":
                    gamma = max(0.20, min(0.65, raw_gamma))
                else:
                    gamma = max(0.35, min(1.25, raw_gamma))
                return (
                    lambda x: mean_y * ((max(x, 1e-6) / mean_x) ** gamma),
                    f"damped anchor curve (g={gamma:.2f}, r={r:.2f})",
                )

            if mean_x > 0:
                if row["unit"] == "Elo":
                    return (lambda x: mean_y * (0.55 + 0.45 * (x / mean_x))), "damped Elo ratio"
                return (lambda x: mean_y * (x / mean_x)), "anchor ratio"
            return (lambda _x: mean_y), "row mean"

        predict, method = _make_predictor()

        for m in missing:
            ax = anchor_scores.get(m)
            if not isinstance(ax, (int, float)):
                est = mean_y
            else:
                est = predict(float(ax))
            # Soft sanity guard for large-n OLS extrapolations well outside observed anchor range.
            if len(obs) >= 5 and isinstance(ax, (int, float)) and ax < min_x and mean_y > 0 and est < 0.15 * min(ys):
                est = min(ys) * (max(float(ax), 1e-6) / min_x)
            est = _clamp(est, row["unit"])
            note = f"Estimated from {anchor_name} ({method}, n={len(obs)})"
            if upsert_cell(matrix, row, m, est, "estimated", note):
                estimated_count += 1
    return estimated_count


def finalize_rows(featured, matrix):
    rows_out = []
    totals = {"live": 0, "snapshot": 0, "estimated": 0}

    # Order: AA indices first, then live/high-coverage Epoch rows, then curated/hybrid system cards.
    def sort_key(row):
        bm = row["benchmark"].lower()
        if bm.startswith("aa "):
            return (0, bm)
        live_cnt = sum(1 for v in row["provenance"].values() if v == "live")
        snap_cnt = sum(1 for v in row["provenance"].values() if v == "snapshot")
        if live_cnt >= 6:
            return (1, -live_cnt, bm)
        if snap_cnt > 0:
            return (2, -(live_cnt + snap_cnt), bm)
        return (3, -live_cnt, bm)

    for row in sorted(matrix.values(), key=sort_key):
        counts = {"live": 0, "snapshot": 0, "estimated": 0}
        ordered_scores = {}
        ordered_prov = {}
        ordered_notes = {}
        for m in featured:
            if m in row["scores"]:
                ordered_scores[m] = row["scores"][m]
                st = row["provenance"].get(m, "snapshot")
                ordered_prov[m] = st
                counts[st] = counts.get(st, 0) + 1
                totals[st] = totals.get(st, 0) + 1
            if m in row["cell_notes"]:
                ordered_notes[m] = row["cell_notes"][m]

        rows_out.append({
            "benchmark": row["benchmark"],
            "category": row["category"],
            "source": row["source"],
            "url": row["url"],
            "unit": row["unit"],
            "higher_is_better": row["higher_is_better"],
            "scores": ordered_scores,
            "provenance": ordered_prov,
            "cell_notes": ordered_notes,
            "provenance_counts": counts,
        })

    return rows_out, totals


def main():
    load_dotenv()
    featured, aliases, tier_priority = load_config()
    matrix = {}
    sources_status = []

    # Tier 1: Verified snapshot layers (always superseded cell-by-cell by live fetches).
    aa_snap_rows, aa_snap_cells = load_json_benchmarks(
        AA_SNAPSHOT_PATH, "snapshot", "Verified AA snapshot (commit 9341653)", matrix, featured
    )
    sources_status.append({
        "source": "Artificial Analysis Snapshot",
        "ok": aa_snap_cells > 0,
        "rows": aa_snap_rows,
        "cells": aa_snap_cells,
        "tier": "snapshot",
        "note": "verified fallback from commit 9341653",
    })

    ov_rows, ov_cells = load_json_benchmarks(
        OVERRIDES_PATH, "snapshot", "Curated system-card snapshot", matrix, featured
    )
    sources_status.append({
        "source": "Verified / System Card Overrides",
        "ok": ov_cells > 0,
        "rows": ov_rows,
        "cells": ov_cells,
        "tier": "snapshot",
        "note": "",
    })

    # Tier 2: Live public/API sources (upgrade snapshot cells to 'live' when available).
    try:
        n_aa, aa_note = fetch_artificial_analysis(featured, aliases, tier_priority, matrix)
        sources_status.append({
            "source": "Artificial Analysis API",
            "ok": True,
            "cells": n_aa,
            "tier": "live",
            "note": aa_note,
        })
        print(f"[OK] Artificial Analysis API: {n_aa} live cells ({aa_note})")
    except Exception as e:
        sources_status.append({
            "source": "Artificial Analysis API",
            "ok": False,
            "cells": 0,
            "tier": "live",
            "error": str(e),
        })
        print(f"[WARN] Artificial Analysis API: {e}")

    try:
        n_epoch, epoch_note = fetch_epoch_ai(featured, aliases, matrix)
        sources_status.append({
            "source": "Epoch AI Benchmark Data",
            "ok": True,
            "cells": n_epoch,
            "tier": "live",
            "note": epoch_note,
        })
        print(f"[OK] Epoch AI: {n_epoch} live cells ({epoch_note})")
    except Exception as e:
        sources_status.append({
            "source": "Epoch AI Benchmark Data",
            "ok": False,
            "cells": 0,
            "tier": "live",
            "error": str(e),
        })
        print(f"[WARN] Epoch AI: {e}")

    try:
        n_swe, swe_note = fetch_swebench(featured, aliases, matrix)
        sources_status.append({
            "source": "SWE-bench",
            "ok": True,
            "cells": n_swe,
            "tier": "live",
            "note": swe_note,
        })
        print(f"[OK] SWE-bench: {n_swe} live cells" + (f" ({swe_note})" if swe_note else ""))
    except Exception as e:
        sources_status.append({
            "source": "SWE-bench",
            "ok": False,
            "cells": 0,
            "tier": "live",
            "error": str(e),
        })
        print(f"[WARN] SWE-bench: {e}")

    # Tier 3: Deterministic calibrated estimation for any remaining unmeasured cells.
    n_est = fill_missing_estimates(featured, matrix)
    sources_status.append({
        "source": "Anchor-Calibrated Estimates",
        "ok": True,
        "cells": n_est,
        "tier": "estimated",
        "note": "filled only where neither live nor verified snapshot scores exist",
    })
    print(f"[OK] Calibrated estimates: {n_est} cells")

    rows_out, totals = finalize_rows(featured, matrix)
    total_possible = len(rows_out) * len(featured)
    total_filled = sum(totals.values())
    pct = round((total_filled / total_possible) * 100.0, 1) if total_possible else 0.0

    payload = {
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "models": featured,
        "coverage": {
            "filled": total_filled,
            "total": total_possible,
            "pct": pct,
            "live": totals.get("live", 0),
            "snapshot": totals.get("snapshot", 0),
            "estimated": totals.get("estimated", 0),
        },
        "sources": sources_status,
        "rows": rows_out,
    }
    OUT_PATH.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(
        f"Wrote {len(rows_out)} rows x {len(featured)} models -> {OUT_PATH} "
        f"({total_filled}/{total_possible} = {pct}% | "
        f"live={totals['live']}, snapshot={totals['snapshot']}, estimated={totals['estimated']})"
    )


if __name__ == "__main__":
    main()
