# Model Benchmarks

**[View the dashboard](https://pedro-cf.github.io/ai-benchmarks/)**

Compares flagship AI models across public benchmarks. The best score in each row is highlighted, and blank cells mean no score has been published.

## Data sources

- [Artificial Analysis](https://artificialanalysis.ai/)
- [Epoch AI](https://epoch.ai/benchmarks)
- [SWE-bench](https://www.swebench.com/), once it lists the featured models
- Curated scores in `data/manual_overrides.json`

GitHub Actions refreshes the data and redeploys the page daily. If a source is down, its last published scores are kept.

## Run locally

```bash
pip install requests
python scripts/fetch.py
python -m http.server 8000
```

Then open http://localhost:8000. To fetch Artificial Analysis data, set `AA_API_KEY` in your environment or in `.env`.

## Customize

- `data/models.json`: featured models and their aliases
- `data/manual_overrides.json`: curated scores
- `index.html`: the page

`data/benchmarks.json` is generated, so don't edit it by hand.
