"""Fetch benchmark scores for the featured models and write data/benchmarks.json."""

import contextlib
import csv
import html
import io
import json
import math
import os
import re
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from version_check import find_newer, parse_name

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
MODELS_PATH = DATA_DIR / "models.json"
AA_SNAPSHOT_PATH = DATA_DIR / "aa_snapshot.json"
OVERRIDES_PATH = DATA_DIR / "manual_overrides.json"
INFO_PATH = DATA_DIR / "benchmark_info.json"
NEW_VERSIONS_PATH = ROOT / "new_versions.json"  # Read by version_check.py; not committed.
HISTORY_PATH = DATA_DIR / "history.json"  # Overall per day. Only ever grows.
ALERTS_PATH = ROOT / "alerts.json"  # Read by version_check.py; not committed.
OUT_PATH = DATA_DIR / "benchmarks.json"

TIMEOUT = 25
MAX_PAGES = 50
HEADERS = {"User-Agent": "ai-benchmarks/7.0 (github-actions)"}

EPOCH_ZIP_URL = "https://epoch.ai/data/benchmark_data.zip"
SWEBENCH_URL = (
    "https://raw.githubusercontent.com/SWE-bench/swe-bench.github.io/master/data/leaderboards.json"
)
TERMINAL_BENCH_URL = "https://www.tbench.ai/leaderboard/terminal-bench/4.1"
ANNOUNCEMENT_URL = "https://www.anthropic.com/claude-opus-5-6-and-sonnet-5-6"
ARENA_URL = (
    "https://datasets-server.huggingface.co/filter"  # Arena's own dataset, updated by Arena.
)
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
    (
        "otis_mock_aime_2024_2025.csv",
        "OTIS Mock AIME 2024-2025",
        "Best score (across scorers)",
        100.0,
        "%",
        1,
    ),
    (
        "frontiermath_tiers_1_3_v2.csv",
        "FrontierMath Tiers 1-3 v2",
        "Best score (across scorers)",
        100.0,
        "%",
        1,
    ),
    (
        "frontiermath_tier_4_v2.csv",
        "FrontierMath Tier 4 v2",
        "Best score (across scorers)",
        100.0,
        "%",
        1,
    ),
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
    (
        "mystery_game_puzzles.csv",
        "Mystery Game Puzzles",
        "Best score (across scorers)",
        100.0,
        "%",
        1,
    ),
    ("furniture_assembly.csv", "Furniture Assembly", "Best score (across scorers)", 100.0, "%", 1),
]

# Rows of the comparison tables in ANNOUNCEMENT_URL: (text in the row label, benchmark label, unit)
ANNOUNCEMENT_BENCHMARKS = [
    ("FrontierCode 2.0 Main", "FrontierCode 2.0", "%"),
    ("Terminal-Bench-Science 0.1", "Terminal-Bench-Science 0.1", "%"),
    ("Harvey LAB 2.0 (Elo)", "Harvey LAB 2.0", "Elo"),
    ("AutomationBench 1.5", "AutomationBench 1.5", "%"),
    ("HealthBench Professional (AA, raw)", "HealthBench Professional", "%"),
    ("BenchCAD 2.1 (with tools)", "BenchCAD 2.1 (with tools)", "%"),
    ("RoboDojo Sim", "RoboDojo Sim", "%"),
]
# Row sources that belong to a company whose models are in the table. See counts_in_overall.
MAKER_SOURCES = {
    "Anthropic announcement",
    "Claude Opus 5.6 system card",
    # The same rows, with blanks filled in by hand from the benchmark's own leaderboard.
    "Anthropic announcement + Artificial Analysis",
    "Anthropic announcement + Cognition",
    "Anthropic announcement + Zapier",
    "Claude Opus 5.6 system card + Artificial Analysis",
}
# (dataset config, benchmark label)
ARENA_BENCHMARKS = [("text", "Arena Text"), ("webdev", "Arena WebDev")]

ALERT_AFTER_DAYS = 3  # Report a live source that has failed for this long.
MIN_KEPT_SHARE = 0.8  # Refuse to publish when more scores than this disappear at once.
MIN_PAST_SCORES = 8  # The chart skips older models with fewer scores: too few for a fair win rate.
JUMP_LIMITS = {
    "%": 15,
    "score": 10,
    "Elo": 150,
}  # Report a score that moves more than this in one update.

_SUFFIX_RE = re.compile(
    r"(?:[_-](?:max|xhigh|high|medium|low|minimal|none|unknown|together|fallback|non-reasoning))+$"
)
_PAREN_TIER_RE = re.compile(
    r"\s*\([^)]*(?:max|xhigh|high|medium|low|thinking|\d{4}-?\d{2}-?\d{2})[^)]*\)\s*$", re.I
)


class RateLimitedError(RuntimeError):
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


class CachedSession:
    """Remembers successful downloads, so the chart can reuse what the table's sources fetched."""

    def __init__(self, session):
        """Wrap a requests session."""
        self.session, self.responses = session, {}

    def get(self, url, **kwargs):
        """Like requests.Session.get, but repeats of a successful request come from memory."""
        key = (url, json.dumps(kwargs.get("params"), sort_keys=True))
        if key not in self.responses:
            r = self.session.get(url, **kwargs)
            if not r.ok:
                return r
            self.responses[key] = r
        return self.responses[key]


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


def same_model(alias, model):
    """True when an alias has the model's words and version, ignoring maker, effort and date."""
    (a_words, a_version), (m_words, m_version) = (
        parse_name(n.replace("claude", "")) for n in (alias, model)
    )
    return sorted(a_words) == sorted(m_words) and (a_version == m_version or not m_version)


def load_config():
    """Read models.json, and stop if a name or alias in it is wrong."""
    with open(MODELS_PATH, encoding="utf-8") as f:
        cfg = json.load(f)
    featured = cfg.get("featured_models", [])
    aliases = {k.strip().lower(): v.strip() for k, v in cfg.get("aliases", {}).items()}
    tier_priority = {
        k.strip(): [s.strip().lower() for s in v] for k, v in cfg.get("tier_priority", {}).items()
    }
    if not featured:
        raise ValueError(f"{MODELS_PATH.name}: featured_models is empty")
    links = cfg.get("links", {})
    families = cfg.get("families", {})
    unknown = (set(aliases.values()) | set(tier_priority) | set(links) | set(families)) - set(
        featured
    )
    if unknown:
        raise ValueError(f"{MODELS_PATH.name}: names not in featured_models: {sorted(unknown)}")
    # An alias must name the same model: "Muse Wonder" and "Muse Wonder Full" are different ones.
    wrong = [f"{a!r} -> {m!r}" for a, m in aliases.items() if not same_model(a, m)]
    wrong += [
        f"{s!r} -> {m!r}"
        for m, slugs in tier_priority.items()
        for s in slugs
        if not same_model(s, m)
    ]
    if wrong:
        raise ValueError(f"{MODELS_PATH.name}: alias names a different model: {', '.join(wrong)}")
    for name in featured:
        if name not in links:
            print(f"[WARN] {name!r} has no link in {MODELS_PATH.name}: its name is not clickable")
        if name not in families:
            print(
                f"[WARN] {name!r} has no family in {MODELS_PATH.name}: it has no line in the chart"
            )
    return featured, aliases, tier_priority, links, families


def normalize_model(raw_name, featured, aliases):
    """The featured model a raw name stands for, or None."""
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
    """The benchmark's row in the matrix, created if it is new."""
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
    """Write one score, unless it is invalid or a higher-ranked one is there. Returns whether."""
    if not isinstance(score, (int, float)) or isinstance(score, bool) or not math.isfinite(score):
        return False
    if bench.get("unit", "%") == "%" and not 0 <= score <= 100:
        print(
            f"[WARN] {bench['benchmark']}: ignored {score}% for {model}, "
            "which is not a possible percentage"
        )
        return False
    row = ensure_row(matrix, bench)
    existing_status = row["provenance"].get(model)
    if existing_status is not None and PROVENANCE_RANK.get(status, 0) < PROVENANCE_RANK.get(
        existing_status, 0
    ):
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
    """Load a snapshot or override file into the matrix. Returns its rows and cells."""
    if not path.exists():
        return 0, 0
    with open(path, encoding="utf-8") as f:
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


def load_previous():
    """The last generated output: its scores cover for a source that is unavailable."""
    try:
        data = json.loads(OUT_PATH.read_text(encoding="utf-8"))
        rows = [r for r in data.get("rows", []) if isinstance(r, dict) and r.get("benchmark")]
        return rows, {s["source"]: s for s in data.get("sources", [])}, data
    except FileNotFoundError:
        return [], {}, {}
    except (OSError, ValueError, AttributeError, KeyError, TypeError) as e:
        print(f"[WARN] Could not read previous {OUT_PATH.name}: {e}")
        return [], {}, {}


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
    """Artificial Analysis' indices, through its API."""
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
                    raise RateLimitedError(
                        f"quota exhausted, retry after {r.headers.get('Retry-After', '?')}s"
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
            if not collected:
                raise ValueError("no models returned")
            all_models = collected
            used_endpoint = base_url
            break
        except RateLimitedError:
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
        seen.append(
            {
                "name": slug or name,
                "date": m.get("release_date") or "",
                "scored_on": "Artificial Analysis",
            }
        )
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
    """The benchmarks in Epoch AI's public zip."""
    r = session.get(EPOCH_ZIP_URL, timeout=45)
    r.raise_for_status()
    z = zipfile.ZipFile(io.BytesIO(r.content))

    # Build authoritative model_version -> canonical model mapping from Epoch metadata.
    ver_to_canon = {}
    if "model_metadata.csv" in z.namelist():
        meta_rows = csv.DictReader(
            io.StringIO(z.read("model_metadata.csv").decode("utf-8", errors="ignore"))
        )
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
        return normalize_model(raw_mv, featured, aliases) or normalize_model(
            raw_name, featured, aliases
        )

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
        # If this row was previously a snapshot row (e.g., CursorBench 4.1), tag its live source.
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
    """The SWE-bench leaderboards."""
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
        for res in board.get("results") or board.get("entries") or []:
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
                if upsert_cell(
                    matrix, meta, model, val, "live", f"Live SWE-bench ({matched_raw[model]})"
                ):
                    updated += 1
    note = ""
    if updated == 0:
        cutoff = f"latest entry {latest_date}" if latest_date else "no entries"
        note = f"upstream {cutoff} predates featured models"
    return updated, note, []


def write_best(matrix, featured, aliases, meta, tag, entries):
    """Write each featured model's best score from (raw name, score) entries.

    Most sources list several runs of a model.
    """
    best = {}
    for raw, value in entries:
        model = normalize_model(raw, featured, aliases)
        if model and (model not in best or value > best[model][0]):
            best[model] = (value, raw)
    return sum(
        upsert_cell(matrix, meta, m, v, "live", f"Live {tag} ({raw})")
        for m, (v, raw) in best.items()
    )


def fetch_terminal_bench(session, featured, aliases, matrix):
    """The Terminal-Bench leaderboard, read from its page."""
    r = session.get(TERMINAL_BENCH_URL, timeout=TIMEOUT)
    r.raise_for_status()
    entries = [
        (name, float(score))
        for name, score in re.findall(
            r'"model_display":\{[^{}]*"label":"([^"]+)"\}[^{}]*\},"metrics":\{"accuracy":([\d.]+)',
            r.text.replace('\\"', '"'),
        )
    ]
    meta = {
        "benchmark": "Terminal-Bench 4.1",
        "source": "Terminal-Bench",
        "unit": "%",
        "higher_is_better": True,
    }
    count = write_best(matrix, featured, aliases, meta, "Terminal-Bench", entries)
    if not count:
        raise RuntimeError(f"no featured models among {len(entries)} leaderboard entries")
    return count, f"{len(entries)} leaderboard entries", []


def fetch_announcement(session, featured, aliases, matrix):
    """The comparison tables in Anthropic's announcement."""
    r = session.get(ANNOUNCEMENT_URL, timeout=TIMEOUT)
    r.raise_for_status()
    r.encoding = "utf-8"

    def cells(row):
        texts = re.findall(r"<t[hd]\b[^>]*>(.*?)</t[hd]>", row, re.S)
        return [" ".join(html.unescape(re.sub(r"<[^>]+>", " ", t)).split()) for t in texts]

    found = {}
    for table in re.findall(r"<table.*?</table>", r.text, re.S):
        rows = [cells(tr) for tr in re.findall(r"<tr.*?</tr>", table, re.S)]
        models = [normalize_model(c, featured, aliases) for c in rows[0]] if rows else []
        for row in rows[1:]:
            if len(row) != len(models):
                continue  # Section labels span the whole row.
            for text, label, unit in ANNOUNCEMENT_BENCHMARKS:
                if text not in row[0]:
                    continue
                for model, value in zip(models[1:], row[1:], strict=True):
                    # Only an effort note may follow the number: others name a different model.
                    m = re.fullmatch(r"([\d.]+)%?(?: \w+ effort)?", value)
                    if model and m:
                        found.setdefault((label, unit), {})[model] = float(m[1])
    count = 0
    for (label, unit), scores in found.items():
        meta = {
            "benchmark": label,
            "source": "Anthropic announcement",
            "unit": unit,
            "higher_is_better": True,
        }
        for model, value in scores.items():
            count += upsert_cell(matrix, meta, model, value, "live", f"Live Anthropic ({model})")
    if not count:
        raise RuntimeError("no known benchmarks in the comparison tables")
    missing = [label for _, label, unit in ANNOUNCEMENT_BENCHMARKS if (label, unit) not in found]
    for label in missing:
        print(f"[WARN] Anthropic announcement: no row for {label}")
    return count, f"{len(found)} benchmarks", missing


def fetch_arena(session, featured, aliases, matrix):
    """Arena's leaderboards, from its Hugging Face dataset."""
    count, missing, errors = 0, [], []
    for config, label in ARENA_BENCHMARKS:
        entries = []
        try:
            for offset in range(0, 1000, 100):
                r = session.get(
                    ARENA_URL,
                    timeout=TIMEOUT,
                    params={
                        "dataset": "lmarena-ai/leaderboard-dataset",
                        "config": config,
                        "split": "latest",
                        "where": "\"category\"='overall'",
                        "offset": offset,
                        "length": 100,
                    },
                )
                r.raise_for_status()
                body = r.json()
                for item in body["rows"]:
                    # "DeepSeek-V4.1-Flash-20261214 (Max)": the date only marks a snapshot.
                    name = re.sub(r"-20\d{6}\b", "", item["row"]["model_name"])
                    entries.append((name, float(item["row"]["rating"])))
                if offset + 100 >= body["num_rows_total"]:
                    break
        except Exception as e:
            errors.append(f"{label}: {e}")
            missing.append(label)
            continue
        meta = {"benchmark": label, "source": "Arena", "unit": "Elo", "higher_is_better": True}
        found = write_best(matrix, featured, aliases, meta, "Arena", entries)
        count += found
        if not found:
            missing.append(label)
            print(f"[WARN] Arena: no featured models in {label}")
    if not count:
        raise RuntimeError("; ".join(errors) or "no featured models found")
    return count, "; ".join(errors), missing


def load_benchmark_info():
    """Tags and links per benchmark, keyed by lowercased name.

    File order is the dashboard's row order.
    """
    info = {}
    for order, entry in enumerate(json.loads(INFO_PATH.read_text(encoding="utf-8"))):
        key = entry["benchmark"].strip().lower()
        if key in info:
            raise ValueError(f"{INFO_PATH.name}: duplicate benchmark {entry['benchmark']!r}")
        if not entry.get("tags"):
            raise ValueError(f"{INFO_PATH.name}: no tags for {entry['benchmark']!r}")
        info[key] = {"order": order, "tags": entry["tags"], "url": entry.get("url", "")}
    return info


def win_rate(rows, scores, opponents):
    """Average head-to-head win rate (0-100) of one model's scores against others.

    `scores` is {lowercased benchmark: score}.

    Each pair is compared only on benchmarks where both have a score (a tie is half a win), and
    every opponent counts equally. Units need no conversion, and missing scores are never filled in.
    """
    rates = []
    for other in opponents:
        wins = []
        for row in rows:
            a, b = scores.get(row["benchmark"].lower()), row["scores"].get(other)
            if a is None or b is None:
                continue
            wins.append(0.5 if a == b else 1.0 if (a > b) == row["higher_is_better"] else 0.0)
        if not wins:
            return (
                None  # Without an overlap with every opponent the averages would not be comparable.
            )
        rates.append(sum(wins) / len(wins))
    return round(100.0 * sum(rates) / len(rates), 1) if rates else None


def counts_in_overall(row):
    """Whether a row counts towards Overall and the chart. The table shows every row either way."""
    if row["source"] in MAKER_SOURCES:
        return False  # Picked and published by a company whose own models are being compared.
    # Artificial Analysis' indices reuse the same tests, so only the general one counts.
    return not row["benchmark"].startswith("AA ") or row["benchmark"] == "AA Intelligence Index"


def scores_of(rows, model):
    """One model's scores, {lowercased benchmark: score}."""
    return {r["benchmark"].lower(): r["scores"][model] for r in rows if model in r["scores"]}


def overall_scores(rows, featured):
    """The Overall row: {model: win rate}."""
    rows = [r for r in rows if counts_in_overall(r)]
    overall = {
        m: win_rate(rows, scores_of(rows, m), [o for o in featured if o != m]) for m in featured
    }
    return {m: v for m, v in overall.items() if v is not None}


def family_progress(session, featured, aliases, families, rows):
    """The chart: {featured model: [[release date, win rate, name], ...]}.

    Each list ends with the featured model itself.

    Earlier models of the same family get the Overall calculation against the same opponents as the
    featured model, from the same sources. Only releases that raised the family's best are kept.

    Also returns {featured model: [[release date, name, {benchmark: score}], ...]}: every earlier
    model with enough scores, except on model makers' rows, so the page can redo the chart for the
    benchmarks a filter leaves.
    """
    independent = [r for r in rows if r["source"] not in MAKER_SOURCES]
    rows = [r for r in rows if counts_in_overall(r)]
    z = zipfile.ZipFile(io.BytesIO(session.get(EPOCH_ZIP_URL, timeout=45).content))
    listed = csv.DictReader(
        io.StringIO(z.read("epoch_capabilities_index/eci_scores.csv").decode("utf-8"))
    )
    released, past = {}, {}
    for row in sorted(listed, key=lambda r: r["date"]):
        name, day = row["Display name"] or row["Model"], row["date"]
        model = normalize_model(name, featured, aliases)
        if model:
            released.setdefault(model, (day, name))
        elif day and row["Accessibility group"] != "Other":  # "Other": not open to the public.
            slug = name.lower().replace("-", " ") + " "
            family = next(
                (m for m, prefix in families.items() if slug.startswith(prefix + " ")), None
            )
            if family:
                past[name] = (day, family)

    # Sources spell names differently: "Opus 5" for "Claude Opus 5", or "gemini-3.1-pro-preview" or
    # "gemini-3-1-pro" for "Gemini 3.1 Pro".
    matrix, names = {}, {}
    for name in past:
        for base in {name.lower(), name.lower().removeprefix("claude ")}:
            for spelling in (
                base,
                base.replace(" ", "-"),
                base.replace(" ", "-").replace(".", "-"),
            ):
                names.update(
                    {spelling: name, spelling + " preview": name, spelling + "-preview": name}
                )
    # Incomplete downloads raise, so the previous chart stays.
    # (A benchmark without older models is fine.)
    for fn, _, score_col, *_ in EPOCH_BENCHMARKS:
        if (
            fn not in z.namelist()
            or score_col not in z.read(fn).decode("utf-8", errors="ignore").split("\n")[0]
        ):
            raise RuntimeError(f"Epoch AI: {fn} or its score column is missing")
    with contextlib.redirect_stdout(
        io.StringIO()
    ):  # The table's run already reported on these sources.
        fetch_epoch_ai(session, list(past), names, matrix, [])
        fetch_terminal_bench(session, list(past), names, matrix)
        _, arena_errors, _ = fetch_arena(session, list(past), names, matrix)
        if arena_errors:
            raise RuntimeError(arena_errors)
        # Without Artificial Analysis this raises and the previous chart stays, so points do not
        # jump with its quota.
        slugs = {name: [n for n, m in names.items() if m == name and " " not in n] for name in past}
        efforts = {
            name: [
                s + e
                for e in ("", "-max", "-xhigh", "-high", "-medium", "-low")
                for s in slugs[name]
            ]
            for name in past
        }
        fetch_artificial_analysis(session, list(past), names, efforts, matrix, [])
    past_rows = list(matrix.values())

    progress, releases = {}, {}
    for model, (released_on, own_name) in released.items():
        steps, earlier = [], []
        for name, (day, family) in past.items():
            if family != model or day >= released_on:
                continue
            scores = scores_of(past_rows, name)
            # Artificial Analysis' indices do not count: one source alone is too little evidence.
            shared = [
                r
                for r in rows
                if r["benchmark"].lower() in scores and not r["benchmark"].startswith("AA ")
            ]
            value = win_rate(rows, scores, [o for o in featured if o != model])
            if len(shared) < MIN_PAST_SCORES or value is None:
                continue
            earlier.append(
                [
                    day,
                    name,
                    {
                        r["benchmark"]: scores[r["benchmark"].lower()]
                        for r in independent
                        if r["benchmark"].lower() in scores
                    },
                ]
            )
            if not steps or value > steps[-1][1]:
                if steps and steps[-1][0] == day:
                    steps.pop()  # One point per day, or the page cannot draw the curve.
                steps.append([day, value, name])
        progress[model] = steps + [[released_on, None, own_name]]
        releases[model] = earlier
    return progress, releases


def finalize_rows(featured, matrix, info):
    """The rows to publish, in dashboard order, and the number of cells per provenance."""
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
            print(
                f"[WARN] {row['benchmark']!r} is not in {INFO_PATH.name}: "
                "shown last, without tags or link"
            )
            meta = unlisted
        for m in models:
            totals[row["provenance"][m]] += 1
        rows_out.append(
            {
                "benchmark": row["benchmark"],
                "tags": meta["tags"],
                "source": row["source"],
                "url": meta["url"],
                "unit": row["unit"],
                "higher_is_better": row["higher_is_better"],
                "counts_in_overall": counts_in_overall(row),
                "scores": {m: row["scores"][m] for m in models},
                "provenance": {m: row["provenance"][m] for m in models},
                "cell_notes": {m: row["cell_notes"][m] for m in models},
            }
        )

    return rows_out, totals


def check_against_previous(previous_rows, rows_out, featured):
    """Stop when many scores vanish at once, and return alerts for scores that moved a lot."""
    new = {r["benchmark"].lower(): r for r in rows_out}
    before = kept = 0
    alerts = []
    for prev in previous_rows:
        row = new.get(prev["benchmark"].lower(), {"scores": {}})
        limit = JUMP_LIMITS.get(prev.get("unit"))
        for model, old in (prev.get("scores") or {}).items():
            if model not in featured:
                continue
            before += 1
            value = row["scores"].get(model)
            if value is None:
                continue
            kept += 1
            if limit and row["unit"] == prev["unit"] and abs(value - old) > limit:
                alerts.append(
                    {
                        "title": f"Check score: {model} on {row['benchmark']} "
                        f"went from {old} to {value}",
                        "body": "This is a large change for one update. "
                        "It may be real, or the source may have changed.\n"
                        f"Source: {row['source']}. The new score is already published.\n",
                    }
                )
    if before and kept / before < MIN_KEPT_SHARE:
        raise SystemExit(
            f"Only {kept} of {before} published scores are left; keeping the existing output"
        )
    return alerts


def update_history(overall, day):
    """Record the day's Overall scores.

    A later run on the same day replaces them; other days are never touched.
    """
    history = {}
    if HISTORY_PATH.exists():
        # An unreadable file must stop the run: starting over would erase the past.
        history = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
    history[day] = overall
    lines = [
        f"  {json.dumps(d)}: {json.dumps(history[d], ensure_ascii=False)}" for d in sorted(history)
    ]
    tmp = HISTORY_PATH.with_suffix(".tmp")
    tmp.write_text("{\n" + ",\n".join(lines) + "\n}\n", encoding="utf-8", newline="\n")
    os.replace(tmp, HISTORY_PATH)
    print(f"[OK] History: {len(history)} days")


def write_json_atomic(path, payload):
    """Write via a temp file so an interrupted run cannot leave truncated JSON behind."""
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def main():
    """Fetch every source and write the output files."""
    load_dotenv()
    featured, aliases, tier_priority, links, families = load_config()
    info = load_benchmark_info()
    previous_rows, previous_sources, previous = load_previous()
    now = datetime.now(UTC)
    alerts = []
    session = CachedSession(make_session())
    matrix = {}
    sources_status = []
    seen = []  # Every model name the live sources list, for the new-version check.

    # Tier 1: verified snapshots, superseded cell by cell by live data.
    for name, path, prefix in (
        ("Artificial Analysis Snapshot", AA_SNAPSHOT_PATH, "Verified AA snapshot"),
        ("Curated scores", OVERRIDES_PATH, "Curated"),
    ):
        n_rows, n_cells = load_json_benchmarks(path, "snapshot", prefix, matrix, featured)
        sources_status.append(
            {
                "source": name,
                "ok": n_cells > 0,
                "rows": n_rows,
                "cells": n_cells,
                "tier": "snapshot",
                "note": "",
            }
        )

    # Tier 2: live sources. If one fails, its last published scores are kept.
    live_sources = (
        (
            "Artificial Analysis API",
            "AA API",
            lambda: fetch_artificial_analysis(
                session, featured, aliases, tier_priority, matrix, seen
            ),
        ),
        (
            "Epoch AI Benchmark Data",
            "Epoch AI",
            lambda: fetch_epoch_ai(session, featured, aliases, matrix, seen),
        ),
        (
            "Terminal-Bench",
            "Terminal-Bench",
            lambda: fetch_terminal_bench(session, featured, aliases, matrix),
        ),
        (
            "Anthropic announcement",
            "Anthropic",
            lambda: fetch_announcement(session, featured, aliases, matrix),
        ),
        ("Arena", "Arena", lambda: fetch_arena(session, featured, aliases, matrix)),
        ("SWE-bench", "SWE-bench", lambda: fetch_swebench(session, featured, aliases, matrix)),
    )
    for name, tag, fetch in live_sources:
        status = {"source": name, "ok": True, "cells": 0, "tier": "live"}
        try:
            status["cells"], status["note"], unavailable = fetch()
            print(
                f"[OK] {name}: {status['cells']} live cells"
                + (f" ({status['note']})" if status["note"] else "")
            )
        except Exception as e:
            unavailable = None  # Every benchmark from this source.
            since = previous_sources.get(name, {}).get("failing_since") or now.strftime("%Y-%m-%d")
            status.update(ok=False, error=str(e), failing_since=since)
            if (now.date() - datetime.strptime(since, "%Y-%m-%d").date()).days >= ALERT_AFTER_DAYS:
                alerts.append(
                    {
                        "title": f"{name} has been failing since {since}",
                        "body": "Its last published scores are still shown, "
                        "but they are no longer updated.\n"
                        "The error is in the log of the latest workflow run.\n",
                    }
                )
            print(f"[WARN] {name}: {e}")
        if unavailable is None or unavailable:
            carried = carry_forward(previous_rows, matrix, featured, tag, unavailable)
            status["carried_forward"] = carried
            print(f"[INFO] {name}: kept {carried} previously published cells")
        sources_status.append(status)

    rows_out, totals = finalize_rows(featured, matrix, info)
    if not rows_out:
        raise SystemExit("No benchmark scores collected; keeping the existing output")
    alerts += check_against_previous(previous_rows, rows_out, featured)
    write_json_atomic(ALERTS_PATH, alerts)
    for a in alerts:
        print(f"[WARN] {a['title']}")
    newer = find_newer(featured, tier_priority, seen)
    write_json_atomic(NEW_VERSIONS_PATH, newer)
    for n in newer:
        print(f"[INFO] Newer than {n['featured']}: {n['name']} ({len(n['scored_on'])} benchmarks)")

    total_possible = len(rows_out) * len(featured)
    total_filled = sum(totals.values())
    pct = round((total_filled / total_possible) * 100.0, 1)

    overall = overall_scores(rows_out, featured)
    if overall:
        update_history(overall, now.strftime("%Y-%m-%d"))
    try:
        progress, releases = family_progress(session, featured, aliases, families, rows_out)
        print(f"[OK] Chart: {sum(map(len, progress.values()))} releases")
    except Exception as e:  # The chart must not cost the table its update.
        progress, releases = previous.get("progress") or {}, previous.get("releases") or {}
        print(f"[WARN] Chart: {e!r}; keeping the previous one")
    # A line always ends on the featured model's current Overall.
    progress = {
        m: progress[m][:-1] + [[progress[m][-1][0], overall[m], progress[m][-1][2]]]
        for m in featured
        if progress.get(m) and m in overall
    }
    write_json_atomic(
        OUT_PATH,
        {
            "updated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "models": featured,
            "model_links": links,
            "coverage": {"filled": total_filled, "total": total_possible, "pct": pct, **totals},
            "sources": sources_status,
            "overall": overall,
            "progress": progress,
            "releases": {m: releases[m] for m in featured if releases.get(m)},
            "rows": rows_out,
        },
    )
    print(
        f"Wrote {len(rows_out)} rows x {len(featured)} models -> {OUT_PATH} "
        f"({total_filled}/{total_possible} = {pct}% | "
        f"live={totals['live']}, snapshot={totals['snapshot']})"
    )


if __name__ == "__main__":
    main()
