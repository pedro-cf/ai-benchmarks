"""Write the scores into the deployed page, so crawlers that do not run JavaScript can read them.

Usage: prerender.py <site-dir>    (a copy of index.html with data/benchmarks.json next to it)

Fills the empty table in <site-dir>/index.html and writes sitemap.xml. The page's own script
replaces this table when it loads, so the markup here must match renderHead and renderRow in
index.html.
"""

import json
import re
import sys
from decimal import ROUND_HALF_UP, Decimal
from html import escape
from pathlib import Path


def fmt(value, unit):
    """A score as the page shows it."""
    if unit == "%":
        # Same rounding as toFixed(1)
        return f"{Decimal(value).quantize(Decimal('0.1'), ROUND_HALF_UP)}%"
    return str(int(value)) if value == int(value) else str(value)


def linked(text, url):
    """The text as a link, or as plain text without a valid address."""
    if not re.match(r"https?://", url or "", re.I):
        return escape(text)
    return f'<a href="{escape(url)}" target="_blank" rel="noopener noreferrer">{escape(text)}</a>'


def cells(scores, models, unit, higher_is_better=True):
    """The score cells of a row, with the best one marked."""
    values = [scores.get(m) for m in models]
    known = [v for v in values if v is not None]
    best = (max if higher_is_better else min)(known) if len(known) > 1 else None
    out = []
    for v in values:
        attr = ' class="best"' if v is not None and v == best else ""
        out.append("<td></td>" if v is None else f"<td{attr}>{fmt(v, unit)}</td>")
    return "".join(out)


def render_head(data, models, count):
    """The table's header, with the Overall row."""
    color = {
        m: f"var(--s{i})" if i <= 8 else "var(--muted)" for i, m in enumerate(data["models"], 1)
    }
    names = "".join(
        f'<th scope="col" data-series style="--series: {color[m]}">'
        f"{linked(m, data['model_links'].get(m))}</th>"
        for m in models
    )
    head = (
        '<tr><th class="bench" scope="col">Benchmarks'
        f'<span class="count" id="count" aria-live="polite">{count}</span></th>{names}</tr>'
    )
    if data.get("overall"):
        head += (
            '\n<tr class="overall"><th class="bench" scope="row"><span class="name">Overall</span>'
            '<span class="sub">Average win rate vs. each other model</span></th>'
            f"{cells(data['overall'], models, '%')}</tr>"
        )
    return head


def render_row(row, models):
    """One benchmark's row."""
    tags = "".join(f'<span class="tag">{escape(t)}</span>' for t in row.get("tags", []))
    return (
        '<tr><th class="bench" scope="row">'
        f'<span class="name">{linked(row["benchmark"], row.get("url"))}</span>'
        f'<span class="tags">{tags}</span></th>'
        f"{cells(row['scores'], models, row['unit'], row.get('higher_is_better', True))}</tr>"
    )


def fill(page, start, placeholder, end, content):
    """Replace a placeholder that must be in the page exactly once."""
    if page.count(start + placeholder + end) != 1:
        raise SystemExit(f"[ERROR] expected exactly one {start}{placeholder}{end} in index.html")
    return page.replace(start + placeholder + end, start + content + end)


def main():
    """Fill the page and write the sitemap."""
    site = Path(sys.argv[1])
    data = json.loads((site / "data/benchmarks.json").read_text(encoding="utf-8"))
    page = (site / "index.html").read_text(encoding="utf-8")
    overall = data.get("overall") or {}
    models = sorted(
        data["models"], key=lambda m: -overall.get(m, -1)
    )  # Column order, as sortModels in index.html
    rows = [r for r in data["rows"] if any(r["scores"].get(m) is not None for m in models)]
    updated = data["updated_at"]

    page = fill(page, '<thead id="thead">', "", "</thead>", render_head(data, models, len(rows)))
    page = fill(
        page, '<tbody id="tbody">', "", "</tbody>", "\n".join(render_row(r, models) for r in rows)
    )
    page = fill(
        page,
        '<span id="meta">',
        "Loading…",
        "</span>",
        f"Last updated: {updated[:19].replace('T', ' ')} UTC",
    )
    url = re.search(r'<link rel="canonical" href="([^"]+)"', page).group(1)
    sitemap = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"  <url><loc>{url}</loc><lastmod>{updated[:10]}</lastmod></url>\n</urlset>\n"
    )

    # Written last, so an error above leaves the page as it was.
    (site / "index.html").write_text(page, encoding="utf-8")
    (site / "sitemap.xml").write_text(sitemap, encoding="utf-8")
    print(f"[OK] wrote {len(rows)} rows into index.html, and sitemap.xml")


if __name__ == "__main__":
    main()
