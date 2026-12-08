"""Scheme A (Hardware Source First + Internal Functional Sub-classification) for Multi Player."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

_NON_ASCII_MAP: dict[str, str] = {
    "Å": "A",
    "å": "a",
    "Ä": "A",
    "ä": "a",
    "Ö": "O",
    "ö": "o",
    "Ü": "U",
    "ü": "u",
    "É": "E",
    "é": "e",
    "Ø": "O",
    "ø": "o",
}


@dataclass(frozen=True)
class MultiCategoryDecision:
    target_parent: str  # relative to Multi-sampled Instruments root, e.g. "1-Digitone/1-Bass"
    source_synth: str
    reason: str


def sanitize_ascii_instrument_name(raw_name: str) -> str:
    """Convert non-ASCII (e.g., EÅ / EÅ) and risky symbols (e.g., 50%) into safe pure ASCII."""
    nfc = unicodedata.normalize("NFC", raw_name)
    out_chars: list[str] = []
    for ch in nfc:
        if ch in _NON_ASCII_MAP:
            out_chars.append(_NON_ASCII_MAP[ch])
        elif ch == "%":
            out_chars.append("PCT")
        elif ord(ch) < 128:
            out_chars.append(ch)
        else:
            # Strip diacritics via NFKD fallback
            decomposed = unicodedata.normalize("NFKD", ch)
            ascii_part = decomposed.encode("ascii", "ignore").decode("ascii")
            out_chars.append(ascii_part)
    cleaned = "".join(out_chars)
    cleaned = re.sub(r"[*?!'\"&+#@()\[\]:<>|/\\]", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _classify_digitone(name_low: str) -> tuple[str, str]:
    if any(k in name_low for k in ("bass", "icbas", "gbass", "sadbass", "zetabass")):
        return "1-Digitone/1-Bass", "Digitone Bass 音色"
    if any(
        k in name_low
        for k in (
            "epiano",
            "keys",
            "organ",
            "musicbox",
            "bell",
            "vibra",
            "pling",
            "koto",
            "twink",
            "bongbang",
        )
    ):
        return "1-Digitone/2-Keys-Bell", "Digitone Keys / Organ / Bell / Mallet"
    if any(
        k in name_low
        for k in (
            "pad",
            "ambient",
            "deepdream",
            "faded",
            "fading",
            "fantasy",
            "far away",
            "kumo",
            "loun",
            "red scape",
            "saw bed",
            "slight",
            "swirly",
            "stringy",
            "without",
            "zoom in",
        )
    ):
        return "1-Digitone/3-Pad-Atmos", "Digitone Pad / Ambient / Atmospheric"
    return "1-Digitone/4-Lead-Pluck", "Digitone Lead / Brass / Synth / Pluck"


def _classify_minifreak(raw_name: str) -> tuple[str, str]:
    low = raw_name.lower()
    if any(k in low for k in ("bass", "808")):
        return "2-MiniFreak/1-Bass", "MiniFreak Bass"
    if any(
        k in low
        for k in (
            "keys",
            "piano",
            "organ",
            "chorgan",
            "string",
            "cello",
            "clave",
            "bells",
            "toy piano",
        )
    ):
        return "2-MiniFreak/2-Keys-Strings", "MiniFreak Keys / Strings / Organ"
    if any(
        k in low
        for k in (
            "pad",
            "chord",
            "drone",
            "stratus",
            "cloudy",
            "dream",
            "ocean",
            "tape",
            "void",
            "bliss",
            "evening",
            "sleep",
            "rainy",
            "solitude",
            "silk",
            "soft earth",
            "slow burn",
            "crystal ice",
            "iceland",
            "freezing moon",
            "juno",
            "angel",
            "ensemble",
            "stab",
            "far away",
        )
    ):
        return "2-MiniFreak/3-Pad-Chord", "MiniFreak Pad / Chord / Tape / Atmos"

    # Remaining abstract MiniFreak presets: split alphabetically A-M vs N-Z for <=50 per folder
    rest = re.sub(r"^MF\s+", "", raw_name, flags=re.IGNORECASE).strip()
    first = rest[0].upper() if rest else "A"
    if "A" <= first <= "M" or first.isdigit():
        return "2-MiniFreak/4-Presets A-M", "MiniFreak 抽象命名預設 (A-M)"
    return "2-MiniFreak/5-Presets N-Z", "MiniFreak 抽象命名預設 (N-Z)"


def classify_multisample(instrument_name: str) -> MultiCategoryDecision:
    """Classify a Multi Player instrument under Scheme A (Hardware Source + Functional Sub-split)."""
    clean = sanitize_ascii_instrument_name(instrument_name)
    upper = clean.upper()
    low = clean.lower()

    if upper.startswith("DN "):
        parent, reason = _classify_digitone(low)
        return MultiCategoryDecision(parent, "Digitone", reason)
    if upper.startswith("MF "):
        parent, reason = _classify_minifreak(clean)
        return MultiCategoryDecision(parent, "MiniFreak", reason)
    if upper.startswith("ST "):
        return MultiCategoryDecision("3-Syntakt", "Syntakt", "Syntakt 合成音色（扁平存放）")
    return MultiCategoryDecision("4-Custom-Auto", "Custom", "自訂 / 自動命名與多力度樂器")
