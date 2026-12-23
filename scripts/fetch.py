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
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from version_check import find_newer

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
MODELS_PATH = DATA_DIR / "models.json"
AA_SNAPSHOT_PATH = DATA_DIR / "aa_snapshot.json"
OVERRIDES_PATH = DATA_DIR / "manual_overrides.json"
INFO_PATH = DATA_DIR / "benchmark_info.json"
NEW_VERSIONS_PATH = ROOT / "new_versions.json"  # Read by version_check.py; not committed.
OUT_PATH = DATA_DIR / "benchmarks.json"

TIMEOUT = 25
MAX_PAGES = 50
HEADERS = {"User-Agent": "ai-benchmarks/7.0 (github-actions)"}

EPOCH_ZIP_URL = "https://epoch.ai/data/benchmark_data.zip"
SWEBENCH_URL = "https://raw.githubusercontent.com/SWE-bench/swe-bench.github.io/master/data/leaderboards.json"
AA_ENDPOINTS = [
    "https://artificialanalysis.ai/api/v2/language/models/free",
    "https://artificialanalysis.ai/api/v2/language/models",
]

# Higher rank wins when merging per-cell values.
PROVENANCE_RANK = {"snapshot": 0, "live": 1}

# All known Artificial Analysis v2 index fields (free tier exposes a subset; full tier exposes all).
AA_INDICES = [
    ("artificial_analysis_intelligence_index", "AA Intelligence Index"),
    ("artificial_analysis_coding_index", "AA Coding Index"),
    ("artificial_analysis_agentic_index", "AA Agentic Index"),
    ("artificial_analysis_finance_and_accounting_index", "AA Finance & Accounting"),
    ("artificial_analysis_strategy_and_ops_index", "AA Strategy & Ops"),
    ("artificial_analysis_legal_index", "AA Legal Index"),
    ("artificial_analysis_healthcare_and_medical_index", "AA Healthcare Index"),
    ("artificial_analysis_engineering_index", "AA Engineering Index"),
    ("artificial_analysis_economics_index", "AA Economics Index"),
]

# Curated high-signal Epoch AI CSVs inside benchmark_data.zip.
# Tuple: (csv_filename, benchmark_label, score_col, scale, unit, decimals)
EPOCH_BENCHMARKS = [
    ("cursorbench_external.csv", "CursorBench 4.1", "Score", 100.0, "%", 1),
    ("otis_mock_aime_2024_2025.csv", "OTIS Mock AIME 2024-2025", "Best score (across scorers)", 100.0, "%", 1),
    ("frontiermath_tiers_1_3_v2.csv", "FrontierMath Tiers 1-3 v2", "Best score (across scorers)", 100.0, "%", 1),
    ("frontiermath_tier_4_v2.csv", "FrontierMath Tier 4 v2", "Best score (across scorers)", 100.0, "%", 1),
    ("simpleqa_verified.csv", "SimpleQA Verified", "Best score (across scorers)", 100.0, "%", 1),
    ("gpqa_diamond.csv", "GPQA Diamond", "Best score (across scorers)", 100.0, "%", 1),
    ("apex_agents_external.csv", "APEX-Agents", "Pass@1 score", 100.0, "%", 1),
    ("critpt_v2_external.csv", "CritPt v2", "Accuracy", 100.0, "%", 1),
    ("arc_agi_2_external.csv", "ARC-AGI-2", "Score", 100.0, "%", 1),
    ("gdp_pdf_external.csv", "GDP.pdf", "GDP.pdf score", 100.0, "%", 1),
    ("ale_bench_external.csv", "ALE-Bench", "Performance", 1.0, "Elo", 0),
    ("frontierswe_external.csv", "FrontierSWE", "Score", 100.0, "%", 1),
    ("mirrorcode.csv", "MirrorCode", "Best score (across scorers)", 100.0, "%", 1),
    ("chess_puzzles.csv", "Chess Puzzles", "Best score (across scorers)", 100.0, "%", 1),
    ("mystery_game_puzzles.csv", "Mystery Game Puzzles", "Best score (across scorers)", 100.0, "%", 1),
    ("furniture_assembly.csv", "Furniture Assembly", "Best score (across scorers)", 100.0, "%", 1),
]

_SUFFIX_RE = re.compile(
    r"(?:[_-](?:max|xhigh|high|medium|low|minimal|none|unknown|together|fallback|non-reasoning))+$"
)
_PAREN_TIER_RE = re.compile(r"\s*\([^)]*(?:max|xhigh|high|medium|low|thinking|\d{4}-?\d{2}-?\d{2})[^)]*\)\s*$", re.I)


class RateLimited(RuntimeError):
    """The API request quota is used up."""


def make_session():
    """HTTP session that retries transient network errors and 5xx responses.

    429 is not retried: the AA key has a small request quota that retries would only drain.
    """
    retry = Retry(
        total=3,
        backoff_factor=1,
        status_forcelist=(500, 502, 503, 504),
        allowed_methods=("GET",),
        respect_retry_after_header=False,
    )
    session = requests.Session()
    session.headers.update(HEADERS)
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session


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
    if not featured:
        raise ValueError(f"{MODELS_PATH.name}: featured_models is empty")
    links = cfg.get("links", {})
    unknown = (set(aliases.values()) | set(tier_priority) | set(links)) - set(featured)
    if unknown:
        raise ValueError(f"{MODELS_PATH.name}: names not in featured_models: {sorted(unknown)}")
    for name in featured:
        if name not in links:
            print(f"[WARN] {name!r} has no link in {MODELS_PATH.name}: its name is not clickable")
    return featured, aliases, tier_priority, links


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
            "source": bench.get("source", "Curated"),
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
            if model not in featured:
                print(f"[WARN] {path.name}: unknown model {model!r} in {b['benchmark']!r}")
                continue
            note = f"{note_prefix}: {src}"
            if upsert_cell(matrix, b, model, score, status, note):
                cells += 1
    return rows_seen, cells


def load_previous_rows():
    """Rows from the last generated output, used when a live source is unavailable."""
    try:
        rows = json.loads(OUT_PATH.read_text(encoding="utf-8")).get("rows", [])
        return [r for r in rows if isinstance(r, dict) and r.get("benchmark")]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, AttributeError) as e:
        print(f"[WARN] Could not read previous {OUT_PATH.name}: {e}")
        return []


def carry_forward(previous_rows, matrix, featured, tag, labels=None):
    """Reuse a source's last published scores, as snapshots, so an outage does not blank them.

    Cells are attributed by note: "Live <tag> (...)", or "Last known <tag> (...)" once carried.
    `labels` limits this to specific benchmarks; None means every row.
    """
    prefixes = (f"Live {tag} (", f"Last known {tag} (")
    wanted = None if labels is None else {label.lower() for label in labels}
    count = 0
    for prev in previous_rows:
        if wanted is not None and prev["benchmark"].lower() not in wanted:
            continue
        carried = 0
        notes = prev.get("cell_notes") or {}
        for model, score in (prev.get("scores") or {}).items():
            note = notes.get(model) or ""
            if model not in featured or not note.startswith(prefixes):
                continue
            note = note.replace("Live ", "Last known ", 1)
            if upsert_cell(matrix, prev, model, score, "snapshot", note):
                carried += 1
        if carried:
            ensure_row(matrix, prev)["source"] = prev.get("source", tag)
        count += carried
    return count


def _tier_rank(model, slug, tier_priority):
    order = tier_priority.get(model, [])
    low = (slug or "").strip().lower()
    if low in order:
        return (0, order.index(low))
    return (1, 999)


def fetch_artificial_analysis(session, featured, aliases, tier_priority, matrix, seen):
    api_key = (os.getenv("AA_API_KEY") or os.getenv("ARTIFICIAL_ANALYSIS_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError("AA_API_KEY not set")

    all_models = None
    used_endpoint = None
    errors = []
    for base_url in AA_ENDPOINTS:
        try:
            collected = []
            for page in range(1, MAX_PAGES + 1):
                r = session.get(
                    base_url,
                    headers={"x-api-key": api_key},
                    params={"page": page, "page_size": 200},
                    timeout=TIMEOUT,
                )
                if r.status_code == 429:
                    raise RateLimited(f"quota exhausted, retry after {r.headers.get('Retry-After', '?')}s")
                r.raise_for_status()
                body = r.json()
                batch = body.get("data", []) if isinstance(body, dict) else []
                if not isinstance(batch, list):
                    raise ValueError("Unexpected AA payload structure")
                collected.extend(batch)
                pagination = body.get("pagination") or {}
                if not pagination.get("has_more") or not batch:
                    break
            if not collected:
                raise ValueError("no models returned")
            all_models = collected
            used_endpoint = base_url
            break
        except RateLimited:
            raise  # The quota is shared, so the other endpoint would fail too.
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
        seen.append({"name": slug or name, "date": m.get("release_date") or "", "scored_on": "Artificial Analysis"})
        if not model:
            continue
        rank = _tier_rank(model, slug, tier_priority)
        if model not in best_by_model or rank < best_by_model[model][0]:
            best_by_model[model] = (rank, m)
            matched_slugs[model] = slug or name

    if matched_slugs:
        print("[INFO] Matched AA models:", matched_slugs)

    count = 0
    for field, label in AA_INDICES:
        meta = {
            "benchmark": label,
            "source": "Artificial Analysis API",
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
    if count == 0:
        raise RuntimeError(f"no scores for featured models (endpoint={ep_label})")
    return count, f"endpoint={ep_label}, matched={len(matched_slugs)}/{len(featured)}", []


def fetch_epoch_ai(session, featured, aliases, matrix, seen):
    r = session.get(EPOCH_ZIP_URL, timeout=45)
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
            seen.append({"name": mv, "date": (row.get("date") or "").strip(), "scored_on": None})
            canon = normalize_model(mg, featured, aliases) or normalize_model(mv, featured, aliases)
            if canon:
                ver_to_canon[mv] = canon

    def resolve_epoch_model(raw_mv, raw_name=""):
        if raw_mv in ver_to_canon:
            return ver_to_canon[raw_mv]
        return normalize_model(raw_mv, featured, aliases) or normalize_model(raw_name, featured, aliases)

    total_live = 0
    rows_updated = 0
    unavailable = []
    for fn, label, score_col, scale, unit, decimals in EPOCH_BENCHMARKS:
        if fn not in z.namelist():
            print(f"[WARN] Epoch AI: {fn} missing from archive")
            unavailable.append(label)
            continue
        rows = csv.DictReader(io.StringIO(z.read(fn).decode("utf-8", errors="ignore")))
        if score_col not in (rows.fieldnames or []):
            print(f"[WARN] Epoch AI: column {score_col!r} missing from {fn}")
            unavailable.append(label)
            continue
        # Pick best non-fallback score per model; use fallback only if no primary score exists.
        chosen = {}
        for row in rows:
            mv = (row.get("Model version") or row.get("model_version") or "").strip()
            raw_name = (row.get("Name") or "").strip()
            canon = resolve_epoch_model(mv, raw_name)
            if row.get(score_col) not in (None, ""):
                seen.append({"name": mv, "date": "", "scored_on": label})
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
            print(f"[WARN] Epoch AI: no featured models found in {fn}")
            unavailable.append(label)
            continue
        meta = {
            "benchmark": label,
            "source": "Epoch AI",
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

    if total_live == 0:
        raise RuntimeError("no scores for featured models in benchmark_data.zip")
    return total_live, f"{rows_updated} benchmarks from benchmark_data.zip", unavailable


def fetch_swebench(session, featured, aliases, matrix):
    r = session.get(SWEBENCH_URL, timeout=TIMEOUT)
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
                "source": "SWE-bench",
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
    return updated, note, []


def load_benchmark_info():
    """Tags and links per benchmark, keyed by lowercased name. File order is the dashboard's row order."""
    info = {}
    for order, entry in enumerate(json.loads(INFO_PATH.read_text(encoding="utf-8"))):
        key = entry["benchmark"].strip().lower()
        if key in info:
            raise ValueError(f"{INFO_PATH.name}: duplicate benchmark {entry['benchmark']!r}")
        if not entry.get("tags"):
            raise ValueError(f"{INFO_PATH.name}: no tags for {entry['benchmark']!r}")
        info[key] = {"order": order, "tags": entry["tags"], "url": entry.get("url", "")}
    return info


def overall_scores(rows, featured):
    """Average head-to-head win rate (0-100) of each model against every other model.

    Each pair is compared only on benchmarks where both have a score (a tie is half a win), and
    every opponent counts equally. Units need no conversion, and missing scores are never filled in.
    """
    overall = {}
    for model in featured:
        rates = []
        for other in featured:
            if other == model:
                continue
            wins = []
            for row in rows:
                a, b = row["scores"].get(model), row["scores"].get(other)
                if a is None or b is None:
                    continue
                if a == b:
                    wins.append(0.5)
                else:
                    wins.append(1.0 if (a > b) == row["higher_is_better"] else 0.0)
            if wins:
                rates.append(sum(wins) / len(wins))
        # Without an overlap with every other model the averages would not be comparable.
        if rates and len(rates) == len(featured) - 1:
            overall[model] = round(100.0 * sum(rates) / len(rates), 1)
    return overall


def finalize_rows(featured, matrix, info):
    rows_out = []
    totals = {"live": 0, "snapshot": 0}
    unlisted = {"order": len(info), "tags": [], "url": ""}

    def sort_key(row):
        name = row["benchmark"].lower()
        return (info.get(name, unlisted)["order"], name)

    for row in sorted(matrix.values(), key=sort_key):
        models = [m for m in featured if m in row["scores"]]
        if not models:
            continue
        meta = info.get(row["benchmark"].lower())
        if meta is None:
            print(f"[WARN] {row['benchmark']!r} is not in {INFO_PATH.name}: shown last, without tags or link")
            meta = unlisted
        for m in models:
            totals[row["provenance"][m]] += 1
        rows_out.append({
            "benchmark": row["benchmark"],
            "tags": meta["tags"],
            "source": row["source"],
            "url": meta["url"],
            "unit": row["unit"],
            "higher_is_better": row["higher_is_better"],
            "scores": {m: row["scores"][m] for m in models},
            "provenance": {m: row["provenance"][m] for m in models},
            "cell_notes": {m: row["cell_notes"][m] for m in models},
        })

    return rows_out, totals


def write_json_atomic(path, payload):
    """Write via a temp file so an interrupted run cannot leave truncated JSON behind."""
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def main():
    load_dotenv()
    featured, aliases, tier_priority, links = load_config()
    info = load_benchmark_info()
    previous_rows = load_previous_rows()
    session = make_session()
    matrix = {}
    sources_status = []
    seen = []  # Every model name the live sources list, for the new-version check.

    # Tier 1: verified snapshots, superseded cell by cell by live data.
    for name, path, prefix in (
        ("Artificial Analysis Snapshot", AA_SNAPSHOT_PATH, "Verified AA snapshot"),
        ("Verified / System Card Overrides", OVERRIDES_PATH, "Curated system-card snapshot"),
    ):
        n_rows, n_cells = load_json_benchmarks(path, "snapshot", prefix, matrix, featured)
        sources_status.append({
            "source": name, "ok": n_cells > 0, "rows": n_rows, "cells": n_cells, "tier": "snapshot", "note": "",
        })

    # Tier 2: live sources. If one fails, its last published scores are kept.
    live_sources = (
        ("Artificial Analysis API", "AA API",
         lambda: fetch_artificial_analysis(session, featured, aliases, tier_priority, matrix, seen)),
        ("Epoch AI Benchmark Data", "Epoch AI", lambda: fetch_epoch_ai(session, featured, aliases, matrix, seen)),
        ("SWE-bench", "SWE-bench", lambda: fetch_swebench(session, featured, aliases, matrix)),
    )
    for name, tag, fetch in live_sources:
        status = {"source": name, "ok": True, "cells": 0, "tier": "live"}
        try:
            status["cells"], status["note"], unavailable = fetch()
            print(f"[OK] {name}: {status['cells']} live cells" + (f" ({status['note']})" if status["note"] else ""))
        except Exception as e:
            unavailable = None  # Every benchmark from this source.
            status.update(ok=False, error=str(e))
            print(f"[WARN] {name}: {e}")
        if unavailable is None or unavailable:
            carried = carry_forward(previous_rows, matrix, featured, tag, unavailable)
            status["carried_forward"] = carried
            print(f"[INFO] {name}: kept {carried} previously published cells")
        sources_status.append(status)

    rows_out, totals = finalize_rows(featured, matrix, info)
    if not rows_out:
        raise SystemExit("No benchmark scores collected; keeping the existing output")
    newer = find_newer(featured, tier_priority, seen)
    write_json_atomic(NEW_VERSIONS_PATH, newer)
    for n in newer:
        print(f"[INFO] Newer than {n['featured']}: {n['name']} ({len(n['scored_on'])} benchmarks)")

    total_possible = len(rows_out) * len(featured)
    total_filled = sum(totals.values())
    pct = round((total_filled / total_possible) * 100.0, 1)

    write_json_atomic(OUT_PATH, {
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "models": featured,
        "model_links": links,
        "coverage": {"filled": total_filled, "total": total_possible, "pct": pct, **totals},
        "sources": sources_status,
        "overall": overall_scores(rows_out, featured),
        "rows": rows_out,
    })
    print(
        f"Wrote {len(rows_out)} rows x {len(featured)} models -> {OUT_PATH} "
        f"({total_filled}/{total_possible} = {pct}% | live={totals['live']}, snapshot={totals['snapshot']})"
    )


if __name__ == "__main__":
    main()
