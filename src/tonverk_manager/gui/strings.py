"""Unified trilingual UI strings loader for Desktop GUI (backed by `locales/{en,zh-TW,ja}.json`)."""

from __future__ import annotations

from ..i18n import SUPPORTED_LANGS, load_locale, t

UI_STRINGS: dict[str, dict[str, str]] = {
    lang: load_locale(lang) for lang in SUPPORTED_LANGS
}

__all__ = ["UI_STRINGS", "t"]
