"""Zero-dependency trilingual i18n loader (English default + Traditional Chinese + Japanese)."""

from __future__ import annotations

import json
import locale
import os
from functools import lru_cache
from importlib import resources
from pathlib import Path

SUPPORTED_LANGS: tuple[str, ...] = ("en", "zh-TW", "ja")


def normalize_lang(raw: str | None) -> str:
    """Normalize a language code to 'en' (default), 'zh-TW', or 'ja'."""
    if not raw:
        return "en"
    low = raw.strip().lower().replace("_", "-")
    if low.startswith("zh"):
        return "zh-TW"
    if low.startswith(("ja", "jp")):
        return "ja"
    return "en"


def detect_system_lang() -> str:
    """Detect user's preferred language from TONVERK_LANG or OS locale (falls back to 'en')."""
    env_override = os.environ.get("TONVERK_LANG")
    if env_override:
        return normalize_lang(env_override)
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        val = os.environ.get(var)
        if val and val.upper() not in {"C", "POSIX"}:
            return normalize_lang(val.split(".")[0])
    try:
        loc, _ = locale.getlocale()
        if loc:
            return normalize_lang(loc)
    except Exception:
        pass
    return "en"


def resolve_lang(cli_lang: str | None = None, *, detect_system: bool = False) -> str:
    """Resolve active language from --lang flag, TONVERK_LANG env var, or optional OS locale."""
    if cli_lang:
        return normalize_lang(cli_lang)
    env_lang = os.environ.get("TONVERK_LANG")
    if env_lang:
        return normalize_lang(env_lang)
    if detect_system:
        return detect_system_lang()
    return "en"


def next_lang(current: str) -> str:
    """Return the next language in the cycle en -> zh-TW -> ja -> en."""
    norm = normalize_lang(current)
    idx = SUPPORTED_LANGS.index(norm)
    return SUPPORTED_LANGS[(idx + 1) % len(SUPPORTED_LANGS)]


@lru_cache(maxsize=8)
def load_locale(lang: str) -> dict[str, str]:
    """Load locale dictionary from bundled JSON (`locales/<lang>.json`)."""
    norm = normalize_lang(lang)
    try:
        res = resources.files("tonverk_manager").joinpath("locales", f"{norm}.json")
        data = json.loads(res.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items()}
    except Exception:
        pass

    fallback_path = Path(__file__).resolve().parent / "locales" / f"{norm}.json"
    if fallback_path.is_file():
        data = json.loads(fallback_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items()}
    return {}


def t(lang: str, key: str, **kwargs: object) -> str:
    """Translate a key from unified `locales/*.json` with fallback to English and key name."""
    table = load_locale(lang)
    template = table.get(key)
    if template is None:
        template = load_locale("en").get(key, key)
    return template.format(**kwargs) if kwargs else template


def tr(lang: str, en: str, zh: str, ja: str | None = None) -> str:
    """Inline trilingual helper: returns zh-TW, ja (when provided), or English."""
    norm = normalize_lang(lang)
    if norm == "zh-TW":
        return zh
    if norm == "ja" and ja is not None:
        return ja
    return en
