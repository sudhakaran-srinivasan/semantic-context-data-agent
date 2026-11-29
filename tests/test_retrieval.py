"""BM25 retrieval: rank metrics by how well their text matches a question."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "evaluation"))

import pytest  # noqa: E402

import semantic_context as sc  # noqa: E402
from retrieval import BM25Index, tokenize  # noqa: E402


def _metric(name: str, description: str, synonyms: tuple[str, ...] = ()) -> sc.Metric:
    return sc.Metric(name, description, synonyms, True, "owner", "period", None, (), (), "")


def test_tokenize_lowercases_and_splits_on_punctuation():
    assert tokenize("Our MRR, after fees?") == ["mrr", "after", "fees"]


def test_tokenize_treats_a_possessive_as_part_of_its_word_not_a_stray_letter():
    # "what's" must not leave a lone "s": a rare junk token would get a huge weight.
    assert tokenize("What's next month's MRR?") == ["next", "month", "mrr"]


def test_tokenize_drops_filler_words():
    assert tokenize("Tell me about the weather in Paris") == ["tell", "weather", "paris"]


def test_a_metric_sharing_the_questions_words_ranks_first():
    index = BM25Index([
        _metric("alpha", "counts apples"),
        _metric("beta", "counts oranges"),
    ])
    assert index.rank("how many oranges")[0][0].name == "beta"


def test_a_rare_word_outweighs_a_common_word():
    # "counts" appears in every document, "oranges" in only one: oranges is the stronger clue.
    index = BM25Index([
        _metric("a", "counts apples counts apples counts apples"),
        _metric("b", "counts oranges"),
        _metric("c", "counts pears"),
    ])
    assert index.rank("counts oranges")[0][0].name == "b"


def test_no_shared_words_returns_nothing():
    index = BM25Index([_metric("a", "counts apples")])
    assert index.rank("weather in Paris") == []


def test_top_k_limits_the_results():
    index = BM25Index([_metric(f"m{i}", "shared words here") for i in range(10)])
    assert len(index.rank("shared words", top_k=3)) == 3


def test_scores_are_sorted_best_first():
    index = BM25Index([_metric("a", "apples"), _metric("b", "apples and oranges"),
                       _metric("c", "oranges")])
    scores = [s for _, s in index.rank("apples oranges")]
    assert scores == sorted(scores, reverse=True)


def test_the_real_layer_finds_a_metric_from_its_exact_words():
    layer = sc.load_semantic_layer()
    index = BM25Index(layer.metrics)
    assert index.rank("number of cancellations")[0][0].name == "cancelled_subscribers"


# --- combined retriever: exact synonyms first, BM25 only as a fallback ---------------------------

from distractors import make_distractors  # noqa: E402
from retrieval import retrieve  # noqa: E402


@pytest.fixture(scope="module")
def layer_and_index():
    layer = sc.load_semantic_layer()
    return layer, BM25Index([*layer.metrics, *make_distractors()])


def _names(result) -> set[str]:
    return {m.name for m in result.metrics}


def test_an_exact_synonym_wins_even_when_look_alike_metrics_exist(layer_and_index):
    layer, index = layer_and_index
    result = retrieve("What's our MRR?", layer, index)  # BM25 alone ranks this wrong
    assert result.method == "synonym" and _names(result) == {"gross_mrr"}


def test_a_shared_synonym_returns_every_competing_metric(layer_and_index):
    layer, index = layer_and_index
    result = retrieve("What was our churn?", layer, index)
    assert result.method == "synonym"
    assert _names(result) == {"subscriber_churn_rate", "revenue_churn_rate"}


def test_a_paraphrase_falls_back_to_bm25_and_is_marked_as_a_suggestion(layer_and_index):
    layer, index = layer_and_index
    result = retrieve("What percent of our revenue walked out the door in October?", layer, index)
    assert result.method == "bm25"
    assert "revenue_churn_rate" in _names(result)


def test_nothing_matches_returns_method_none(layer_and_index):
    layer, index = layer_and_index
    result = retrieve("Tell me about the weather in Paris", layer, index)
    assert result.method == "none" and result.metrics == ()


# --- owner-curated exclusions: "this phrase looks like X but is NOT X" ------------------------------

def test_the_loader_reads_not_synonyms(layer_and_index):
    layer, _ = layer_and_index
    assert "annual revenue" in layer.get_metric("arr").not_synonyms


def test_an_excluded_phrase_blocks_a_bm25_suggestion(layer_and_index):
    layer, index = layer_and_index
    # BM25 alone would suggest ARR here. The owner said annual revenue is not ARR.
    assert "arr" in {m.name for m, _ in index.rank("What's our annual revenue?")}
    result = retrieve("What's our annual revenue?", layer, index)
    assert result.method == "none" and result.metrics == ()


def test_the_exclusion_does_not_block_the_metrics_real_name(layer_and_index):
    layer, index = layer_and_index
    result = retrieve("What is our annual recurring revenue?", layer, index)
    assert result.method == "synonym" and _names(result) == {"arr"}
