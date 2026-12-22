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
HEADERS = {"User-Agent": "ai-benchmarks/6.2 (github-actions)"}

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

def upsert_row(matrix, bench):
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

def fetch_swebench(featured, aliases, matrix):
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

def _tier_rank(model, slug, tier_priority):
    order = tier_priority.get(model, [])
    low = (slug or "").strip().lower()
    if low in order:
        return (0, order.index(low))
    return (1, 999)

def fetch_artificial_analysis(featured, aliases, tier_priority, matrix):
    api_key = os.getenv("AA_API_KEY", "").strip()
    if not api_key:
        return 0
    endpoints = [
        "https://artificialanalysis.ai/api/v2/language/models/free",
        "https://artificialanalysis.ai/api/v2/language/models",
    ]
    all_models = None
    errors = []
    for base_url in endpoints:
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
                batch = body.get("data", []) or []
                collected.extend(batch)
                pagination = body.get("pagination") or {}
                if not pagination.get("has_more") or not batch:
                    break
                page += 1
            all_models = collected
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

    for model, (_, m) in best_by_model.items():
        evals = m.get("evaluations") or {}
        fields = [
            ("artificial_analysis_intelligence_index", "AA Intelligence Index (live)", "General intelligence"),
            ("artificial_analysis_coding_index", "AA Coding Index (live)", "Agentic coding"),
            ("artificial_analysis_agentic_index", "AA Agentic Index (live)", "Agentic coding"),
            ("artificial_analysis_finance_and_accounting_index", "AA Finance & Accounting (live)", "Business workflows"),
            ("artificial_analysis_strategy_and_ops_index", "AA Strategy & Ops (live)", "Business workflows"),
            ("artificial_analysis_legal_index", "AA Legal Index (live)", "Legal work"),
            ("artificial_analysis_healthcare_and_medical_index", "AA Healthcare Index (live)", "Healthcare"),
            ("artificial_analysis_engineering_index", "AA Engineering Index (live)", "Agentic coding"),
            ("artificial_analysis_economics_index", "AA Economics Index (live)", "Knowledge work"),
        ]
        buckets = {f: {} for f, _, _ in fields}
        for field, _, _ in fields:
            val = evals.get(field)
            if isinstance(val, (int, float)):
                buckets[field][model] = round(float(val), 1)

    count = 0
    for field, label, cat in fields:
        bucket = buckets[field]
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
    featured, aliases, tier_priority = load_config()
    matrix = {}
    if OVERRIDES_PATH.exists():
        with open(OVERRIDES_PATH, "r", encoding="utf-8") as f:
            ov = json.load(f)
        for b in ov.get("benchmarks", []):
            upsert_row(matrix, b)
    sources_status = [
        {"source": "Verified / System Card Overrides", "ok": True, "rows": len(matrix)}
    ]
    try:
        n_swe = fetch_swebench(featured, aliases, matrix)
        sources_status.append({"source": "SWE-bench", "ok": True, "rows": n_swe, "note": ""})
        print(f"[OK] SWE-bench: {n_swe} scores")
    except Exception as e:
        sources_status.append({"source": "SWE-bench", "ok": False, "rows": 0, "error": str(e)})
        print(f"[WARN] SWE-bench: {e}")
    try:
        n_aa = fetch_artificial_analysis(featured, aliases, tier_priority, matrix)
        note = "add AA_API_KEY secret to enable" if (n_aa == 0 and not os.getenv("AA_API_KEY")) else ""
        sources_status.append({"source": "Artificial Analysis API", "ok": True, "rows": n_aa, "note": note})
        print(f"[OK] Artificial Analysis API: {n_aa} scores")
    except Exception as e:
        sources_status.append({"source": "Artificial Analysis API", "ok": False, "rows": 0, "error": str(e)})
        print(f"[WARN] Artificial Analysis API: {e}")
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
