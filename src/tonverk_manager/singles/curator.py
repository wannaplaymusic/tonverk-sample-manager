"""Elektron Tonverk Single Player & OS 1.5 Stretcher sample curation and Basses normalization.

Strictly READ-ONLY on source sample library (e.g. `/Volumes/TONVERK/Samples`).
Cross-directory SHA-256 deduplication across all of `/Volumes/TONVERK/User/Single Samples/`.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from ..ffmpeg_bin import find_ffmpeg
from ..wav_io import (
    atomic_write_text,
    build_ffmpeg_resample_filter,
    clean_ascii_stem,
    cleanup_sd_hygiene,
    parse_wav_meta,
    quick_audio_sha256,
    resolve_unique_rel_path,
    safe_replace,
)

TARGET_SAMPLE_RATE: int = 48000
TARGET_PEAK_DBFS: float = -1.0
MAX_ACID_LOOP_SEC: float = 16.0
ACID_SLICE_SEC: float = 8.0

_BPM_RE = re.compile(r"(?:^|[_\-\s])(7[0-9]|8[0-9]|9[0-9]|1[0-8][0-9])(?:[_\-\s]|bpm|$)", re.IGNORECASE)
_ROOT_C_RE = re.compile(r"(?:[_\-\s])(C[1-4])(?:[_\-\s\.]|$)")


@dataclass
class SinglePlanItem:
    src_path: Path
    dst_rel_path: str  # relative to User/Single Samples
    category: str
    mode: str  # "drum_mono16" | "lead_24" | "loop_16" | "loop_24" | "bass_hit_mono16" | "bass_stereo24" | "bass_loop_mono16"
    src_sr: int = 0
    src_ch: int = 0
    src_dur: float = 0.0
    slice_sec: float | None = None
    source_tag: str = ""


@dataclass
class SingleCuratePlan:
    single_samples_dir: Path
    items: list[SinglePlanItem] = field(default_factory=list)
    basses_loops_to_relocate: list[Path] = field(default_factory=list)
    bucket_counts: dict[str, int] = field(default_factory=dict)
    duplicates_skipped: int = 0


@dataclass
class SingleCurateResult:
    dry_run: bool
    backup_dir: Path | None
    manifest_path: Path | None
    written_count: int = 0
    failed_count: int = 0
    relocated_basses_loops: int = 0
    total_dst_bytes: int = 0
    clean_message: str = ""


def _quick_wav_meta(path: Path) -> tuple[int, int, int, float] | None:
    """Read (channels, sample_rate, bits_per_sample, duration_sec) from WAV header."""
    meta = parse_wav_meta(path)
    if meta is None or meta.sample_rate <= 0 or meta.duration_sec is None:
        return None
    return meta.channels, meta.sample_rate, meta.bits_per_sample, meta.duration_sec


def format_loop_filename(raw_path: Path, *, fallback_prefix: str = "") -> str:
    """Format loop filename with BPM (and Key if present) upfront for OS 1.5 Stretcher."""
    full_hint = f"{raw_path.parent.name} {raw_path.stem}"
    bpm_m = _BPM_RE.search(full_hint)
    bpm = bpm_m.group(1) if bpm_m else ""

    # Extract key like Cm, Am, Fm, Dmin, D#maj
    key = ""
    for km in re.finditer(r"(?:^|[_\-\s])([A-G](?:#|b)?(?:min|maj|m))(?=[_\-\s\.]|$)", full_hint):
        tok = km.group(1)
        if tok.lower() in ("am", "fm", "cm", "dm", "em", "gm", "bm") or len(tok) >= 3:
            key = tok.replace("min", "m").replace("maj", "")
            break

    # Clean core name stripping boilerplate prefixes like BB3_100_drum_break_, dt2_kit10_, cj_155_
    core = raw_path.stem
    core = re.sub(r"^(?:BB3|cj|dt2_kit\d+)[_\-\s]+", "", core, flags=re.IGNORECASE)
    core = re.sub(r"\b(?:drum_break|drum_loop|loop|wholebeats|909loops|bass_loop)\b", "", core, flags=re.IGNORECASE)
    if bpm:
        core = re.sub(rf"\b{re.escape(bpm)}\b", "", core)
    if key:
        core = re.sub(rf"\b{re.escape(key)}(?:min|maj)?\b", "", core, flags=re.IGNORECASE)
    core_clean = clean_ascii_stem(core, max_len=20)
    if not core_clean or core_clean == "Sample":
        core_clean = clean_ascii_stem(raw_path.stem, max_len=20)

    parts = [p for p in (bpm, key, fallback_prefix, core_clean) if p]
    name = "_".join(parts[:2]) + (" " + " ".join(parts[2:]) if len(parts) > 2 else "")
    name = re.sub(r"\s+", " ", name).strip()
    if len(name) > 28:
        name = name[:28].rstrip()
    return f"{name}.wav"


def plan_single_player_curation(
    *,
    source_library_root: Path | None = None,
    uncler_m_root: Path | None = None,
    single_samples_dir: Path,
) -> SingleCuratePlan:
    """Build complete plan for Single Player: 1-Drum hits, 2-Tonal/Leads, 5-Loops, and Basses cleanup.

    Automatically falls back to generic keyword + duration discovery when named pack folders
    are not present in `source_library_root`.
    """
    lib_in = source_library_root if source_library_root is not None else uncler_m_root
    if lib_in is None:
        raise ValueError("source_library_root is required")
    um = lib_in.expanduser().resolve()
    ss = single_samples_dir.expanduser().resolve()
    if not um.is_dir():
        raise FileNotFoundError(
            f"Source sample library directory not found: {um}\n"
            "Make sure your Tonverk SD card is mounted and `singles.source_library_root` is set in config.toml."
        )
    plan = SingleCuratePlan(single_samples_dir=ss)

    # Seed cross-directory SHA-256 table with existing Grainer/User files (excluding Basses which we process)
    seen_hashes: set[str] = set()
    used_lower: set[str] = set()
    basses_root = ss / "2-Tonal/Basses"

    if ss.is_dir():
        for p in sorted(ss.rglob("*.wav")):
            if not p.is_file() or p.name.startswith("._"):
                continue
            if basses_root in p.parents:
                continue
            rel = p.relative_to(ss).as_posix()
            used_lower.add(rel.lower())
            seen_hashes.add(quick_audio_sha256(p))

    def _add(
        src: Path,
        folder: str,
        filename: str,
        mode: str,
        meta: tuple[int, int, int, float],
        *,
        slice_sec: float | None = None,
        source_tag: str = "",
        dedup: bool = True,
    ) -> bool:
        if dedup:
            h = quick_audio_sha256(src)
            if h in seen_hashes:
                plan.duplicates_skipped += 1
                return False
            seen_hashes.add(h)
        dst_rel = resolve_unique_rel_path(folder, filename, used_lower)
        plan.items.append(
            SinglePlanItem(
                src_path=src,
                dst_rel_path=dst_rel,
                category=folder,
                mode=mode,
                src_ch=meta[0],
                src_sr=meta[1],
                src_dur=meta[3],
                slice_sec=slice_sec,
                source_tag=source_tag,
            )
        )
        plan.bucket_counts[folder] = plan.bucket_counts.get(folder, 0) + 1
        return True

    # ------------------------------------------------------------------
    # 1. Existing 2-Tonal/Basses (164 files):
    #    - 1-Hit / 2-Wild / 3-Atmospheric -> normalize in place
    #    - 4-Loops / Acid Bass Loops -> relocate to 5-Loops/3-Bass-Acid (slice >16s -> 8s)
    # ------------------------------------------------------------------
    if basses_root.is_dir():
        for sub_name, mode in (
            ("1-Hit", "bass_hit_mono16"),
            ("2-Wild", "bass_stereo24"),
            ("3-Atmospheric", "bass_stereo24"),
        ):
            sdir = basses_root / sub_name
            if not sdir.is_dir():
                continue
            for p in sorted(sdir.glob("*.wav")):
                if p.name.startswith("._"):
                    continue
                meta = _quick_wav_meta(p)
                if not meta:
                    continue
                fn = f"{clean_ascii_stem(p.stem, max_len=28)}.wav"
                _add(p, f"2-Tonal/Basses/{sub_name}", fn, mode, meta, source_tag="User/Basses", dedup=False)

        for loop_sub in ("4-Loops", "Acid Bass Loops"):
            ldir = basses_root / loop_sub
            if not ldir.is_dir():
                continue
            plan.basses_loops_to_relocate.append(ldir)
            for p in sorted(ldir.glob("*.wav")):
                if p.name.startswith("._"):
                    continue
                meta = _quick_wav_meta(p)
                if not meta:
                    continue
                sl = ACID_SLICE_SEC if meta[3] > MAX_ACID_LOOP_SEC else None
                fn = f"{clean_ascii_stem(p.stem, max_len=26)}.wav"
                _add(
                    p,
                    "5-Loops/3-Bass-Acid",
                    fn,
                    "bass_loop_mono16",
                    meta,
                    slice_sec=sl,
                    source_tag=f"Basses/{loop_sub}",
                    dedup=True,
                )

    # ------------------------------------------------------------------
    # 2. 1-Drum hits/ (Top Selects <= 60 hits across Dub Techno, Dark Techno, Techno, DnB, Jungle)
    # ------------------------------------------------------------------
    drum_sources = [
        ("DubT", "Dub techno Kit 1"),
        ("DubT", "Dub techno Kit 2"),
        ("DubT", "Dub techno Kit 3"),
        ("DarkT", "Dark Techno Pack 1"),
        ("DarkT", "Dark Techno Pack 2"),
        ("Tech", "Techno Pack 1"),
        ("Tech", "Techno Pack 2"),
        ("DnB", "Drum and Bass Pack 1"),
        ("Jngl", "Jungle Pack 1"),
        ("IDM", "IDM Pack 1"),
    ]
    drum_pools: dict[str, list[tuple[str, Path, tuple[int, int, int, float]]]] = {
        "1-Drum hits/1-Kick-808": [],
        "1-Drum hits/2-Snare-Rim-Clap": [],
        "1-Drum hits/3-Hat-Perc": [],
    }
    for tag, folder_name in drum_sources:
        dpath = um / folder_name
        if not dpath.is_dir():
            continue
        for p in sorted(dpath.rglob("*.wav")):
            if p.name.startswith("._"):
                continue
            low = p.name.lower()
            meta = _quick_wav_meta(p)
            if not meta or meta[3] > 2.2 or meta[3] < 0.04:
                continue
            if any(k in low for k in ("kick", "bd", "808", "sub")):
                drum_pools["1-Drum hits/1-Kick-808"].append((tag, p, meta))
            elif any(k in low for k in ("snare", "rim", "clap", "sd")):
                drum_pools["1-Drum hits/2-Snare-Rim-Clap"].append((tag, p, meta))
            elif any(k in low for k in ("hat", "hh", "ride", "cym", "perc", "shaker")):
                drum_pools["1-Drum hits/3-Hat-Perc"].append((tag, p, meta))

    for target_dir, pool in drum_pools.items():
        # Round-robin by genre tag for rich variety (20 per bucket = 60 top selects)
        by_tag: dict[str, list[tuple[str, Path, tuple[int, int, int, float]]]] = {}
        for item in pool:
            by_tag.setdefault(item[0], []).append(item)
        tags = list(by_tag.keys())
        cursors = {t: 0 for t in tags}
        added = 0
        while added < 20 and tags:
            progressed = False
            for t in tags:
                if added >= 20:
                    break
                lst = by_tag[t]
                if cursors[t] < len(lst):
                    tag, p, meta = lst[cursors[t]]
                    cursors[t] += 1
                    progressed = True
                    clean = clean_ascii_stem(f"{tag} {p.stem}", max_len=24)
                    if _add(p, target_dir, f"{clean}.wav", "drum_mono16", meta, source_tag=tag):
                        added += 1
            if not progressed:
                break

    # ------------------------------------------------------------------
    # 3. 2-Tonal/Leads/ (~38 C-tuned dry synth one-shots: SH101 + Acid + AYN LEAD)
    # ------------------------------------------------------------------
    # 3a. SH101 Leads & non-Bass patches: pick C3 (fallback C2) per unique patch!
    sh101_root = um / "Synths/SH101"
    if sh101_root.is_dir():
        patch_dirs: list[Path] = []
        leads_dir = sh101_root / "Leads"
        if leads_dir.is_dir():
            patch_dirs.extend(sorted(d for d in leads_dir.iterdir() if d.is_dir() and not d.name.startswith(".")))
        for extra_name in ("Exit Summer", "Legacy Pulsar", "Precinct420", "Tiny Rave"):
            ep = sh101_root / extra_name
            if ep.is_dir():
                patch_dirs.append(ep)

        for pdir in patch_dirs:
            wavs = sorted(f for f in pdir.glob("*.wav") if not f.name.startswith("._"))
            pick = next((w for w in wavs if "_C3-" in w.name or "-C3-" in w.name), None)
            if pick is None:
                pick = next((w for w in wavs if "_C2-" in w.name or "-C2-" in w.name), None)
            if pick is None and wavs:
                pick = wavs[len(wavs) // 2]
            if pick:
                meta = _quick_wav_meta(pick)
                if meta:
                    cname = clean_ascii_stem(f"SH101 {pdir.name}", max_len=22)
                    prefix = "C_" if _ROOT_C_RE.search(pick.name) else ""
                    _add(pick, "2-Tonal/Leads", f"{prefix}{cname}.wav", "lead_24", meta, source_tag="SH101")

    # 3b. Acid non-looped patches: pick C2 (fallback C1) per unique patch!
    acid_root = um / "Synths/Acid"
    if acid_root.is_dir():
        for pdir in sorted(d for d in acid_root.iterdir() if d.is_dir() and not d.name.startswith(".")):
            low = pdir.name.lower()
            if "loop" in low or "sub" in low or "bass" in low:
                continue
            wavs = sorted(f for f in pdir.glob("*.wav") if not f.name.startswith("._"))
            pick = next((w for w in wavs if "-C2-" in w.name or "_C2-" in w.name), None)
            if pick is None:
                pick = next((w for w in wavs if "-C1-" in w.name or "_C1-" in w.name), None)
            if pick is None and wavs:
                pick = wavs[len(wavs) // 2]
            if pick:
                meta = _quick_wav_meta(pick)
                if meta:
                    cname = clean_ascii_stem(f"303 {pdir.name}", max_len=22)
                    prefix = "C_" if _ROOT_C_RE.search(pick.name) else ""
                    _add(pick, "2-Tonal/Leads", f"{prefix}{cname}.wav", "lead_24", meta, source_tag="Acid")

    # 3c. Top 18 AYN LEAD one-shots (golden 0.8s..6.0s dry leads)
    ayn_lead = um / "Synths/AYN LEAD"
    if ayn_lead.is_dir():
        added_ayn = 0
        for p in sorted(ayn_lead.glob("*.wav")):
            if added_ayn >= 18:
                break
            if p.name.startswith("._"):
                continue
            meta = _quick_wav_meta(p)
            if not meta or not (0.6 <= meta[3] <= 6.5):
                continue
            cname = clean_ascii_stem(p.stem, max_len=24)
            if _add(p, "2-Tonal/Leads", f"{cname}.wav", "lead_24", meta, source_tag="AYN LEAD"):
                added_ayn += 1

    # ------------------------------------------------------------------
    # 4. 5-Loops/ (Single Player Loop + OS 1.5 Stretcher)
    # ------------------------------------------------------------------
    # 4a. 5-Loops/1-Breaks-Jungle (18 Break Beats + 18 Jungle 155/170)
    bb_dir = um / "SM Break Beats/loops/drum_breaks"
    if bb_dir.is_dir():
        cands = [p for p in sorted(bb_dir.rglob("*.wav")) if not p.name.startswith("._")]
        step = max(1, len(cands) // 18)
        added = 0
        for p in cands[::step]:
            if added >= 18:
                break
            meta = _quick_wav_meta(p)
            if not meta or not (1.5 <= meta[3] <= 12.0):
                continue
            fn = format_loop_filename(p, fallback_prefix="Brk")
            if _add(p, "5-Loops/1-Breaks-Jungle", fn, "loop_16", meta, source_tag="SM Break Beats"):
                added += 1

    for bpm_sub in ("155", "170"):
        jdir = um / "SM Jungle Beats/breaks_&_drum_loops" / bpm_sub
        if not jdir.is_dir():
            continue
        cands = [p for p in sorted(jdir.rglob("*.wav")) if not p.name.startswith("._")]
        step = max(1, len(cands) // 9)
        added = 0
        for p in cands[::step]:
            if added >= 9:
                break
            meta = _quick_wav_meta(p)
            if not meta or not (1.5 <= meta[3] <= 12.0):
                continue
            fn = format_loop_filename(p, fallback_prefix="Jng")
            if _add(p, "5-Loops/1-Breaks-Jungle", fn, "loop_16", meta, source_tag=f"Jungle/{bpm_sub}"):
                added += 1

    # 4b. 5-Loops/2-Drum-Machines (15 x 909 Whole Beats + 15 x CR78 Clean)
    l909 = um / "LOOP/909 Loop/10. Whole Beats"
    if l909.is_dir():
        cands = [p for p in sorted(l909.rglob("*.wav")) if not p.name.startswith("._")]
        step = max(1, len(cands) // 15)
        added = 0
        for p in cands[::step]:
            if added >= 15:
                break
            meta = _quick_wav_meta(p)
            if not meta or not (1.0 <= meta[3] <= 12.0):
                continue
            cname = clean_ascii_stem(f"909 {p.stem.replace('WholeBeats_909Loops_', '')}", max_len=24)
            if _add(p, "5-Loops/2-Drum-Machines", f"{cname}.wav", "loop_16", meta, source_tag="909 Loop"):
                added += 1

    cr78 = um / "LOOP/CR78 Loop/Clean"
    if cr78.is_dir():
        cands = [p for p in sorted(cr78.rglob("*.wav")) if not p.name.startswith("._")]
        step = max(1, len(cands) // 15)
        added = 0
        for p in cands[::step]:
            if added >= 15:
                break
            meta = _quick_wav_meta(p)
            if not meta or not (1.0 <= meta[3] <= 12.0):
                continue
            cname = clean_ascii_stem(f"CR78 {p.stem.replace('_CR78', '')}", max_len=24)
            if _add(p, "5-Loops/2-Drum-Machines", f"{cname}.wav", "loop_16", meta, source_tag="CR78 Loop"):
                added += 1

    # 4c. 5-Loops/4-Music-Kits (up to 32 Dub Techno kit loops from SM music_kits)
    mk_dir = um / "LOOP/SM music_kits"
    if mk_dir.is_dir():
        kits = sorted(d for d in mk_dir.iterdir() if d.is_dir() and not d.name.startswith("."))
        added = 0
        # Take up to 2 loops (preferring stab & synth loops!) from each kit
        for kdir in kits:
            if added >= 32:
                break
            wavs = sorted(f for f in kdir.glob("*.wav") if not f.name.startswith("._"))
            prioritized = sorted(
                wavs,
                key=lambda w: (
                    0 if "stab" in w.name.lower() else (1 if "synth" in w.name.lower() else (2 if "bass" in w.name.lower() else 3)),
                    w.name.lower(),
                ),
            )
            kit_added = 0
            for p in prioritized:
                if kit_added >= 2 or added >= 32:
                    break
                meta = _quick_wav_meta(p)
                if not meta or not (1.5 <= meta[3] <= 16.0):
                    continue
                fn = format_loop_filename(p)
                if _add(p, "5-Loops/4-Music-Kits", fn, "loop_24", meta, source_tag=f"music_kits/{kdir.name}"):
                    kit_added += 1
                    added += 1

    # ------------------------------------------------------------------
    # 5. Generic Auto-Discovery Fallback for any user's arbitrary library
    #    (triggers only for buckets that matched 0 files from named packs)
    # ------------------------------------------------------------------
    need_drums = sum(plan.bucket_counts.get(k, 0) for k in drum_pools) == 0
    need_leads = plan.bucket_counts.get("2-Tonal/Leads", 0) == 0
    need_loops = (
        plan.bucket_counts.get("5-Loops/1-Breaks-Jungle", 0)
        + plan.bucket_counts.get("5-Loops/2-Drum-Machines", 0)
        + plan.bucket_counts.get("5-Loops/4-Music-Kits", 0)
    ) == 0

    if need_drums or need_leads or need_loops:
        g_counts: dict[str, int] = {}
        g_limits = {
            "1-Drum hits/1-Kick-808": 20,
            "1-Drum hits/2-Snare-Rim-Clap": 20,
            "1-Drum hits/3-Hat-Perc": 20,
            "2-Tonal/Leads": 35,
            "5-Loops/1-Breaks-Jungle": 30,
            "5-Loops/2-Drum-Machines": 25,
            "5-Loops/4-Music-Kits": 25,
        }
        for p in sorted(um.rglob("*.wav")):
            if not p.is_file() or p.name.startswith("._"):
                continue
            rel_low = p.relative_to(um).as_posix().lower()
            meta = _quick_wav_meta(p)
            if not meta:
                continue
            dur = meta[3]

            # Generic Loops (1.5s..16s with loop/break/bpm cues)
            if need_loops and 1.5 <= dur <= 16.0 and (
                "loop" in rel_low or "break" in rel_low or "jungle" in rel_low or _BPM_RE.search(p.stem)
            ):
                if any(k in rel_low for k in ("break", "jungle", "dnb")):
                    tdir, mode = "5-Loops/1-Breaks-Jungle", "loop_16"
                elif any(k in rel_low for k in ("909", "808", "707", "cr78", "drum_loop", "drum loop", "beat")):
                    tdir, mode = "5-Loops/2-Drum-Machines", "loop_16"
                else:
                    tdir, mode = "5-Loops/4-Music-Kits", "loop_24"
                if g_counts.get(tdir, 0) < g_limits[tdir]:
                    fn = format_loop_filename(p)
                    if _add(p, tdir, fn, mode, meta, source_tag="generic"):
                        g_counts[tdir] = g_counts.get(tdir, 0) + 1
                continue

            # Generic Drum Top Selects (<2.2s)
            if need_drums and 0.04 <= dur <= 2.2:
                tdir = None
                if any(k in rel_low for k in ("kick", "bd", "808")):
                    tdir = "1-Drum hits/1-Kick-808"
                elif any(k in rel_low for k in ("snare", "rim", "clap")):
                    tdir = "1-Drum hits/2-Snare-Rim-Clap"
                elif any(k in rel_low for k in ("hat", "hh", "ride", "cym", "perc", "shaker")):
                    tdir = "1-Drum hits/3-Hat-Perc"
                if tdir and g_counts.get(tdir, 0) < g_limits[tdir]:
                    fn = f"{clean_ascii_stem(p.stem, max_len=24)}.wav"
                    if _add(p, tdir, fn, "drum_mono16", meta, source_tag="generic"):
                        g_counts[tdir] = g_counts.get(tdir, 0) + 1
                    continue

            # Generic Dry Leads (0.5s..6.5s)
            if need_leads and 0.5 <= dur <= 6.5 and any(
                k in rel_low for k in ("lead", "synth", "acid", "303", "101", "pluck", "stab")
            ):
                tdir = "2-Tonal/Leads"
                if g_counts.get(tdir, 0) < g_limits[tdir]:
                    prefix = "C_" if _ROOT_C_RE.search(p.name) else ""
                    fn = f"{prefix}{clean_ascii_stem(p.stem, max_len=22)}.wav"
                    if _add(p, tdir, fn, "lead_24", meta, source_tag="generic"):
                        g_counts[tdir] = g_counts.get(tdir, 0) + 1

    return plan


def _transcode_single_sample(item: SinglePlanItem, dst_path: Path) -> bool:
    """Transcode & normalize according to Single Player / Stretcher DSP specs via ffmpeg."""
    ffmpeg = find_ffmpeg()
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    if not ffmpeg:
        raise RuntimeError(
            "ffmpeg is required for 48 kHz Single Player / Stretcher transcoding & normalization.\n"
            "  macOS:   brew install ffmpeg\n"
            "  Windows: winget install Gyan.FFmpeg\n"
            "  Linux:   sudo apt install ffmpeg"
        )

    # Write to temp path when normalizing in-place (e.g. Basses)
    tmp_dst = dst_path.with_suffix(".wav.tmp_sp")
    slice_args: list[str] = ["-t", f"{item.slice_sec:.3f}"] if item.slice_sec else []

    is_loop = item.mode in ("loop_16", "loop_24", "bass_loop_mono16")
    force_mono = item.mode in ("drum_mono16", "bass_hit_mono16", "bass_loop_mono16")
    codec = "pcm_s16le" if item.mode in ("drum_mono16", "loop_16", "bass_hit_mono16", "bass_loop_mono16") else "pcm_s24le"

    # Pass 1: exact true peak detection
    p1_filter = (
        "highpass=f=10,volumedetect"
        if is_loop
        else "highpass=f=10,silenceremove=start_periods=1:start_threshold=-55dB:stop_periods=-1:stop_duration=0.25:stop_threshold=-60dB,volumedetect"
    )
    p1 = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-nostats",
            "-v",
            "info",
            *slice_args,
            "-i",
            str(item.src_path),
            "-af",
            p1_filter,
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    max_m = re.search(r"max_volume:\s*(-?\d+(?:\.\d+)?)\s*dB", p1.stderr)
    gain_db = 0.0
    if max_m:
        mv = float(max_m.group(1))
        if -60.0 < mv < 30.0:
            gain_db = TARGET_PEAK_DBFS - mv

    # Build Pass 2 filter:
    # - Loops: NEVER trim start/end silence (preserves exact bar length for Stretcher!), add tiny anti-click fades if sliced
    # - One-shots: remove DC offset (highpass=f=10), trim dead silence, 4ms fade-out anti-click
    resamp = build_ffmpeg_resample_filter(TARGET_SAMPLE_RATE, codec=codec, ffmpeg_bin=ffmpeg)

    if is_loop:
        f_parts = ["highpass=f=10", f"volume={gain_db:.2f}dB", resamp]
        if item.slice_sec:
            f_parts.append("afade=t=in:st=0:d=0.004")
            f_parts.append(f"afade=t=out:st={max(0.1, item.slice_sec - 0.005):.3f}:d=0.005")
    else:
        f_parts = [
            "highpass=f=10",
            "silenceremove=start_periods=1:start_threshold=-55dB:stop_periods=-1:stop_duration=0.25:stop_threshold=-60dB",
            f"volume={gain_db:.2f}dB",
            resamp,
            "areverse,afade=t=in:st=0:d=0.004,areverse",
        ]

    ch_args = ["-ac", "1"] if force_mono else []

    def _run_encode(afilter: str) -> bool:
        proc = subprocess.run(
            [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                *slice_args,
                "-i",
                str(item.src_path),
                "-af",
                afilter,
                *ch_args,
                "-c:a",
                codec,
                "-ar",
                str(TARGET_SAMPLE_RATE),
                "-map_metadata",
                "-1",
                "-fflags",
                "+bitexact",
                "-f",
                "wav",
                str(tmp_dst),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        return proc.returncode == 0 and tmp_dst.is_file() and tmp_dst.stat().st_size >= 512

    ok = _run_encode(",".join(f_parts))
    if not ok:
        # Fallback without silenceremove
        ok = _run_encode(f"highpass=f=10,volume={gain_db:.2f}dB,{resamp}")

    if ok:
        safe_replace(tmp_dst, dst_path)
        return True
    if tmp_dst.exists():
        tmp_dst.unlink()
    return False


def curate_single_player_library(
    *,
    source_library_root: Path | None = None,
    uncler_m_root: Path | None = None,
    single_samples_dir: Path,
    backup_root: Path,
    manifest_path: Path,
    dry_run: bool = True,
    clean_sd: bool = True,
) -> tuple[SingleCuratePlan, SingleCurateResult]:
    """Execute Single Player & Stretcher curation + Basses 48kHz normalization safely."""
    plan = plan_single_player_curation(
        source_library_root=source_library_root,
        uncler_m_root=uncler_m_root,
        single_samples_dir=single_samples_dir,
    )
    if dry_run:
        return plan, SingleCurateResult(
            dry_run=True,
            backup_dir=None,
            manifest_path=None,
            clean_message="Dry-Run mode (no files written)",
        )

    ss_root = single_samples_dir.expanduser().resolve()
    basses_root = ss_root / "2-Tonal/Basses"

    # 1. Local cold backup of existing 2-Tonal/Basses before normalizing/relocating
    backup_dir: Path | None = None
    if basses_root.is_dir():
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_dir = backup_root.expanduser().resolve() / f"single_basses_backup_{ts}"
        for p in sorted(basses_root.rglob("*.wav")):
            if p.name.startswith("._"):
                continue
            rel = p.relative_to(basses_root)
            dst_b = backup_dir / rel
            dst_b.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dst_b)

    # 2. Transcode & write all planned items (parallel FFmpeg workers, deterministic manifest order)
    written = 0
    failed = 0
    total_bytes = 0
    entries: list[dict[str, object]] = []
    in_place_replaces: set[Path] = set()

    def _job(item: SinglePlanItem) -> tuple[SinglePlanItem, Path, bool]:
        dst = ss_root / item.dst_rel_path
        return item, dst, _transcode_single_sample(item, dst)

    workers = max(1, min(4, os.cpu_count() or 2))
    if len(plan.items) > 1 and workers > 1:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            job_results = list(pool.map(_job, plan.items))
    else:
        job_results = [_job(it) for it in plan.items]

    for item, dst, ok in job_results:
        if ok:
            sz = dst.stat().st_size
            written += 1
            total_bytes += sz
            # If sanitized filename differed (case-insensitively!) from old in-place Basses filename,
            # queue old duplicate for removal (case-insensitive guard prevents unlink on exFAT/Windows).
            if (
                item.source_tag == "User/Basses"
                and item.src_path.parent == dst.parent
                and item.src_path.name.lower() != dst.name.lower()
                and item.src_path.is_file()
            ):
                in_place_replaces.add(item.src_path)
            entries.append(
                {
                    "src": str(item.src_path),
                    "dst_rel": item.dst_rel_path,
                    "category": item.category,
                    "mode": item.mode,
                    "src_sr": item.src_sr,
                    "src_dur": round(item.src_dur, 2),
                    "slice_sec": item.slice_sec,
                    "dst_bytes": sz,
                }
            )
        else:
            failed += 1

    # Clean old renamed in-place Basses files (only if new sanitized version succeeded)
    for old_p in in_place_replaces:
        if old_p.is_file():
            old_p.unlink()

    # 3. Relocate cleanup: remove old Basses/4-Loops & Basses/Acid Bass Loops ONLY if 0 failures
    relocated = 0
    if failed == 0:
        for old_loop_dir in plan.basses_loops_to_relocate:
            if old_loop_dir.is_dir():
                relocated += sum(
                    1 for f in old_loop_dir.glob("*.wav") if not f.name.startswith("._")
                )
                shutil.rmtree(old_loop_dir)

    # 4. SD Hygiene
    _removed_ds, clean_msg = cleanup_sd_hygiene(ss_root, clean_appledouble=clean_sd)

    # 5. Write manifest atomically
    mpath = manifest_path.expanduser().resolve()
    atomic_write_text(
        mpath,
        json.dumps(
            {
                "created_at": datetime.now().isoformat(timespec="seconds"),
                "single_samples_dir": str(ss_root),
                "backup_dir": str(backup_dir) if backup_dir else None,
                "written_count": written,
                "failed_count": failed,
                "relocated_basses_loops": relocated,
                "duplicates_skipped": plan.duplicates_skipped,
                "total_dst_bytes": total_bytes,
                "bucket_counts": plan.bucket_counts,
                "files": entries,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    return plan, SingleCurateResult(
        dry_run=False,
        backup_dir=backup_dir,
        manifest_path=mpath,
        written_count=written,
        failed_count=failed,
        relocated_basses_loops=relocated,
        total_dst_bytes=total_bytes,
        clean_message=clean_msg,
    )


def rollback_single_player_curation(
    manifest_path: Path,
    *,
    dry_run: bool = False,
) -> tuple[int, int]:
    """Undo Single Player curation: remove newly written files and restore `2-Tonal/Basses` backup.

    Returns (removed_curated_files, restored_basses_files).
    """
    mpath = manifest_path.expanduser().resolve()
    if not mpath.is_file():
        raise FileNotFoundError(f"Single Player curation manifest not found: {mpath}")

    data = json.loads(mpath.read_text(encoding="utf-8"))
    ss_root = Path(data["single_samples_dir"])
    backup_dir_raw = data.get("backup_dir")
    backup_dir = Path(backup_dir_raw) if backup_dir_raw else None

    curated_rels = [entry["dst_rel"] for entry in data.get("files", [])]
    backup_files: list[str] = []
    if backup_dir and backup_dir.is_dir():
        backup_files = [
            p.relative_to(backup_dir).as_posix()
            for p in sorted(backup_dir.rglob("*.wav"))
            if p.is_file() and not p.name.startswith("._")
        ]

    if dry_run:
        return len(curated_rels), len(backup_files)

    removed = 0
    for rel in curated_rels:
        fp = ss_root / rel
        if fp.is_file():
            fp.unlink()
            removed += 1

    # Prune empty directories created during curation
    for top in ("1-Drum hits", "2-Tonal/Leads", "5-Loops"):
        tp = ss_root / top
        if tp.is_dir():
            for sub in sorted(tp.rglob("*"), reverse=True):
                if sub.is_dir() and not any(sub.iterdir()):
                    sub.rmdir()
            if not any(tp.iterdir()):
                tp.rmdir()

    restored = 0
    if backup_dir and backup_dir.is_dir():
        basses_root = ss_root / "2-Tonal/Basses"
        for rel in backup_files:
            src = backup_dir / rel
            dst = basses_root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            restored += 1

    cleanup_sd_hygiene(ss_root, clean_appledouble=True)
    return removed, restored
