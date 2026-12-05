"""Tests for versioned prompt loading from prompts/."""
from __future__ import annotations

import pytest

from judge import JUDGE_PROMPTS
from prompts import PROMPTS_DIR, load_prompt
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
    assert (PROMPTS_DIR / "response" / "CHANGELOG.md").is_file()
    assert (PROMPTS_DIR / "judge" / "CHANGELOG.md").is_file()


def test_unknown_prompt_raises_key_error() -> None:
    with pytest.raises(KeyError):
        load_prompt("response", "v999")
    with pytest.raises(KeyError):
        load_prompt("unknown_group", "v1")
