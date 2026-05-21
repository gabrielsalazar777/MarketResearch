"""Deterministic document quality scoring."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, Mapping

from .entities import extract_cashtags


QUALITY_LABELS = ("noise", "low_signal", "normal", "high_signal", "must_review")
AUTO_QUALITY_LABELS = ("noise", "low_signal", "normal")
DEFAULT_SCORER_VERSION = "deterministic_quality_v1"

QUALITY_SCORE_BY_LABEL = {
    "noise": -8.0,
    "low_signal": -3.0,
    "normal": 0.0,
    "high_signal": 5.0,
    "must_review": 8.0,
}

QUALITY_HYBRID_MULTIPLIER = {
    "noise": 0.2,
    "low_signal": 0.75,
}

JOKE_MARKER_RE = re.compile(
    r"(?<![a-z0-9_])(lol|lmao|lmfao|haha|hahaha|rofl|kek|😂|🤣)(?![a-z0-9_])",
    re.IGNORECASE,
)
URL_RE = re.compile(r"https?://|\bwww\.", re.IGNORECASE)
NUMBER_RE = re.compile(r"\d")


@dataclass(frozen=True)
class QualityDecision:
    quality_label: str
    quality_score: float
    positive_count: int
    negative_count: int
    reasons: list[Dict[str, Any]]


def validate_quality_label(label: str) -> str:
    normalized = label.strip().lower()
    if normalized not in QUALITY_LABELS:
        allowed = ", ".join(QUALITY_LABELS)
        raise ValueError(f"quality_label must be one of: {allowed}")
    return normalized


def quality_penalty_rank(label: str | None) -> int:
    if label == "noise":
        return 2
    if label == "low_signal":
        return 1
    return 0


def quality_hybrid_multiplier(label: str | None) -> float:
    return QUALITY_HYBRID_MULTIPLIER.get(label or "", 1.0)


def make_reason(
    *,
    rule: str,
    polarity: str,
    weight: float,
    detail: str,
) -> Dict[str, Any]:
    return {
        "rule": rule,
        "polarity": polarity,
        "weight": weight,
        "detail": detail,
    }


def has_source_metadata(document: Mapping[str, Any]) -> bool:
    document_type = document.get("document_type")
    if document_type in {"article_markdown", "pdf", "newsletter_email"}:
        return bool(document.get("title") or document.get("posted_at") or document.get("url"))
    return False


def has_evidence_url(document: Mapping[str, Any], text: str) -> bool:
    if URL_RE.search(text):
        return True
    return bool(document.get("url") and document.get("document_type") != "tweet")


def count_positive_negative(reasons: Iterable[Dict[str, Any]]) -> tuple[int, int]:
    positive = 0
    negative = 0
    for reason in reasons:
        if reason.get("polarity") == "positive":
            positive += 1
        elif reason.get("polarity") == "negative":
            negative += 1
    return positive, negative


def score_document_quality(document: Mapping[str, Any], *, mention_count: int = 0) -> QualityDecision:
    """Score a document with conservative deterministic rules."""
    text = str(document.get("normalized_text") or document.get("raw_text") or "")
    word_count = len(text.split())
    has_url = has_evidence_url(document, text)
    has_number = bool(NUMBER_RE.search(text))
    has_cashtag = bool(extract_cashtags(text))
    has_entity = mention_count > 0 or has_cashtag
    reasons: list[Dict[str, Any]] = []

    if has_entity:
        reasons.append(
            make_reason(
                rule="has_ticker_or_entity",
                polarity="positive",
                weight=2.0,
                detail="Document has a ticker/cashtag or extracted entity mention.",
            )
        )
    if has_url:
        reasons.append(
            make_reason(
                rule="has_url",
                polarity="positive",
                weight=1.5,
                detail="Document contains a URL or source URL.",
            )
        )
    if word_count >= 25:
        reasons.append(
            make_reason(
                rule="meaningful_length",
                polarity="positive",
                weight=1.0,
                detail=f"Document has {word_count} words.",
            )
        )
    if has_number:
        reasons.append(
            make_reason(
                rule="has_numeric_detail",
                polarity="positive",
                weight=1.0,
                detail="Document contains numeric detail.",
            )
        )
    if has_source_metadata(document):
        reasons.append(
            make_reason(
                rule="has_source_metadata",
                polarity="positive",
                weight=1.0,
                detail="Article/PDF has concrete source metadata.",
            )
        )

    if word_count <= 12:
        reasons.append(
            make_reason(
                rule="very_short",
                polarity="negative",
                weight=-1.0,
                detail=f"Document has only {word_count} words.",
            )
        )
    if not has_entity:
        reasons.append(
            make_reason(
                rule="no_ticker_or_entity",
                polarity="negative",
                weight=-1.5,
                detail="Document has no ticker/cashtag or extracted entity mention.",
            )
        )
    if not has_url:
        reasons.append(
            make_reason(
                rule="no_url",
                polarity="negative",
                weight=-1.0,
                detail="Document has no URL.",
            )
        )
    if not has_number:
        reasons.append(
            make_reason(
                rule="no_numeric_detail",
                polarity="negative",
                weight=-0.75,
                detail="Document has no numeric detail.",
            )
        )
    joke_match = JOKE_MARKER_RE.search(text)
    if joke_match:
        reasons.append(
            make_reason(
                rule="joke_or_reaction_marker",
                polarity="negative",
                weight=-1.5,
                detail=f"Found reaction marker: {joke_match.group(1).lower()}.",
            )
        )

    positive_count, negative_count = count_positive_negative(reasons)
    score = round(sum(float(reason["weight"]) for reason in reasons), 3)

    if negative_count >= 3 and positive_count == 0:
        label = "noise"
        score = min(score, QUALITY_SCORE_BY_LABEL[label])
    elif negative_count >= 2 and positive_count <= 1:
        label = "low_signal"
        score = min(score, QUALITY_SCORE_BY_LABEL[label])
    else:
        label = "normal"

    return QualityDecision(
        quality_label=label,
        quality_score=score,
        positive_count=positive_count,
        negative_count=negative_count,
        reasons=reasons,
    )
