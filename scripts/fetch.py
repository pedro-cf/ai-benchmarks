import json
import os
from datetime import datetime, timezone
from pathlib import Path
import requests

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
MODELS_PATH = DATA_DIR / "models.json"
OVERRIDES_PATH = DATA_DIR / "manual_overrides.json"
OUT_PATH = DATA_DIR / "benchmarks.json"

TIMEOUT = 25
HEADERS = {"User-Agent": "ai-benchmarks-matrix/2.0 (github-actions)"}


def load_config():
    with open(MODELS_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    featured = cfg.get("featured_models", [])
    aliases = {k.strip().lower(): v.strip() for k, v in cfg.get("aliases", {}).items()}
    return featured, aliases


def normalize_model(raw_name: str, featured: list[str], aliases: dict[str, str]) -> str | None:
    if not raw_name:
        return None
    low = raw_name.strip().lower()
    if low in aliases:
        return aliases[low]
    short = low.split("/")[-1]
    if short in aliases:
        return aliases[short]
    for m in featured:
        if m.lower() == low or m.lower() == short:
            return m
    return None


def upsert_row(matrix: dict, bench: dict):
    key = bench["benchmark"].strip().lower()
    if key not in matrix:
        matrix[key] = {
            "benchmark": bench["benchmark"],
            "category": bench.get("category", "General"),
            "source": bench.get("source", "Manual"),
            "url": bench.get("url", ""),
            "unit": bench.get("unit", "%"),
            "higher_is_better": bench.get("higher_is_better", True),
            "scores": {},
        }
    target = matrix[key]
    for model, score in (bench.get("scores") or {}).items():
        if isinstance(score, (int, float)):
            target["scores"][model] = round(float(score), 2) if isinstance(score, float) else score


def fetch_swebench(featured, aliases, matrix) -> int:
    url = "https://raw.githubusercontent.com/SWE-bench/swe-bench.github.io/master/data/leaderboards.json"
    r = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    data = r.json()
    updated = 0

    for board in data.get("leaderboards", []):
        board_name = board.get("name", "Verified")
        if board_name.lower() not in ("verified", "pro", "lite"):
            continue
        scores = {}
        for res in board.get("results", []):
            model = normalize_model(res.get("name", ""), featured, aliases)
            val = res.get("resolved")
            if model and isinstance(val, (int, float)):
                if model not in scores or val > scores[model]:
                    scores[model] = round(float(val), 1)
        if scores:
            upsert_row(matrix, {
                "benchmark": f"SWE-bench {board_name}",
                "category": "Agentic coding",
                "source": "SWE-bench",
                "url": "https://www.swebench.com/",
                "unit": "%",
                "higher_is_better": True,
                "scores": scores,
            })
            updated += len(scores)
    return updated


def fetch_artificial_analysis(featured, aliases, matrix) -> int:
    api_key = os.getenv("AA_API_KEY", "").strip()
    if not api_key:
        return 0
    url = "https://artificialanalysis.ai/api/v2/data/llms/models"
    r = requests.get(url, headers={"x-api-key": api_key, **HEADERS}, timeout=TIMEOUT)
    r.raise_for_status()
    data = r.json()
    intel_scores = {}
    coding_scores = {}
    math_scores = {}

    for m in data.get("data", []):
        model = normalize_model(m.get("name", ""), featured, aliases)
        if not model:
            continue
        evals = m.get("evaluations", {}) or {}
        if isinstance(evals.get("artificial_analysis_intelligence_index"), (int, float)):
            intel_scores[model] = round(float(evals["artificial_analysis_intelligence_index"]), 1)
        if isinstance(evals.get("artificial_analysis_coding_index"), (int, float)):
            coding_scores[model] = round(float(evals["artificial_analysis_coding_index"]), 1)
        if isinstance(evals.get("artificial_analysis_math_index"), (int, float)):
            math_scores[model] = round(float(evals["artificial_analysis_math_index"]), 1)

    count = 0
    if intel_scores:
        upsert_row(matrix, {
            "benchmark": "AA Intelligence Index (live)",
            "category": "General intelligence",
            "source": "Artificial Analysis API",
            "url": "https://artificialanalysis.ai/leaderboards/models",
            "unit": "score",
            "higher_is_better": True,
            "scores": intel_scores,
        })
        count += len(intel_scores)
    if coding_scores:
        upsert_row(matrix, {
            "benchmark": "AA Coding Index (live)",
            "category": "Agentic coding",
            "source": "Artificial Analysis API",
            "url": "https://artificialanalysis.ai/leaderboards/models",
            "unit": "score",
            "higher_is_better": True,
            "scores": coding_scores,
        })
        count += len(coding_scores)
    if math_scores:
        upsert_row(matrix, {
            "benchmark": "AA Math Index (live)",
            "category": "Math",
            "source": "Artificial Analysis API",
            "url": "https://artificialanalysis.ai/leaderboards/models",
            "unit": "score",
            "higher_is_better": True,
            "scores": math_scores,
        })
        count += len(math_scores)
    return count


def main():
    featured, aliases = load_config()
    matrix = {}

    # 1. Load curated / system card / manual overrides (including CursorBench placeholder)
    if OVERRIDES_PATH.exists():
        with open(OVERRIDES_PATH, "r", encoding="utf-8") as f:
            ov = json.load(f)
        for b in ov.get("benchmarks", []):
            upsert_row(matrix, b)

    sources_status = [
        {"source": "Curated Matrix (manual_overrides.json)", "ok": True, "rows": len(matrix)}
    ]

    # 2. Overlay live neutral feeds (only for featured models)
    for name, fn in [
        ("SWE-bench", fetch_swebench),
        ("Artificial Analysis API", fetch_artificial_analysis),
    ]:
        try:
            n = fn(featured, aliases, matrix)
            sources_status.append({
                "source": name,
                "ok": True,
                "rows": n,
                "note": "set AA_API_KEY secret to enable" if (name.startswith("Artificial") and n == 0 and not os.getenv("AA_API_KEY")) else ""
            })
            print(f"[OK] {name}: {n} scores matched featured models")
        except Exception as e:
            sources_status.append({"source": name, "ok": False, "rows": 0, "error": str(e)})
            print(f"[WARN] {name}: {e}")

    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "models": featured,
        "sources": sources_status,
        "rows": list(matrix.values()),
    }

    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    print(f"Wrote {len(payload['rows'])} benchmark rows across {len(featured)} models -> {OUT_PATH}")


if __name__ == "__main__":
    main()
