"""Timbre-First MECE wavetable classifier and Tonverk OLED-friendly filename sanitizer."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from ..profiles import LoadedProfiles, get_default_profiles
from .spec import DEFAULT_FRAME_SIZE, WavetableInfo

# Top-level reserved folder for Tonverk OS 1.5 Recorder user-generated wavetables
USER_CUSTOM_FOLDER = "00-User"

# Redundant Echo Sound Works prefixes to strip for narrow Tonverk OLED readability
_ESW_PREFIX_RE = re.compile(
    r"^ESW\s+(?:Analog|Basics|Chill|Digital|Digitial|FM|Growl|Metalic|Metallic|"
    r"One\s+Shot|Real|Spectral|Vocal)\s*(?:-\s*|\s+)",
    re.IGNORECASE,
)

# Known pack typos -> clean English spellings
_TYPO_FIXES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bPluse\b", re.IGNORECASE), "Pulse"),
    (re.compile(r"\bSqaure\b", re.IGNORECASE), "Square"),
    (re.compile(r"\bOgran\b", re.IGNORECASE), "Organ"),
    (re.compile(r"\bReverrsed\b", re.IGNORECASE), "Reversed"),
    (re.compile(r"\bSaxaphone\b", re.IGNORECASE), "Saxophone"),
    (re.compile(r"\bMetalic\b", re.IGNORECASE), "Metallic"),
    (re.compile(r"\bDigitial\b", re.IGNORECASE), "Digital"),
    (re.compile(r"\bDwmsmple\b", re.IGNORECASE), "Downsample"),
    (re.compile(r"\bTriang\b", re.IGNORECASE), "Triangle"),
    (re.compile(r"\bMibira\b", re.IGNORECASE), "Mbira"),
    (re.compile(r"\bPan\s+Flue\b", re.IGNORECASE), "Pan Flute"),
    (re.compile(r"\bSqueel\b", re.IGNORECASE), "Squeal"),
    (re.compile(r"\b80's\b", re.IGNORECASE), "80s"),
)

# Shapeshifter bank abbreviation normalization + zero-padding
_SS_PREFIX_EXPANSIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^Chrp(\d+)$", re.IGNORECASE), r"Chirp\1"),
    (re.compile(r"^Chip\s+(\d+)$", re.IGNORECASE), r"Chip\1"),
    (re.compile(r"^Raw\s+(\d+)$", re.IGNORECASE), r"Raw\1"),
)
_TRAILING_NUM_RE = re.compile(r"^([A-Za-z0-9]+?[A-Za-z])(\d)$")


@dataclass(frozen=True)
class ClassificationDecision:
    target_folder: str  # relative to Wavetables root, e.g. "01-Analog" or "08-Instruments/1-Keys-Bass"
    clean_filename: str  # final filename including .wav (and _wt512r if applicable)
    source_tag: str  # "ESW" | "SS" | "USER"
    reason: str


def _detect_source_pack(rel_path: str) -> str:
    low = rel_path.lower().replace("\\", "/")
    if "echo sound works" in low or Path(rel_path).name.lower().startswith("esw "):
        return "ESW"
    if "shapeshifter" in low:
        return "SS"
    return "USER"


def sanitize_wavetable_name(
    raw_stem: str,
    *,
    source_tag: str,
    frame_size: int,
    is_raw_stepped: bool,
) -> str:
    """Clean verbose prefixes, typos, double spaces, and attach proper Tonverk suffixes."""
    name = raw_stem.strip()
    # Strip existing _wt<N>[r] so we re-apply cleanly at the very end
    name = re.sub(r"_wt\d+r?$", "", name, flags=re.IGNORECASE).strip()

    if source_tag == "ESW":
        # Special case: "ESW Vocal Table 03"
        if re.match(r"^ESW\s+Vocal\s+Table\b", name, re.IGNORECASE):
            name = re.sub(r"^ESW\s+Vocal\s+", "Vocal ", name, flags=re.IGNORECASE)
        elif re.match(r"^ESW\s+Digital\s+Bell\b", name, re.IGNORECASE):
            name = re.sub(r"^ESW\s+", "", name, flags=re.IGNORECASE)
        else:
            name = _ESW_PREFIX_RE.sub("", name).strip()

    if source_tag == "SS":
        for pat, repl in _SS_PREFIX_EXPANSIONS:
            name = pat.sub(repl, name)
        # Zero-pad single trailing digit for natural hardware sorting (LFO1 -> LFO01, Chirp1 -> Chirp01)
        m = _TRAILING_NUM_RE.match(name)
        if m:
            name = f"{m.group(1)}0{m.group(2)}"

    # Apply typo & punctuation cleanups
    for pat, repl in _TYPO_FIXES:
        name = pat.sub(repl, name)
    name = name.replace("'", "")
    name = re.sub(r"\s+", " ", name).strip()

    # Keep short, clean ASCII filename; append _SS for Shapeshifter Processed to preserve provenance
    if source_tag == "SS" and not is_raw_stepped:
        if not name.endswith("_SS"):
            name = f"{name}_SS"

    # Append Tonverk non-2048 / raw suffix right before .wav
    if frame_size != DEFAULT_FRAME_SIZE:
        flag = "r" if is_raw_stepped else ""
        name = f"{name}_wt{frame_size}{flag}"
    elif is_raw_stepped:
        name = f"{name}_wt{DEFAULT_FRAME_SIZE}r"

    return f"{name}.wav"


def _classify_esw_instrument(clean_name: str) -> str:
    low = clean_name.lower()
    if any(
        k in low
        for k in ("rhodes", "piano", "organ", "key", "ky ", "bs elect", "bs upright", "upright")
    ):
        return "08-Instruments/1-Keys-Bass"
    if any(k in low for k in ("guitar", "gt ", "cello", "violin", "string", "pizzo", "harp")):
        return "08-Instruments/2-Strings-Gtr"
    if any(
        k in low
        for k in (
            "brass",
            "br ",
            "horn",
            "trombone",
            "trumpet",
            "clarinet",
            "sax",
            "flute",
            "ww ",
        )
    ):
        return "08-Instruments/3-Brass-Winds"
    return "08-Instruments/4-Mallets-World"


def _classify_esw_digital(clean_name: str) -> tuple[str, str]:
    """Break apart the bloated 84-file ESW Digital folder into musical MECE categories."""
    low = clean_name.lower()
    if "sylenth va" in low:
        return "02-Basics", "ESW Digital 內誤置的 Basics VA 波形"
    if "bell" in low:
        return "03-FM-Metallic", "ESW Digital 內的 Bell 金屬類"
    if any(k in low for k in ("formant", "throaty", "throat", "flanger talk")):
        return "07-Vocal-Formant", "ESW Digital 內的 Formant / 人聲共鳴類"
    if any(
        k in low
        for k in (
            "bass",
            "angry",
            "chill 808",
            "super dirt",
            "acid",
            "deep house",
        )
    ):
        return "06-Bass-Growl", "ESW Digital 內的 Bass / Acid / Dirty 低頻類"
    if any(
        k in low
        for k in (
            "warm tubes",
            "saw square sync",
            "sync house",
            "sync ring",
            "filter sweep",
            "sweep 01",
            "synth brass",
            "phaser saw",
            "flanges saw",
        )
    ):
        return "01-Analog", "ESW Digital 內的類比 Sync / Sweep / 管味波形"
    return "04-Digital-LoFi", "ESW Digital 純數位與折疊/泛音波形"


def _classify_shapeshifter_base(stem: str) -> tuple[str, str]:
    """Map an Intellijel Shapeshifter bank name (Processed 2048 version) into MECE categories."""
    low = stem.lower()
    if low.startswith("lfo"):
        return "09-Chirp-FX-Mod/2-Utility-LFO", "Shapeshifter LFO 非旋律調變波形"
    if low.startswith(("chirp", "chrp", "noise", "grain", "buzzer", "misc")):
        return "09-Chirp-FX-Mod/1-Chirp-Noise-FX", "Shapeshifter Chirp / Noise / Grain FX"
    if low.startswith("vocal"):
        return "07-Vocal-Formant", "Shapeshifter Vocal 人聲共振波表"
    if low.startswith(("basic", "bipuls", "gapsaw", "symmtr", "res", "2tone")):
        return "02-Basics", "Shapeshifter 基礎與共振合成波形"
    if low.startswith(("harmo", "ovrto")):
        return "03-FM-Metallic", "Shapeshifter 諧波/泛音金屬波形"
    if low.startswith(("bitcr", "dstrt", "raw", "chip", "vidgm")):
        return "04-Digital-LoFi", "Shapeshifter Bitcrush / Distortion / Chiptune"
    if low.startswith("basrec"):
        return "06-Bass-Growl", "Shapeshifter Bass 重取樣波表"
    if low.startswith(("epian", "ebass", "clav")):
        return "08-Instruments/1-Keys-Bass", "Shapeshifter 電鋼琴/電貝斯/Clavinet"
    if low.startswith(("cello", "violin", "gitar")):
        return "08-Instruments/2-Strings-Gtr", "Shapeshifter 弦樂與吉他波表"
    if low.startswith(("clrnet", "flute", "oboes", "saxoph")):
        return "08-Instruments/3-Brass-Winds", "Shapeshifter 管樂波表"
    if low.startswith("thrmin"):
        return "08-Instruments/4-Mallets-World", "Shapeshifter 特雷門/實驗樂器"
    return "04-Digital-LoFi", "Shapeshifter 其他數位波表"


def _classify_shapeshifter_raw_sub(stem: str) -> tuple[str, str]:
    """Sub-group the 126 Shapeshifter Raw (_wt512r) files into 4 hardware-browsable folders."""
    low = stem.lower()
    if low.startswith("lfo"):
        return "10-Raw-512/4-Utility-LFO", "Shapeshifter Raw 512 LFO 調變波形"
    if low.startswith(("basic", "bipuls", "gapsaw", "symmtr", "res", "2tone", "harmo", "ovrto", "basrec")):
        return "10-Raw-512/1-Synth-Basic", "Shapeshifter Raw 512 合成基礎與泛音"
    if low.startswith(
        ("cello", "violin", "gitar", "epian", "ebass", "clav", "clrnet", "flute", "oboes", "saxoph", "thrmin", "vocal")
    ):
        return "10-Raw-512/3-Instruments-Vocal", "Shapeshifter Raw 512 樂器與人聲"
    return "10-Raw-512/2-Digital-FX", "Shapeshifter Raw 512 數位/Chirp/Chip/Noise/Distort"


def classify_wavetable(
    info: WavetableInfo,
    *,
    profiles: LoadedProfiles | None = None,
) -> ClassificationDecision:
    """Assign a validated wavetable to its Timbre-First folder and clean filename."""
    source_tag = _detect_source_pack(info.rel_path)
    frame_size = info.detected_frame_size or DEFAULT_FRAME_SIZE
    clean_fn = sanitize_wavetable_name(
        info.path.stem,
        source_tag=source_tag,
        frame_size=frame_size,
        is_raw_stepped=info.is_raw_stepped,
    )
    clean_stem = Path(clean_fn).stem

    # Tier C / Shapeshifter Raw (8x512 stepped) -> dedicated 10-Raw-512 library
    if source_tag == "SS" and (frame_size == 512 or info.is_raw_stepped):
        folder, reason = _classify_shapeshifter_raw_sub(info.path.stem)
        return ClassificationDecision(
            target_folder=folder,
            clean_filename=clean_fn,
            source_tag=source_tag,
            reason=reason,
        )

    if source_tag == "SS":
        folder, reason = _classify_shapeshifter_base(info.path.stem)
        return ClassificationDecision(
            target_folder=folder,
            clean_filename=clean_fn,
            source_tag=source_tag,
            reason=reason,
        )

    # Echo Sound Works Core Tables (use original subfolder + semantic refinement)
    parts_low = [p.lower() for p in Path(info.rel_path).parts]
    parent_low = parts_low[-2] if len(parts_low) >= 2 else ""

    if parent_low == "analog":
        return ClassificationDecision("01-Analog", clean_fn, source_tag, "ESW Analog 類比經典波形")
    if parent_low == "basics":
        return ClassificationDecision("02-Basics", clean_fn, source_tag, "ESW Basics 基礎波形與 PWM")
    if parent_low in ("fm", "metallic"):
        return ClassificationDecision(
            "03-FM-Metallic", clean_fn, source_tag, f"ESW {parent_low.upper()} 泛音金屬類"
        )
    if parent_low in ("spectral", "chill"):
        return ClassificationDecision(
            "05-Spectral-Chill", clean_fn, source_tag, f"ESW {parent_low.title()} 頻譜與氛圍波表"
        )
    if parent_low == "growl":
        return ClassificationDecision("06-Bass-Growl", clean_fn, source_tag, "ESW Growl 強勁低頻咆哮")
    if parent_low == "synth one shots":
        if clean_stem.upper().startswith("LD "):
            return ClassificationDecision(
                "05-Spectral-Chill", clean_fn, source_tag, "ESW Synth One Shots Lead 音色"
            )
        return ClassificationDecision(
            "06-Bass-Growl", clean_fn, source_tag, "ESW Synth One Shots Bass 音色"
        )
    if parent_low == "vocal":
        return ClassificationDecision("07-Vocal-Formant", clean_fn, source_tag, "ESW Vocal 人聲波表")
    if parent_low == "instruments":
        sub = _classify_esw_instrument(clean_stem)
        return ClassificationDecision(sub, clean_fn, source_tag, "ESW Instruments 實音樂器細分")
    if parent_low == "digital":
        folder, reason = _classify_esw_digital(clean_stem)
        return ClassificationDecision(folder, clean_fn, source_tag, reason)

    # Optional external TOML profile rules (`profiles/*.toml`)
    low_ctx = f"{info.rel_path} {clean_stem}".lower()
    active_profiles = profiles if profiles is not None else get_default_profiles()
    for rule in active_profiles.wavetable_rules:
        if any(kw in low_ctx for kw in rule.keywords):
            return ClassificationDecision(rule.target_folder, clean_fn, rule.source_tag, rule.reason)

    # Generic fallback for ANY third-party pack (Serum, Vital, Surge, custom wavetables):
    # inspect full relative path + clean stem so folder names like "Pads/", "Bass/", "Analog/" work!
    if any(k in low_ctx for k in ("lfo", "modulator")):
        return ClassificationDecision("09-Chirp-FX-Mod/2-Utility-LFO", clean_fn, source_tag, "Generic: LFO / Mod")
    if any(k in low_ctx for k in ("analog", "moog", "juno", "jupiter", "prophet", "sh101", "303", "vintage", "warm")):
        return ClassificationDecision("01-Analog", clean_fn, source_tag, "Generic: Analog")
    if any(k in low_ctx for k in ("basic", "sine", "saw", "square", "tri", "pwm", "pulse", "classic")):
        return ClassificationDecision("02-Basics", clean_fn, source_tag, "Generic: Basics")
    if any(k in low_ctx for k in ("fm", "bell", "metal", "chime", "ring", "gong", "harmo")):
        return ClassificationDecision("03-FM-Metallic", clean_fn, source_tag, "Generic: FM / Metallic")
    if any(k in low_ctx for k in ("bass", "growl", "sub", "reese", "wobble", "acid", "dirty")):
        return ClassificationDecision("06-Bass-Growl", clean_fn, source_tag, "Generic: Bass / Growl")
    if any(k in low_ctx for k in ("vocal", "vox", "choir", "formant", "vowel", "voice", "talk")):
        return ClassificationDecision("07-Vocal-Formant", clean_fn, source_tag, "Generic: Vocal / Formant")
    if any(k in low_ctx for k in ("spectral", "chill", "pad", "ambient", "atmos", "chord", "lead", "pluck", "sweep")):
        return ClassificationDecision("05-Spectral-Chill", clean_fn, source_tag, "Generic: Spectral / Pad / Lead")
    if any(k in low_ctx for k in ("piano", "rhodes", "organ", "keys", "clav", "epiano")):
        return ClassificationDecision("08-Instruments/1-Keys-Bass", clean_fn, source_tag, "Generic: Keys")
    if any(k in low_ctx for k in ("guitar", "cello", "violin", "string", "harp")):
        return ClassificationDecision("08-Instruments/2-Strings-Gtr", clean_fn, source_tag, "Generic: Strings / Guitar")
    if any(k in low_ctx for k in ("brass", "horn", "trumpet", "trombone", "flute", "sax", "clarinet")):
        return ClassificationDecision("08-Instruments/3-Brass-Winds", clean_fn, source_tag, "Generic: Brass / Winds")
    if any(k in low_ctx for k in ("marimba", "vibra", "kalimba", "mallet", "world")):
        return ClassificationDecision("08-Instruments/4-Mallets-World", clean_fn, source_tag, "Generic: Mallets / World")
    if any(k in low_ctx for k in ("noise", "grain", "chirp", "fx", "glitch", "perc")):
        return ClassificationDecision("09-Chirp-FX-Mod/1-Chirp-Noise-FX", clean_fn, source_tag, "Generic: FX / Noise")

    return ClassificationDecision("04-Digital-LoFi", clean_fn, source_tag, "Generic default: Digital")
