# Model Benchmarks

**View the dashboard:** [pedro-cf.github.io/ai-benchmarks](https://pedro-cf.github.io/ai-benchmarks/)

[![Table comparing AI models across benchmarks](https://pedro-cf.github.io/ai-benchmarks/preview.png)](https://pedro-cf.github.io/ai-benchmarks/)

Compares flagship AI models across public benchmarks. The best score in each row is highlighted, and blank cells mean no score has been published.

## Data sources

- [Artificial Analysis](https://artificialanalysis.ai/)
- [Epoch AI](https://epoch.ai/benchmarks)
- [Arena](https://arena.ai/leaderboard)
- [Terminal-Bench](https://www.tbench.ai/)
- [Anthropic's Claude Opus 5.6 announcement](https://www.anthropic.com/claude-opus-5-6-and-sonnet-5-6)
- [SWE-bench](https://www.swebench.com/), once it lists the featured models
- A few scores that cannot be fetched, in `data/manual_overrides.json`

GitHub Actions refreshes the data and redeploys the page daily. If a source is down, its last published scores are kept.

## Run locally

```bash
pip install requests
python scripts/fetch.py
python -m http.server 8000
```

Then open http://localhost:8000. To fetch Artificial Analysis data, set `AA_API_KEY` in your environment or in `.env`.

## Customize

- `data/models.json`: featured models, their links and aliases
- `data/benchmark_info.json`: row order, tags and links
- `data/manual_overrides.json`: curated scores
- `index.html`: the page
- `preview.png`: fallback for the preview image, which is retaken on every update

`data/benchmarks.json` is generated, so don't edit it by hand. `data/history.json` stores each day's Overall scores and only ever grows, so don't delete it.

## Support

Made by [pedro-cf](https://github.com/pedro-cf). If you find this project useful, consider buying me a coffee!

[![Buy me a coffee](https://img.shields.io/badge/-Buy%20me%20a%20coffee-orange?logo=buy-me-a-coffee&logoColor=white&style=for-the-badge)](https://www.buymeacoffee.com/pedro_cf)

## License

The code is released under the [MIT License](LICENSE). Benchmark data belongs to its respective sources.
