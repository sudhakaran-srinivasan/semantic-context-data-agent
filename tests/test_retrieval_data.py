"""Tests for the retrieval experiment's inputs: distractor metrics and the question file."""
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "evaluation"))

import pytest  # noqa: E402

import semantic_context as sc  # noqa: E402
from distractors import make_distractors  # noqa: E402

QUESTIONS = ROOT / "evaluation" / "retrieval_questions.csv"


@pytest.fixture(scope="module")
def layer() -> sc.SemanticLayer:
    return sc.load_semantic_layer()


def test_there_are_at_least_100_distractors_with_unique_names():
    names = [m.name for m in make_distractors()]
    assert len(names) >= 100
    assert len(names) == len(set(names))


def test_distractors_are_deterministic():
    assert make_distractors() == make_distractors()


def test_no_distractor_reuses_a_real_metric_name_or_synonym(layer):
    real_terms = {t.lower() for m in layer.metrics for t in (m.name, *m.synonyms)}
    for d in make_distractors():
        assert d.name.lower() not in real_terms
        assert not real_terms & {s.lower() for s in d.synonyms}, d.name


def test_some_distractors_are_deliberate_near_misses():
    names = {m.name for m in make_distractors()}
    assert {"trial_cancellations", "revenue_per_subscriber", "app_store_refunds"} <= names


def _rows() -> list[dict]:
    with QUESTIONS.open(newline="") as f:
        return list(csv.DictReader(f))


def test_question_file_has_the_agreed_questions():
    rows = _rows()
    assert len(rows) >= 12
    assert len({r["id"] for r in rows}) == len(rows)
    assert {r["expected_behavior"] for r in rows} <= {"answer", "clarify", "confirm", "decline", "limitation"}


def test_every_expected_metric_exists_in_the_layer(layer):
    real = {m.name for m in layer.metrics}
    for row in _rows():
        expected = {x for x in row["expected_metrics"].split("|") if x}
        assert expected <= real, row["id"]
        if row["expected_behavior"] == "answer":
            assert len(expected) == 1, row["id"]
        if row["expected_behavior"] == "confirm":
            assert len(expected) == 1, row["id"]  # one suggestion: "Did you mean X?"
        if row["expected_behavior"] == "clarify":
            assert len(expected) >= 2, row["id"]
