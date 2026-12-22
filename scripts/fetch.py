import json
import os
from datetime import datetime, timezone
from pathlib import Path
import requests

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
ALIASES_PATH = DATA_DIR / "aliases.json"
OUT_PATH = DATA_DIR / "benchmarks.json"

TIMEOUT = 25
HEADERS = {"User-Agent": "ai-benchmarks-aggregator/1.0 (github-actions)"}


def load_aliases() -> dict[str, str]:
    if not ALIASES_PATH.exists():
        return {}
    with open(ALIASES_PATH, "r", encoding="utf-8") as f:
        raw = json.load(f)
    return {k.strip().lower(): v.strip() for k, v in raw.items()}


def normalize_name(name: str, aliases: dict[str, str]) -> str:
    if not name:
        return "Unknown"
    cleaned = name.strip()
    key = cleaned.lower()
    if key in aliases:
        return aliases[key]
    short = key.split("/")[-1]
    if short in aliases:
        return aliases[short]
    return cleaned


def infer_provider(raw_name: str) -> str:
    low = raw_name.lower()
    if "/" in raw_name:
        return raw_name.split("/")[0]
    for prefix, provider in [
        ("claude", "Anthropic"),
        ("gpt", "OpenAI"),
        ("o1", "OpenAI"),
        ("o3", "OpenAI"),
        ("o4", "OpenAI"),
        ("gemini", "Google"),
        ("llama", "Meta"),
        ("qwen", "Alibaba"),
        ("deepseek", "DeepSeek"),
        ("mistral", "Mistral"),
        ("grok", "xAI"),
    ]:
        if prefix in low:
            return provider
    return "Other"


def fetch_open_llm_hf(aliases: dict[str, str], limit: int = 50) -> list[dict]:
    url = (
        "https://datasets-server.huggingface.co/rows"
        f"?dataset=open-llm-leaderboard%2Fcontents&config=default&split=train&offset=0&length={limit}"
    )
    r = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    payload = r.json()
    rows = []

    for item in payload.get("rows", []):
        row = item.get("row", {})
        raw_model = row.get("fullname") or row.get("Model") or ""
        if not raw_model:
            continue
        model = normalize_name(raw_model, aliases)
        provider = infer_provider(raw_model)

        metrics = {
            "HF Avg": row.get("Average ⬆️"),
            "IFEval": row.get("IFEval"),
            "BBH": row.get("BBH"),
            "MATH Lvl 5": row.get("MATH Lvl 5"),
            "GPQA": row.get("GPQA"),
            "MMLU-PRO": row.get("MMLU-PRO"),
        }
        for metric, val in metrics.items():
            if isinstance(val, (int, float)):
                rows.append({
                    "model": model,
                    "provider": provider,
                    "source": "Open LLM Leaderboard",
                    "category": "General",
                    "metric": metric,
                    "score": round(float(val), 2),
                    "url": "https://huggingface.co/spaces/open-llm-leaderboard/open_llm_leaderboard",
                })
    return rows


def fetch_swebench(aliases: dict[str, str]) -> list[dict]:
    url = "https://raw.githubusercontent.com/SWE-bench/swe-bench.github.io/master/data/leaderboards.json"
    r = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    data = r.json()
    rows = []

    for board in data.get("leaderboards", []):
        board_name = board.get("name", "SWE-bench")
        for res in board.get("results", []):
            raw_model = res.get("name") or ""
            score = res.get("resolved")
            if not raw_model or not isinstance(score, (int, float)):
                continue
            rows.append({
                "model": normalize_name(raw_model, aliases),
                "provider": infer_provider(raw_model),
                "source": "SWE-bench",
                "category": "Coding",
                "metric": f"SWE-bench ({board_name})",
                "score": round(float(score), 2),
                "url": "https://www.swebench.com/",
            })
    return rows


def fetch_optional_artificial_analysis(aliases: dict[str, str]) -> list[dict]:
    api_key = os.getenv("AA_API_KEY", "").strip()
    if not api_key:
        return []
    url = "https://artificialanalysis.ai/api/v2/data/llms/models"
    r = requests.get(url, headers={"x-api-key": api_key, **HEADERS}, timeout=TIMEOUT)
    r.raise_for_status()
    data = r.json()
    rows = []

    for m in data.get("data", []):
        raw_name = m.get("name", "")
        if not raw_name:
            continue
        evals = m.get("evaluations", {}) or {}
        intel = evals.get("artificial_analysis_intelligence_index")
        if isinstance(intel, (int, float)):
            rows.append({
                "model": normalize_name(raw_name, aliases),
                "provider": (m.get("model_creator") or {}).get("name") or infer_provider(raw_name),
                "source": "Artificial Analysis",
                "category": "General",
                "metric": "AA Intelligence Index",
                "score": round(float(intel), 2),
                "url": "https://artificialanalysis.ai/leaderboards/models",
            })
        coding = evals.get("artificial_analysis_coding_index")
        if isinstance(coding, (int, float)):
            rows.append({
                "model": normalize_name(raw_name, aliases),
                "provider": (m.get("model_creator") or {}).get("name") or infer_provider(raw_name),
                "source": "Artificial Analysis",
                "category": "Coding",
                "metric": "AA Coding Index",
                "score": round(float(coding), 2),
                "url": "https://artificialanalysis.ai/leaderboards/models",
            })
    return rows


def main():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    aliases = load_aliases()

    collectors = [
        ("Open LLM Leaderboard", fetch_open_llm_hf),
        ("SWE-bench", fetch_swebench),
        ("Artificial Analysis", fetch_optional_artificial_analysis),
    ]

    all_rows = []
    status = []

    for name, fn in collectors:
        try:
            rows = fn(aliases)
            all_rows.extend(rows)
            status.append({"source": name, "ok": True, "rows": len(rows)})
            print(f"[OK] {name}: {len(rows)} entries")
        except Exception as e:
            status.append({"source": name, "ok": False, "error": str(e), "rows": 0})
            print(f"[WARN] {name} failed: {e}")

    dedup = {}
    for row in all_rows:
        key = (row["model"].lower(), row["source"], row["metric"])
        if key not in dedup or row["score"] > dedup[key]["score"]:
            dedup[key] = row

    final_rows = sorted(
        dedup.values(),
        key=lambda x: (x["source"], x["metric"], -x["score"]),
    )

    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "total_entries": len(final_rows),
        "total_models": len({r["model"] for r in final_rows}),
        "sources": status,
        "benchmarks": final_rows,
    }

    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    print(f"Wrote {len(final_rows)} entries to {OUT_PATH}")


if __name__ == "__main__":
    main()
