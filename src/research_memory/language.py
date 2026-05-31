"""Deterministic script/language detection for local evidence text."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict

DETECTOR_VERSION = "script_language_v1"
LANGUAGE_BUCKETS = ("ko", "ja", "cjk", "mixed_ja_ko", "latin", "unknown")
TRANSLATABLE_LANGUAGE_BUCKETS = ("ko", "ja", "cjk", "mixed_ja_ko")

HANGUL_RE = re.compile(r"[\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]")
HIRAGANA_KATAKANA_RE = re.compile(r"[\u3040-\u30ff]")
CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
LATIN_RE = re.compile(r"[A-Za-z]")
SIGNAL_RE = re.compile(r"[\w\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")


@dataclass(frozen=True)
class LanguageDetection:
    bucket: str
    confidence: float
    detector_version: str
    counts: Dict[str, int]

    def to_metadata(self) -> Dict[str, Any]:
        return {
            "bucket": self.bucket,
            "confidence": self.confidence,
            "detector_version": self.detector_version,
            "counts": self.counts,
        }


def count_matches(pattern: re.Pattern[str], text: str) -> int:
    return len(pattern.findall(text))


def signal_length(text: str) -> int:
    return sum(len(match.group(0)) for match in SIGNAL_RE.finditer(text or ""))


def detect_language(text: str, *, detector_version: str = DETECTOR_VERSION) -> LanguageDetection:
    value = text or ""
    hangul = count_matches(HANGUL_RE, value)
    kana = count_matches(HIRAGANA_KATAKANA_RE, value)
    cjk = count_matches(CJK_RE, value)
    latin = count_matches(LATIN_RE, value)
    signal = signal_length(value)

    if hangul and (kana or cjk):
        bucket = "mixed_ja_ko"
        bucket_count = hangul + kana + cjk
    elif kana:
        bucket = "ja"
        bucket_count = kana + cjk
    elif hangul:
        bucket = "ko"
        bucket_count = hangul
    elif cjk:
        bucket = "cjk"
        bucket_count = cjk
    elif latin:
        bucket = "latin"
        bucket_count = latin
    else:
        bucket = "unknown"
        bucket_count = 0

    confidence = round(bucket_count / signal, 4) if signal else 0.0
    return LanguageDetection(
        bucket=bucket,
        confidence=confidence,
        detector_version=detector_version,
        counts={
            "hangul": hangul,
            "kana": kana,
            "cjk": cjk,
            "latin": latin,
            "signal": signal,
        },
    )


def is_translatable_bucket(bucket: str | None) -> bool:
    return bool(bucket in TRANSLATABLE_LANGUAGE_BUCKETS)
