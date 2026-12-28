# AI Model Benchmarks

**See how the leading AI models compare: [pedro-cf.github.io/ai-benchmarks](https://pedro-cf.github.io/ai-benchmarks/)**

[![Chart and table comparing AI models across benchmarks](https://pedro-cf.github.io/ai-benchmarks/preview.png)](https://pedro-cf.github.io/ai-benchmarks/)

Leading AI models, including GPT, Claude, Gemini and Grok, side by side on public benchmarks covering coding, math, science, law, health and more.

One Overall win rate sums them up. Scores are never estimated, and benchmarks published by a company whose own models are compared don't count towards it. The page is free, needs no account and updates automatically.

## What you can do

- **Compare models** on each benchmark. The best score in every row is green.
- **See the big picture** in the Overall row, and how each model family has progressed in the chart.
- **Focus on what matters to you** by searching or filtering by subject. Overall and the chart follow your filters. The link keeps your filters, so you can share the view.
- **Check the source** by clicking a benchmark, or open a model's announcement by clicking its name.
- **Share the chart** with "Copy image", or take the data with you as CSV or JSON.

## How to read it

- **Overall** is how often a model beats the others on the benchmarks they share. 75% means it wins about three out of four comparisons, however narrow the wins. Benchmarks published by Anthropic, which makes two of the models, and overlapping Artificial Analysis indices are shown but not counted.
- **A blank cell** means no published score was found. Scores are never estimated.
- **Small gaps mean little.** Test settings differ between sources, and some scores are reported by the companies that make the models.

The (i) button on the page explains more.

## Where the scores come from

[Artificial Analysis](https://artificialanalysis.ai/), [Epoch AI](https://epoch.ai/benchmarks), [Arena](https://arena.ai/leaderboard), [Terminal-Bench](https://www.tbench.ai/) and [Anthropic's published results](https://www.anthropic.com/claude-opus-5-6-and-sonnet-5-6). Some scores are entered by hand, from these sources or a benchmark's own leaderboard.

Spotted a mistake or a missing score? [Open an issue](https://github.com/pedro-cf/ai-benchmarks/issues).

## Use the data

Everything on the page is in one JSON file, with no key needed:

```python
import requests

data = requests.get("https://pedro-cf.github.io/ai-benchmarks/data/benchmarks.json").json()
print(data["overall"])  # Overall win rate of each model, in percent
```

Each entry in `data["rows"]` is a benchmark with its `scores`, `unit`, `tags` and `url`. A model without a published score is left out of `scores`. Please credit the original sources when you reuse their scores.

## Support

Made by [pedro-cf](https://github.com/pedro-cf). If you find it useful, you can [buy me a coffee](https://www.buymeacoffee.com/pedro_cf).

<details>
<summary>Run your own copy</summary>

```bash
pip install -r requirements.txt
python scripts/fetch.py
python -m http.server 8000
```

Then open http://localhost:8000. For live Artificial Analysis data, set `AA_API_KEY` in your environment or in `.env`.

Choose the models in `data/models.json`, and the benchmark order, tags and links in `data/benchmark_info.json`. `data/benchmarks.json` is generated, so don't edit it by hand, and don't delete `data/history.json`, which keeps each day's Overall scores.

</details>

## License

The code is released under the [MIT License](LICENSE). Benchmark data belongs to its respective sources.
