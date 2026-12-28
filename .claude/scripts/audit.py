"""Check the hardcoded parts of the dashboard against what its sources publish today.

Usage: python .claude/scripts/audit.py

Read-only: it writes nothing in the repository. Uses about 5 requests of the AA key's quota (100).
Every section is independent, so one that fails prints an error and the others still run.
"""

import contextlib
import csv
import io
import re
import sys
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "scripts"))
import fetch  # noqa: E402  (needs the path set above)

SITE = "https://pedro-cf.github.io/ai-benchmarks/"
BROWSER = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/140 Safari/537.36"}
AA_INDEX = "artificial_analysis_intelligence_index"
MIN_FEATURED = (
    5  # An unused Epoch AI file is worth a look when it covers this many featured models.
)


def check_live(_session, config):
    """The deployed page: its age, failed sources, and Overall calculated again."""
    data = requests.get(f"{SITE}data/benchmarks.json", timeout=30).json()
    page = requests.get(SITE, timeout=30).text
    updated = datetime.fromisoformat(data["updated_at"].replace("Z", "+00:00"))
    hours = (datetime.now(timezone.utc) - updated).total_seconds() / 3600
    print(f"updated {hours:.1f} hours ago, {data['coverage']}")
    print("failed sources:", [s["source"] for s in data["sources"] if not s["ok"]] or "none")
    same = fetch.overall_scores(data["rows"], data["models"]) == data["overall"]
    print("Overall recalculated:", "matches" if same else "DIFFERS (or main is not deployed yet)")
    print("same models as models.json:", data["models"] == config[0])
    missing = [
        r["benchmark"] for r in data["rows"] if fetch.html.escape(r["benchmark"]) not in page
    ]
    print("rows missing from the prerendered HTML:", missing or "none")
    print("Overall:", data["overall"])


def check_cells(_session, config):
    """Blank cells, hand-entered cells, and models shown with several dated snapshots."""
    data = requests.get(f"{SITE}data/benchmarks.json", timeout=30).json()
    dates = {}
    for row in data["rows"]:
        blank = [m for m in config[0] if m not in row["scores"]]
        manual = [m for m, p in row["provenance"].items() if p == "snapshot"]
        if blank or manual:
            print(f"{row['benchmark']}: blank {blank or 'none'}; by hand {manual or 'none'}")
        for model, note in row["cell_notes"].items():
            for day in re.findall(r"(?<!\d)(?:20\d\d)?((?:0[1-9]|1[0-2])[0-3]\d)(?!\d)", note):
                dates.setdefault(model, {}).setdefault(day, []).append(row["benchmark"])
    for model, days in dates.items():
        if len(days) > 1:
            print(f"DIFFERENT SNAPSHOTS of {model}: {days}")


def check_family(session, config):
    """Models of a featured family that are newer or score higher, even if unreported."""
    featured, aliases, tiers, _, families = config
    with contextlib.redirect_stdout(io.StringIO()):
        fetch.load_dotenv()
        seen = []
        fetch.fetch_artificial_analysis(session, featured, aliases, tiers, {}, seen)
    listed = [
        m
        for (url, _), r in session.responses.items()
        if "artificialanalysis" in url
        for m in r.json()["data"]
    ]

    def index(model):
        return (model.get("evaluations") or {}).get(AA_INDEX) or 0

    for name in featured:
        brand = families[name].split()[0]
        own = max(
            (m for m in listed if fetch.normalize_model(m["slug"], featured, aliases) == name),
            key=index,
            default=None,
        )
        if own is None:
            print(f"{name}: not found on Artificial Analysis")
            continue
        others = {}
        for m in listed:
            if not m["slug"].startswith(brand) or fetch.normalize_model(
                m["slug"], featured, aliases
            ):
                continue
            base = re.sub(r"-(?:max|xhigh|high|medium|low|minimal|non-reasoning)$", "", m["slug"])
            newer = (m.get("release_date") or "") > (own.get("release_date") or "")
            if (index(m) > index(own) or newer) and index(m) >= others.get(base, (-1,))[0]:
                others[base] = (index(m), m.get("release_date"))
        print(
            f"{name} (index {index(own)}, {own.get('release_date')}):",
            sorted(others.items(), key=lambda o: -o[1][0])[:6] or "nothing newer or higher",
        )
    print("reported by the version check:", fetch.find_newer(featured, tiers, seen) or "none")


def check_epoch(session, config):
    """Epoch AI benchmarks the dashboard does not use, but that cover many featured models."""
    featured, aliases = config[:2]
    archive = zipfile.ZipFile(io.BytesIO(session.get(fetch.EPOCH_ZIP_URL, timeout=60).content))

    def rows(name):
        return list(
            csv.DictReader(io.StringIO(archive.read(name).decode("utf-8", errors="ignore")))
        )

    groups = {r["model_version"]: r.get("model_group") for r in rows("model_metadata.csv")}
    used = {b[0] for b in fetch.EPOCH_BENCHMARKS}
    for name in sorted(archive.namelist()):
        if not name.endswith(".csv") or "/" in name or name == "model_metadata.csv" or name in used:
            continue
        found = set()
        for row in rows(name):
            version = (row.get("Model version") or "").strip()
            for candidate in (groups.get(version), version, row.get("Name")):
                found.add(fetch.normalize_model(candidate, featured, aliases))
        found.discard(None)
        if len(found) >= MIN_FEATURED:
            print(
                f"{name}: {len(found)} of {len(featured)}, without {sorted(set(featured) - found)}"
            )


def check_links(_session, _config):
    """Links that fail or have moved. 403 and 503 often mean only that the site blocks scripts."""
    text = "".join(
        (ROOT / f).read_text(encoding="utf-8")
        for f in ("data/benchmark_info.json", "data/models.json", "README.md", "index.html")
    )
    urls = sorted({u.split("#")[0] for u in re.findall(r"https://[^\s\"'`,)<>\\]+", text)})

    def status(url):
        try:
            r = requests.get(url, headers=BROWSER, timeout=20, stream=True)
            r.close()
            return url, r.status_code, r.url
        except requests.RequestException as e:
            return url, type(e).__name__, url

    with ThreadPoolExecutor(12) as pool:
        for url, code, final in pool.map(status, urls):
            if code != 200:
                print(code, url)
            elif final.split("?")[0].rstrip("/") != url.split("?")[0].rstrip("/"):
                print("moved", url, "->", final)
    print(f"{len(urls)} links checked")


def main():
    """Run every section, and report the ones that failed."""
    sys.stdout.reconfigure(encoding="utf-8")
    config = fetch.load_config()
    session = fetch.CachedSession(fetch.make_session())
    failed = []
    for title, check in (
        ("Live page", check_live),
        ("Cells", check_cells),
        ("Model families", check_family),
        ("Unused Epoch AI benchmarks", check_epoch),
        ("Links", check_links),
    ):
        print(f"\n== {title}")
        try:
            check(session, config)
        except Exception as e:  # One source being down must not hide the other sections.
            failed.append(title)
            print(f"[ERROR] {e!r}")
    if failed:
        raise SystemExit(f"\nNot checked: {', '.join(failed)}")


if __name__ == "__main__":
    main()
