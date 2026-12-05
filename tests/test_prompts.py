"""Tests for versioned prompt loading from prompts/."""
from __future__ import annotations

import pytest

from judge import JUDGE_PROMPTS
from prompt_loader import PROMPTS_DIR, load_prompt
from response import PROMPTS


def test_response_prompts_load_from_disk() -> None:
    assert load_prompt("response", "v1") == load_prompt("response", "naive")
    assert load_prompt("response", "v2") == load_prompt("response", "grounded")
    assert PROMPTS["naive"] == load_prompt("response", "v1")
    assert PROMPTS["grounded"] == load_prompt("response", "v2")


def test_judge_prompts_load_from_disk() -> None:
    assert JUDGE_PROMPTS["v1"] == load_prompt("judge", "v1")
    assert JUDGE_PROMPTS["v2"] == load_prompt("judge", "v2")
    assert "problems" in JUDGE_PROMPTS["v2"]


def test_changelogs_exist() -> None:
    for group in ("response", "judge", "baseline"):
        assert (PROMPTS_DIR / group / "CHANGELOG.md").is_file()


def test_baseline_prompts_load_and_keep_their_placeholders() -> None:
    assert "{yaml}" in load_prompt("baseline", "s2_context_v1")
    assert "{subset}" in load_prompt("baseline", "s3_context_v1")
    assert '"action"' in load_prompt("baseline", "base_v1")


def test_baseline_system_prompt_is_assembled_from_the_files() -> None:
    from types import SimpleNamespace

    import benchmark as bm
    from retrieval import BM25Index
    from semantic_context import load_semantic_layer

    layer = load_semantic_layer()
    ctx = SimpleNamespace(schema_text="SCHEMA_TEXT", yaml_text="YAML_TEXT", index=BM25Index(layer.metrics))
    q = SimpleNamespace(text="What is our ARR?")
    base = load_prompt("baseline", "base_v1")
    s1, s2, s3 = (bm.baseline_system_prompt(s, q, ctx) for s in ("s1", "s2", "s3"))
    assert s1.startswith(base) and "SCHEMA_TEXT" in s1 and "YAML_TEXT" not in s1
    assert s2.startswith(s1) and "YAML_TEXT" in s2
    assert s3.startswith(s1) and "arr" in s3 and "YAML_TEXT" not in s3


def test_unknown_prompt_raises_key_error() -> None:
    with pytest.raises(KeyError):
        load_prompt("response", "v999")
    with pytest.raises(KeyError):
        load_prompt("unknown_group", "v1")
