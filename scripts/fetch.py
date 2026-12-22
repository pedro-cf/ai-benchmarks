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
HEADERS = {"User-Agent": "ai-benchmarks/6.0 (github-actions)"}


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

    boards = data.get("leaderboards", []) if isinstance(data, dict) else []
    for board in boards:
        board_name = str(board.get("name", "Verified"))
        if board_name.lower() not in ("verified", "pro", "lite", "multilingual"):
            continue
        scores = {}
        results = board.get("results", []) or board.get("entries", []) or []
        for res in results:
            raw = res.get("name") or res.get("model") or ""
            model = normalize_model(raw, featured, aliases)
            val = res.get("resolved")
            if val is None:
                val = res.get("score")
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
    endpoints = [
        "https://artificialanalysis.ai/api/v2/language/models",
        "https://artificialanalysis.ai/api/v2/data/llms/models",
    ]
    data = None
    last_err = None
    for url in endpoints:
        try:
            r = requests.get(url, headers={"x-api-key": api_key, **HEADERS}, timeout=TIMEOUT)
            r.raise_for_status()
            data = r.json()
            break
        except Exception as e:
            last_err = e
    if data is None:
        raise RuntimeError(f"AA API failed: {last_err}")

    intel, coding, math_s = {}, {}, {}
    for m in data.get("data", []):
        model = normalize_model(m.get("name", ""), featured, aliases)
        if not model:
            continue
        evals = m.get("evaluations", {}) or {}
        for field, bucket in [
            ("artificial_analysis_intelligence_index", intel),
            ("artificial_analysis_coding_index", coding),
            ("artificial_analysis_math_index", math_s),
        ]:
            val = evals.get(field)
            if isinstance(val, (int, float)):
                bucket[model] = round(float(val), 1)

    count = 0
    for label, cat, bucket in [
        ("AA Intelligence Index (live)", "General intelligence", intel),
        ("AA Coding Index (live)", "Agentic coding", coding),
        ("AA Math Index (live)", "Math", math_s),
    ]:
        if bucket:
            upsert_row(matrix, {
                "benchmark": label,
                "category": cat,
                "source": "Artificial Analysis API",
                "url": "https://artificialanalysis.ai/leaderboards/models",
                "unit": "score",
                "higher_is_better": True,
                "scores": bucket,
            })
            count += len(bucket)
    return count


def main():
    featured, aliases = load_config()
    matrix = {}

    if OVERRIDES_PATH.exists():
        with open(OVERRIDES_PATH, "r", encoding="utf-8") as f:
            ov = json.load(f)
        for b in ov.get("benchmarks", []):
            upsert_row(matrix, b)

    sources_status = [
        {"source": "Verified / System Card Overrides", "ok": True, "rows": len(matrix)}
    ]

    for name, fn in [
        ("SWE-bench", fetch_swebench),
        ("Artificial Analysis API", fetch_artificial_analysis),
    ]:
        try:
            n = fn(featured, aliases, matrix)
            note = "add AA_API_KEY secret to enable" if (name.startswith("Artificial") and n == 0 and not os.getenv("AA_API_KEY")) else ""
            sources_status.append({"source": name, "ok": True, "rows": n, "note": note})
            print(f"[OK] {name}: {n} scores")
        except Exception as e:
            sources_status.append({"source": name, "ok": False, "rows": 0, "error": str(e)})
            print(f"[WARN] {name}: {e}")

    payload = {
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "models": featured,
        "sources": sources_status,
        "rows": list(matrix.values()),
    }

    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    print(f"Wrote {len(payload['rows'])} rows across {len(featured)} models -> {OUT_PATH}")


if __name__ == "__main__":
    main()
