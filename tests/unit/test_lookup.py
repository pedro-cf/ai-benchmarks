"""Tests for .claude/scripts/lookup.py: a number must never be credited to the wrong model."""

import importlib.util
import json
from pathlib import Path

import pytest

PATH = Path(__file__).resolve().parents[2] / ".claude/scripts/lookup.py"
spec = importlib.util.spec_from_file_location("lookup", PATH)
lookup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lookup)

PAGE = "junk {" + json.dumps(
    {
        "models": [
            {"slug": "grok-4-7", "maker": {"name": "xAI"}, "rawScore": 0.574, "tokens": 9},
            {"slug": "claude-haiku-5-5", "name": "Claude Haiku 5.5 (Max)", "rawScore": 0.61},
            {"model_name": "claude-opus-5.6-xhigh", "results": [{"performance": {"mean": 2911.1}}]},
        ]
    }
)


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("Grok 4.7", [("grok-4-7", [("rawScore", 0.574)])]),
        ("Haiku 5.5", [("claude-haiku-5-5", [("rawScore", 0.61)])]),
        ("Opus 5.6", [("claude-opus-5.6-xhigh", [("results.0.performance.mean", 2911.1)])]),
        ("Sonnet 5.6", []),
    ],
)
def test_numbers_come_from_the_object_that_names_the_model(model, expected):
    assert list(lookup.objects(PAGE, model)) == expected
