"""Show what a leaderboard page says about a model, and which model each number belongs to.

Usage: python .claude/scripts/lookup.py <url> <model name> [<model name> ...]

Prints the visible text after each name, and the numbers in JSON objects that name the model.
"""

import html
import json
import re
import sys

import requests

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/140 Safari/537.36"}
NAME_KEYS = ("name", "shortName", "displayName", "label", "title", "model", "model_name", "slug")
SCORE_KEY = re.compile(r"score|elo|accuracy|rating|value|rate|mean|performance", re.I)
MAX_OBJECT = 400_000  # Characters. Larger objects are lists of many models.
SHOWN = 4


def simple(text):
    """Lowercase words and digits only, so "claude-opus-5.6" contains "Opus 5.6"."""
    return re.sub(r"[^a-z0-9]+", " ", str(text).lower()).strip()


def visible_text(page):
    """The page's text without scripts, styles and tags."""
    page = re.sub(r"<(script|style|svg)\b.*?</\1>", " ", page, flags=re.S)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page)).split())


def numbers(obj, path=""):
    """Every number under a key that looks like a score, as (path, number)."""
    for key, value in obj.items() if isinstance(obj, dict) else enumerate(obj):
        where = f"{path}{key}"
        if isinstance(value, (dict, list)):
            yield from numbers(value, f"{where}.")
        elif (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and SCORE_KEY.search(where)
        ):
            yield where, value


def objects(page, model):
    """JSON objects whose own name is the model, as (name, numbers)."""
    decoder = json.JSONDecoder()
    wanted = f" {simple(model)} "
    done = set()
    keys = "|".join(NAME_KEYS)
    for match in re.finditer(rf'"(?:{keys})":\s*"([^"]{{2,120}})"', page):
        if wanted not in f" {simple(match[1])} ":
            continue
        # The object that holds this key starts at the nearest "{" that is still open here.
        depth, start = 0, match.start()
        while start > 0 and match.start() - start < MAX_OBJECT:
            start -= 1
            if page[start] == "}":
                depth += 1
            elif page[start] == "{":
                if depth == 0:
                    break
                depth -= 1
        if start in done:
            continue
        done.add(start)
        try:
            obj, end = decoder.raw_decode(page, start)
        except ValueError:
            continue
        found = list(numbers(obj)) if end - start < MAX_OBJECT else []
        if found:
            yield match[1], found[:12]


def main():
    """Print the text and JSON evidence for each model."""
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    sys.stdout.reconfigure(encoding="utf-8")
    url, models = sys.argv[1], sys.argv[2:]
    response = requests.get(url, headers=HEADERS, timeout=45)
    response.raise_for_status()
    response.encoding = "utf-8"
    print(f"{response.url} ({len(response.text)} characters)")
    page = response.text.replace('\\"', '"')
    text = visible_text(response.text) if "<" in response.text[:200] else ""
    for model in models:
        print(f"\n== {model}")
        for match in list(re.finditer(re.escape(model), text, re.I))[:SHOWN]:
            print("  text:", text[match.start() : match.start() + 110])
        for name, found in list(objects(page, model))[:SHOWN]:
            print(f"  json: {name!r}", found)


if __name__ == "__main__":
    main()
