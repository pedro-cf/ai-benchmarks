"""Find newer versions of the featured models, and report them and data problems as GitHub issues.

fetch.py calls find_newer() with every model name its sources list. Run as a script (in CI, with
GH_TOKEN set), this opens one issue per new version and per alert from fetch.py. Featured
models are never switched automatically.
"""

import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NEW_VERSIONS_PATH = ROOT / "new_versions.json"
ALERTS_PATH = ROOT / "alerts.json"

# Words that describe a run or release stage rather than a different model.
NOISE = {
    "max",
    "xhigh",
    "high",
    "medium",
    "low",
    "minimal",
    "none",
    "unknown",
    "reasoning",
    "non",
    "thinking",
    "adaptive",
    "fallback",
    "together",
    "preview",
    "pre",
    "release",
    "beta",
    "exp",
    "latest",
}


def parse_name(name):
    """Split a slug into (words, version): "gpt-6.3-astra_high" -> (("gpt", "astra"), (6, 3))."""
    slug = name.strip().lower().split("/")[-1].split("_")[0]
    slug = re.sub(r"\d{4}-\d{2}-\d{2}|(?<![\d.])\d{4,8}(?!\d)", "", slug)
    slug = re.sub(r"\b([kv])(\d)", r"\1-\2", slug)  # k3.1 -> k-3.1
    words, version = [], []
    for token in re.split(r"[-.\s]+", slug):
        if token.isdigit() and len(token) <= 2:
            version.append(int(token))
        elif token and token not in NOISE:
            words.append(token)
    while version and version[-1] == 0:  # 1.0 equals 1
        version.pop()
    return tuple(words), tuple(version)


def find_newer(featured, tier_priority, seen):
    """Models newer than a featured one.

    That is the same line with a higher version, or the same brand with a higher major version.
    """
    models = {}
    for item in seen:
        words, version = parse_name(item["name"])
        if not words or not version:
            continue
        m = models.setdefault(
            (words, version), {"names": set(), "dates": set(), "scored_on": set()}
        )
        m["names"].add(item["name"].split("/")[-1].split("_")[0])
        if item["scored_on"]:  # None means the source only lists the model.
            m["scored_on"].add(item["scored_on"])
        if item["date"]:
            m["dates"].add(item["date"][:10])

    found = {}
    for model in featured:
        own = [parse_name(slug) for slug in tier_priority.get(model, [])]
        lines = {words for words, _ in own}
        current = max((version for _, version in own), default=())
        if not current:
            print(f"[WARN] Version check: no version number in the slugs of {model}")
            continue
        current_date = max(
            (min(models[k]["dates"]) for k in own if k in models and models[k]["dates"]), default=""
        )
        for (words, version), m in models.items():
            if not m["scored_on"]:
                continue
            same_line = words in lines and version > current
            next_major = words[0] in {w[0] for w in lines} and version[0] > current[0]
            if not (same_line or next_major):
                continue
            # Version numbers can mislead (Grok 4.20 came before Grok 4.7), so trust known dates.
            if current_date and m["dates"] and min(m["dates"]) <= current_date:
                continue
            key = (words, version)
            if key in found and (found[key]["same_line"] or not same_line):
                continue
            found[key] = {
                "id": "-".join(words) + " " + ".".join(map(str, version)),
                "name": min(m["names"], key=lambda n: (len(n), n)),
                "featured": model,
                "same_line": same_line,
                "scored_on": sorted(m["scored_on"]),
            }
    return sorted(found.values(), key=lambda n: n["id"])


def issue_text(new):
    """The title and body of the issue for a new version."""
    # Names come from external sites, so keep only characters a model name needs.
    clean = {k: re.sub(r"[^A-Za-z0-9 ._()-]", "", new[k]) for k in ("id", "name")}
    relation = (
        "a newer version of"
        if new["same_line"]
        else "from the same maker, with a higher major version than,"
    )
    scored = "\n".join(f"- {b}" for b in new["scored_on"])
    body = (
        f"`{clean['name']}` looks like {relation} **{new['featured']}**.\n\n"
        f"It has scores from {len(new['scored_on'])} source(s) the dashboard reads:\n\n{scored}\n\n"
        "To switch, update `data/models.json`; curated scores do not carry over. "
        "To ignore this version, close the issue and it will not be reported again.\n"
    )
    return f"New model version: {clean['id']}", body


def gh(*args, stdin=None):
    """Run the GitHub CLI and return its output."""
    return subprocess.run(  # noqa: S603  (no shell, and the arguments are our own)
        ["gh", *args],  # noqa: S607  (CI and local machines have gh in different folders)
        input=stdin,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def main():
    """Open or update an issue for every new version and alert."""
    newer = json.loads(NEW_VERSIONS_PATH.read_text(encoding="utf-8"))
    alerts = json.loads(ALERTS_PATH.read_text(encoding="utf-8"))
    print(f"{len(newer)} newer versions and {len(alerts)} alerts found")
    reports = [issue_text(new) for new in newer] + [(a["title"], a["body"]) for a in alerts]
    if not reports:
        return
    issues = json.loads(
        gh(
            "issue",
            "list",
            "--state",
            "all",
            "--limit",
            "1000",
            "--json",
            "title,state,number,body",
        )
    )
    existing = {i["title"]: i for i in issues}
    for title, body in reports:
        issue = existing.get(title)
        if issue is None:
            print(
                "Opened",
                gh("issue", "create", "--title", title, "--body-file", "-", stdin=body).strip(),
            )
        elif issue["state"] == "OPEN" and issue["body"].strip() != body.strip():
            gh("issue", "edit", str(issue["number"]), "--body-file", "-", stdin=body)
            print(f"Updated #{issue['number']}")


if __name__ == "__main__":
    main()
