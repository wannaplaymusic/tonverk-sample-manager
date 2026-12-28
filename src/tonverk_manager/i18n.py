"""Minimal zero-dependency bilingual helper (English default + Traditional Chinese)."""

from __future__ import annotations

import os


def normalize_lang(raw: str | None) -> str:
    """Normalize a language code to 'en' (default) or 'zh-TW'."""
    if not raw:
        return "en"
    low = raw.strip().lower().replace("_", "-")
    if low.startswith("zh"):
        return "zh-TW"
    return "en"


def resolve_lang(cli_lang: str | None = None) -> str:
    """Resolve active CLI language from --lang flag or TONVERK_LANG env var (defaults to 'en')."""
    if cli_lang:
        return normalize_lang(cli_lang)
    return normalize_lang(os.environ.get("TONVERK_LANG"))


def tr(lang: str, en: str, zh: str) -> str:
    """Return Traditional Chinese text when lang == 'zh-TW', otherwise English."""
    return zh if lang == "zh-TW" else en
