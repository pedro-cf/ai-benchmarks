---
name: refresh-benchmarks
description: Health check and refresh of this dashboard. Finds outdated hardcodes (models, benchmark versions, links, typed text), bugs on the live page, and blank cells that now have a published score, then makes the approved edits and deploys them. Use when the user asks to check the page, refresh it, look for anything outdated or broken, or fill blanks.
argument-hint: "[optional focus, e.g. blanks, links, models]"
---

# Refresh the benchmarks dashboard

Check first, then propose, then edit. Change nothing before the user has chosen. If the user gave a focus, do only that part: $ARGUMENTS

`CLAUDE.md` has the rules of the pipeline. This file has only the procedure and the traps.

## 1. Check

Run these in parallel:

- `git fetch`, then `git status -sb`. Local `main` is usually behind, because CI commits data every few hours. Pull with `--ff-only`.
- `gh run list -L 15`, `gh issue list --state all`, and `gh run view <id> --log` of the latest run, searched for `WARN` and `##[warning]`.
- `python .claude/scripts/audit.py` (seconds, read-only, about 5 requests of the shared AA quota of 100, so do not repeat it needlessly).
- The live page in headless Chrome: screenshots of `/`, `?category=Legal`, `?complete=1` and a 520 px wide window. Look at them. Add `--enable-logging=stderr` and search for `CONSOLE`. Use `--user-data-dir` in the scratchpad.

How to read the audit:

- **Model families** also lists relatives the version check skips on purpose: it only reports the same line with a higher version, or a higher major version. A relative that scores a little higher is not enough to switch: check that Terminal-Bench and Epoch AI have scored it, or the column becomes mostly blank. Whether to switch is the user's decision.
- **DIFFERENT SNAPSHOTS** means that rows use different dated versions of one model. Live scores outrank hand-entered ones, so those rows wait for their source.
- **Links:** 403 from Arena and Buy Me a Coffee, 400 from GoatCounter and a passing 503 are normal. The system card, `kimi.com` and `tbench.ai` always redirect. Update a moved link only if the old address itself redirects to the new one.
- A new version number on a benchmark's page is not yet a new leaderboard. Terminal-Bench linked to a dataset "5" while its leaderboard was still 4.1. Compare the entries.
- Compare the text typed into `index.html` and `README.md` with the data (see "Hand-written facts" in `CLAUDE.md`).

## 2. Look for blanks

Epoch AI, Arena, Terminal-Bench and Artificial Analysis' indices are fetched on every run, so a blank there means the source has no score. Look at the benchmark's own leaderboard instead. `lookup.py` prints the text and the JSON object that names the model; run several in parallel:

`python .claude/scripts/lookup.py <url> "Kimi K3.1 Pro" "Grok 4.7"`

| Benchmark | Page | Trap |
|---|---|---|
| FrontierCode 2.0 | `cognition.com/frontiercode` | First percentage (Score), not the pass rate |
| AutomationBench 1.5 | `zapier.com/benchmarks` | |
| HLE Diamond, no tools | `artificialanalysis.ai/evaluations/hle-diamond` | `score` is a fraction |
| GDPval-AA, AA-Briefcase | `artificialanalysis.ai/evaluations/gdpval-aa`, `.../aa-briefcase` | |
| HealthBench Professional | `artificialanalysis.ai/evaluations/healthbench` | `rawScore` of the first dataset, not `score` |
| GDP.pdf | `surgehq.ai/benchmarks/gdp-pdf` | First list only; later ones use another metric |
| ALE-Bench | `sakanaai.github.io/ALE-Bench-Leaderboard/data/results_summary.json` | `overall_results.0.performance.all.mean` |
| CursorBench 4.1 | `cursor.com/cursorbench` | Shortens names ("Gemini Neon") |
| FrontierSWE | `frontierswe.com` | The percentage in the text, not `performance` in the JSON |
| ARC-AGI-2 | `arcprize.org/leaderboard` | `v2_Semi_Private` |

Not comparable, so do not use: Artificial Analysis' own versions of GDP.pdf, FrontierCode, AutomationBench and Harvey LAB; other people's RoboDojo results; full HLE for HLE Diamond. Terminal-Bench-Science differs between Artificial Analysis, its official board and the makers, so ask before using one.

A score may be used only if **all** of these are true:

1. It is on the benchmark owner's page, the model maker's page, Artificial Analysis or Epoch AI. Never read it off a chart, estimate it or take it from a news site.
2. The benchmark version and the variant (tools, subset, metric) are the same.
3. The number belongs to exactly that model. "Muse Wonder Full" is not "Muse Wonder". A name that merely stands close to a number in the page source proves nothing: use the `json:` lines or the text of the row.
4. The same page agrees with the scores already in that row (equal, or a few points for a separate run). If it does not, it is another setup.
5. It is the newest dated snapshot of the model, at its highest effort.

Search the web only for benchmarks that are not in the table. If a subagent does that, check each of its values with `lookup.py` before proposing it.

## 3. Propose

Show a table of benchmark, model, score and source link, plus the other fixes, and what was left out and why. Calculate the effect on Overall before asking: add the scores to a copy of the rows and call `overall_scores` from `scripts/fetch.py`. Then ask which edits to make, and whether to commit and push. A push deploys the page.

## 4. Edit

- **Scores:** `data/manual_overrides.json`. Update its `note` and `checked_on`.
- **`source` decides whether a row counts towards Overall.** Overrides load first, so their `source` stays on rows that only Anthropic publishes. Name it `Anthropic announcement + <site>` or `Claude Opus 5.6 system card + <site>`, and add that exact text to `MAKER_SOURCES` in `scripts/fetch.py`. Otherwise the row silently starts to count.
- **Links:** `data/benchmark_info.json` should point to the page that shows the most of the row's scores.
- **GitHub Actions:** read the release notes of each new major version for breaking changes first.

## 5. Test and publish

1. Run `python scripts/fetch.py`, then compare `data/benchmarks.json` with `git show HEAD:data/benchmarks.json`: only the intended cells may differ (live scores can also move), and `counts_in_overall` must be the same in every row.
2. Restore the generated files with `git checkout -- data/benchmarks.json data/history.json`. CI writes them again; committing them causes conflicts.
3. Open every new link once.
4. If approved, commit and push, wait for the run with `gh run watch <id> --exit-status`, then check that the live `data/benchmarks.json` has the new scores and no failed source.

In the report, say which scores were entered by hand (they do not update themselves), what is still blank and why, and what to look at next time.
