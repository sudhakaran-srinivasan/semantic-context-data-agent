"""BM25 retrieval over metric definitions.

Each metric becomes one small document (name + description + synonyms). A question is scored
against every document: words that are rare across the documents count for more, and a word
repeated many times helps only up to a point. This finds candidates. It does NOT decide
whether to answer, clarify or decline; the gate does that.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

from semantic_context import Metric, SemanticLayer

K1 = 1.5  # how quickly repeating a word stops helping (higher = repeats keep helping longer)
B = 0.75  # how much long documents are penalised (0 = not at all, 1 = fully)


# Filler words say nothing about which metric is meant. Left in, any one shared "the" or "in"
# would count as a match, so an unrelated question would still return candidates.
STOPWORDS = frozenset(
    "a an the in of on to for by with from and or is are was were it its that this "
    "what how did do does me my our about".split()
)


def tokenize(text: str) -> list[str]:
    """Lowercase words and numbers. "what's" -> "what" (a stray "s" would get a huge rare-word weight)."""
    words = re.findall(r"[a-z0-9]+(?:'s)?", text.lower())
    stems = (word.removesuffix("'s") for word in words)
    return [stem for stem in stems if len(stem) > 1 and stem not in STOPWORDS]


def _document(metric: Metric) -> list[str]:
    return tokenize(" ".join([metric.name.replace("_", " "), metric.description, *metric.synonyms]))


class BM25Index:
    def __init__(self, metrics: list[Metric] | tuple[Metric, ...]) -> None:
        self.metrics = list(metrics)
        self._docs = [Counter(_document(m)) for m in self.metrics]
        self._lengths = [sum(doc.values()) for doc in self._docs]
        self._avg_length = sum(self._lengths) / len(self._lengths)
        document_frequency = Counter(term for doc in self._docs for term in doc)
        n = len(self._docs)
        # idf: rare words score high, words in almost every document score near zero.
        self._idf = {
            term: math.log(1 + (n - df + 0.5) / (df + 0.5)) for term, df in document_frequency.items()
        }

    def _score(self, query_terms: list[str], index: int) -> float:
        doc, length = self._docs[index], self._lengths[index]
        total = 0.0
        for term in query_terms:
            count = doc.get(term, 0)
            if count:
                norm = count * (K1 + 1) / (count + K1 * (1 - B + B * length / self._avg_length))
                total += self._idf[term] * norm
        return total

    def rank(self, question: str, top_k: int = 3) -> list[tuple[Metric, float]]:
        """The best-matching metrics with their scores. Metrics sharing no word are left out."""
        terms = list(dict.fromkeys(tokenize(question)))  # unique, order kept
        scored = [(m, self._score(terms, i)) for i, m in enumerate(self.metrics)]
        return sorted((x for x in scored if x[1] > 0), key=lambda x: x[1], reverse=True)[:top_k]


@dataclass(frozen=True)
class Retrieval:
    """Candidate metrics for a question, and HOW they were found.

    method "synonym": an owner-curated term matched exactly. Safe to act on.
    method "bm25":    a word-overlap guess. A suggestion only; never answer on it silently.
    method "none":    nothing matched.
    """
    method: str
    metrics: tuple[Metric, ...]


def _is_excluded(metric: Metric, question: str) -> bool:
    """True when the question contains a phrase this metric's owner says is NOT the metric."""
    return any(
        re.search(rf"\b{re.escape(phrase)}\b", question, flags=re.IGNORECASE)
        for phrase in metric.not_synonyms
    )


def retrieve(question: str, layer: SemanticLayer, index: BM25Index, top_k: int = 3) -> Retrieval:
    """Exact synonyms first (their mistakes are misses); BM25 only when they find nothing
    (its mistakes are confident wrong metrics). Owner exclusions are applied to both."""
    exact = tuple(m for m in layer.find_metrics(question) if not _is_excluded(m, question))
    if exact:
        return Retrieval("synonym", exact)
    ranked = [metric for metric, _ in index.rank(question, top_k)]
    if not ranked or _is_excluded(ranked[0], question):
        # Nothing matched, or the owner says the BEST match is the wrong thing. The runners-up
        # only share weaker words ("revenue"), so they would be weaker guesses: stop here.
        return Retrieval("none", ())
    return Retrieval("bm25", tuple(m for m in ranked if not _is_excluded(m, question)))
