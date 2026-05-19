"""Entity extraction helpers."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, List


CASHTAG_RE = re.compile(r"(?<![A-Za-z0-9_])\$([A-Z][A-Z0-9]{0,9}(?:\.[A-Z])?)(?![A-Za-z0-9_])")


@dataclass(frozen=True)
class ExtractedMention:
    ticker: str
    mention_text: str
    start_index: int
    end_index: int
    mention_type: str = "cashtag"
    reason: str = "direct_cashtag"
    confidence: float = 1.0


def normalize_ticker(value: str) -> str:
    ticker = value.strip().upper()
    if ticker.startswith("$"):
        ticker = ticker[1:]
    return ticker


def normalize_alias(value: str) -> str:
    return value.strip().lower()


def extract_cashtags(text: str) -> List[ExtractedMention]:
    """Extract unique cashtag mentions while preserving first offsets."""
    seen = set()
    mentions: List[ExtractedMention] = []
    for match in CASHTAG_RE.finditer(text or ""):
        ticker = normalize_ticker(match.group(1))
        key = (ticker, match.start(), match.end())
        if key in seen:
            continue
        seen.add(key)
        mentions.append(
            ExtractedMention(
                ticker=ticker,
                mention_text=match.group(0),
                start_index=match.start(),
                end_index=match.end(),
            )
        )
    return mentions


def unique_tickers(mentions: Iterable[ExtractedMention]) -> List[str]:
    tickers = sorted({mention.ticker for mention in mentions})
    return tickers
