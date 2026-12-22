import json
import os
from datetime import datetime, timezone
from pathlib import Path
import requests

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
MODELS_PATH = DATA_DIR / "models.json"
OUT_PATH = DATA_DIR / "benchmarks.json"

TIMEOUT = 25
HEADERS = {"User-Agent": "ai-benchmarks/7.0-live-only (github-actions)"}
AA_URL = "https://artificialanalysis.ai/api/v2/language/models"

AA_INDICES = [
    ("artificial_analysis_intelligence_index", "AA Intelligence Index (live)", "General intelligence"),
    ("artificial_analysis_finance_and_accounting_index", "AA Finance & Accounting (live)", "Business workflows"),
    ("artificial_analysis_strategy_and_ops_index", "AA Strategy & Ops (live)", "Business workflows"),
    ("artificial_analysis_legal_index", "AA Legal Index (live)", "Legal work"),
    ("artificial_analysis_healthcare_and_medical_index", "AA Healthcare Index (live)", "Healthcare"),
    ("artificial_analysis_engineering_index", "AA Engineering Index (live)", "Agentic coding"),
    ("artificial_analysis_economics_index", "AA Economics Index (live)", "Knowledge work"),
]

def load_config():
    with open(MODELS_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    featured = cfg.get("featured_models", [])
    aliases = {k.strip().lower(): v.strip() for k, v in cfg.get("aliases", {}).items()}
    tier_priority = {k.strip(): [s.strip().lower() for s in v] for k, v in cfg.get("tier_priority", {}).items()}
    return featured, aliases, tier_priority

def normalize_model(raw_name, featured, aliases):
    if not raw_name:
        return None
    low = str(raw_name).strip().lower()
    if low in aliases:
        return aliases[low]
    short = low.split("/")[-1]
    if short in aliases:
        return aliases[short]
    for m in featured:
        if m.lower() == low or m.lower() == short:
            return m
    return None

def empty_row(benchmark, category, source, url, unit, featured):
    return {
        "benchmark": benchmark,
        "category": category,
        "source": source,
        "url": url,
        "unit": unit,
        "higher_is_better": True,
        "scores": {m: None for m in featured},
    }

def fetch_aa(featured, aliases, tier_priority, matrix):
    api_key = os.environ.get("AA_API_KEY") or os.environ.get("ARTIFICIAL_ANALYSIS_API_KEY")
    if not api_key:
        for _, label, cat in AA_INDICES:
            matrix[label.lower()] = empty_row(label, cat, "Artificial Analysis API", "https://artificialanalysis.ai/leaderboards/models", "index", featured)
        return {"source": "Artificial Analysis API", "ok": False, "rows": 0, "error": "Missing AA_API_KEY"}

    r = requests.get(AA_URL, headers={**HEADERS, "x-api-key": api_key}, timeout=TIMEOUT)
    r.raise_for_status()
    payload = r.json()
    items = payload.get("data", payload) if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        raise ValueError("Unexpected AA API payload format")

    by_key = {}
    matched = {}
    for item in items:
        for k in (item.get("slug"), item.get("name")):
            if k:
                by_key[str(k).strip().lower()] = item

    for model in featured:
        for cand in tier_priority.get(model, []):
            if cand in by_key:
                matched[model] = by_key[cand]
                break
        if model not in matched:
            for item in items:
                if normalize_model(item.get("slug") or item.get("name"), featured, aliases) == model:
                    matched[model] = item
                    break

    print(f"[INFO] Matched AA models: {{m: (it.get('slug') or it.get('name')) for m, it in matched.items()}}")
    rows_written = 0
    for field, label, cat in AA_INDICES:
        row = empty_row(label, cat, "Artificial Analysis API", "https://artificialanalysis.ai/leaderboards/models", "index", featured)
        scores_found = 0
        for model, item in matched.items():
            evals = item.get("evaluations") or {}
            val = evals.get(field) if field in evals else item.get(field)
            if isinstance(val, (int, float)):
                row["scores"][model] = round(float(val), 2) if isinstance(val, float) else val
                scores_found += 1
        matrix[label.lower()] = row
        rows_written += 1
    print(f"[OK] Artificial Analysis API: {rows_written} rows")
    return {"source": "Artificial Analysis API", "ok": True, "rows": rows_written}

def fetch_swebench(featured, aliases, matrix):
    url = "https://raw.githubusercontent.com/SWE-bench/swe-bench.github.io/master/data/leaderboards.json"
    r = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    data = r.json()
    boards = data.get("leaderboards", []) if isinstance(data, dict) else []
    rows_written = 0
    total_scores = 0
    for board in boards:
        name = str(board.get("name", "")).strip()
        if name.lower() not in ("verified", "pro", "lite", "multilingual"):
            continue
        label = f"SWE-bench {name} (live)"
        row = empty_row(label, "Agentic coding", "SWE-bench Leaderboard", "https://www.swebench.com/", "%", featured)
        for entry in (board.get("results") or board.get("entries") or []):
            norm = normalize_model(entry.get("name") or entry.get("model"), featured, aliases)
            val = entry.get("resolved")
            if norm and isinstance(val, (int, float)):
                cur = row["scores"][norm]
                if cur is None or val > cur:
                    row["scores"][norm] = round(float(val), 2)
                    total_scores += 1
        matrix[label.lower()] = row
        rows_written += 1
    print(f"[OK] SWE-bench: {total_scores} scores")
    return {"source": "SWE-bench Leaderboard", "ok": True, "rows": rows_written}

def main():
    featured, aliases, tier_priority = load_config()
    matrix = {}
    sources = []
    for fn, fallback_rows in (
        (lambda: fetch_aa(featured, aliases, tier_priority, matrix), AA_INDICES),
        (lambda: fetch_swebench(featured, aliases, matrix), []),
    ):
        try:
            sources.append(fn())
        except Exception as e:
            for _, label, cat in fallback_rows:
                matrix[label.lower()] = empty_row(label, cat, "Artificial Analysis API", "https://artificialanalysis.ai/leaderboards/models", "index", featured)
            sources.append({"source": fn.__name__ if hasattr(fn, "__name__") else "source", "ok": False, "rows": 0, "error": str(e)})

    out = {
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "models": featured,
        "sources": sources,
        "rows": list(matrix.values()),
    }
    OUT_PATH.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"Wrote {len(out['rows'])} rows across {len(featured)} models -> {OUT_PATH}")

if __name__ == "__main__":
    main()
