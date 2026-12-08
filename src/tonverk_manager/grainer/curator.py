"""Elektron Tonverk Grainer DSP-scored sample curator & 48kHz/24-bit normalizer.

Strictly READ-ONLY on source sample libraries (e.g. `/Volumes/TONVERK/Samples` and `User/Recordings`).
Exports curated, normalized samples into `/Volumes/TONVERK/User/Single Samples/` (Scheme A).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import struct
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from ..validator import clean_appledouble_files

TARGET_SAMPLE_RATE: int = 48000
TARGET_PEAK_DBFS: float = -1.0
MAX_GRAINER_SEC: float = 18.0
HIGHLIGHT_SLICE_SEC: float = 14.0
MIN_GRAINER_SEC: float = 1.5


@dataclass(frozen=True)
class CurationBucket:
    target_rel_dir: str  # relative to User/Single Samples
    source_root_key: str  # "recordings" | "library"
    source_subfolders: tuple[str, ...]  # relative to source_root
    quota: int  # max files to select (0 = take all valid)
    min_sec: float = MIN_GRAINER_SEC
    max_sec: float = MAX_GRAINER_SEC
    prefer_sustained: bool = True
    description: str = ""


DEFAULT_SCHEME_A_BUCKETS: tuple[CurationBucket, ...] = (
    CurationBucket(
        target_rel_dir="0-User Rec",
        source_root_key="recordings",
        source_subfolders=(".",),
        quota=0,
        min_sec=0.5,
        max_sec=20.0,
        prefer_sustained=False,
        description="User/Recordings stereo captures",
    ),
    CurationBucket(
        target_rel_dir="2-Tonal/Chords",
        source_root_key="library",
        source_subfolders=("SM chord_shots", "Chords", "Chord Shots"),
        quota=25,
        min_sec=0.8,
        max_sec=18.0,
        prefer_sustained=True,
        description="Chord shots & harmonic clouds",
    ),
    CurationBucket(
        target_rel_dir="2-Tonal/Pads",
        source_root_key="library",
        source_subfolders=("Synths/AYN PAD", "Synths/Arp Omni", "Pads"),
        quota=30,
        min_sec=2.0,
        max_sec=18.0,
        prefer_sustained=True,
        description="DSP-curated sustained smooth pads",
    ),
    CurationBucket(
        target_rel_dir="2-Tonal/Drones",
        source_root_key="library",
        source_subfolders=("Synths/Modular Creations", "Found Sounds/Vortex", "Drones"),
        quota=30,
        min_sec=2.5,
        max_sec=18.0,
        prefer_sustained=True,
        description="DSP-curated evolving drones & textures",
    ),
    CurationBucket(
        target_rel_dir="2-Tonal/Phrases",
        source_root_key="library",
        source_subfolders=(
            "GTR",
            "LOOP/Rhodes Loop",
            "LOOP/Piano Loop",
            "LOOP/LoFi Melody",
            "LOOP/Jazz",
            "LOOP/Global Instruments",
            "LOOP/Neo Synth Riffs",
            "Phrases",
            "Guitar",
        ),
        quota=55,
        min_sec=1.5,
        max_sec=18.0,
        prefer_sustained=False,
        description="Acoustic / melodic phrases without drums",
    ),
    CurationBucket(
        target_rel_dir="3-Textures/1-Ambience",
        source_root_key="library",
        source_subfolders=("AMBIENCE", "Ambience", "Atmospheres"),
        quota=30,
        min_sec=1.5,
        max_sec=20.0,
        prefer_sustained=True,
        description="Stereo ambient beds & room tones",
    ),
    CurationBucket(
        target_rel_dir="3-Textures/2-Found Sounds",
        source_root_key="library",
        source_subfolders=(
            "Found Sounds/FX Textures",
            "Found Sounds/Outdoors",
            "Found Sounds/Sound Design - Fantasy",
            "Found Sounds/Mechanical",
            "Found Sounds/Metal",
            "Found Sounds/Wood",
            "Found Sounds/Plastic Glass",
            "Found Sounds",
            "Field Recordings",
            "Textures",
        ),
        quota=48,
        min_sec=2.0,
        max_sec=20.0,
        prefer_sustained=True,
        description="Organic & foley textures (DSP-curated)",
    ),
    CurationBucket(
        target_rel_dir="4-FX",
        source_root_key="library",
        source_subfolders=("SFX/Glitch SFX Laboratory", "SFX/PML FX", "FX", "SFX"),
        quota=32,
        min_sec=2.0,
        max_sec=18.0,
        prefer_sustained=False,
        description="Long-tail textural & glitch FX",
    ),
)


@dataclass
class GrainerCandidate:
    src_path: Path
    source_subfolder: str
    target_rel_dir: str
    clean_filename: str
    channels: int
    sample_rate: int
    bits_per_sample: int
    duration_sec: float
    active_ratio: float
    crest_factor: float
    score: float
    slice_start_sec: float
    slice_dur_sec: float
    sha256: str = ""


@dataclass
class GrainerPlan:
    single_samples_dir: Path
    selected: list[GrainerCandidate] = field(default_factory=list)
    bucket_scanned: dict[str, int] = field(default_factory=dict)
    bucket_selected: dict[str, int] = field(default_factory=dict)
    duplicates_skipped: int = 0


@dataclass
class GrainerCurateResult:
    dry_run: bool
    manifest_path: Path | None
    written_count: int = 0
    failed_count: int = 0
    total_dst_bytes: int = 0
    clean_message: str = ""


def sanitize_grainer_filename(raw_stem: str, *, max_len: int = 28) -> str:
    """Create a clean, pure ASCII, Tonverk OLED-friendly filename."""
    s = raw_stem.encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[*?!'\"&+#%@()\[\]:<>|/\\]", " ", s)
    s = s.replace("_", " ").replace("-", " ")
    s = re.sub(r"\s+", " ", s).strip()
    if not s:
        s = "GrainerSample"
    if len(s) > max_len:
        s = s[:max_len].rstrip()
    return f"{s}.wav"


def _analyze_wav_for_grainer(
    path: Path,
    *,
    max_sec: float = MAX_GRAINER_SEC,
    slice_sec: float = HIGHLIGHT_SLICE_SEC,
) -> tuple[int, int, int, float, float, float, float, float] | None:
    """Fast WAV header + coarse envelope analysis (stdlib only, ~3ms/file).

    Returns (channels, sample_rate, bps, dur_sec, active_ratio, crest_factor, slice_start, slice_dur).
    """
    try:
        with path.open("rb") as f:
            riff = f.read(12)
            if len(riff) < 12 or riff[:4] != b"RIFF" or riff[8:12] != b"WAVE":
                return None
            afmt = ch = sr = ba = bps = 0
            subfmt: int | None = None
            data_off = data_sz = 0
            while True:
                h = f.read(8)
                if len(h) < 8:
                    break
                cid = h[:4]
                csz = struct.unpack("<I", h[4:8])[0]
                if cid == b"fmt ":
                    body = f.read(csz)
                    if len(body) >= 16:
                        afmt, ch, sr, _br, ba, bps = struct.unpack("<HHIIHH", body[:16])
                        if afmt == 65534 and len(body) >= 40:
                            subfmt = struct.unpack("<H", body[24:26])[0]
                elif cid == b"data":
                    data_off = f.tell()
                    data_sz = csz
                    break
                else:
                    f.seek(csz + (csz % 2), 1)

            if ba <= 0 or sr <= 0 or data_sz <= 0 or ch not in (1, 2):
                return None
            total_frames = data_sz // ba
            dur_sec = total_frames / sr
            if dur_sec <= 0.05:
                return None

            is_float = (afmt == 3) or (afmt == 65534 and subfmt == 3)
            # Probe 8 evenly spaced short windows (256 frames each) across the file for fast SD scanning
            n_probes = 8
            block_f = min(256, total_frames)
            block_rms: list[float] = []
            global_peak = 0.0

            for k in range(n_probes):
                pos = int((total_frames - block_f) * k / max(1, n_probes - 1))
                f.seek(data_off + pos * ba)
                raw = f.read(block_f * ba)
                if len(raw) < ba:
                    continue
                vals: list[float] = []
                if is_float and bps == 32:
                    n = len(raw) // 4
                    vals = [v if math.isfinite(v) else 0.0 for v in struct.unpack(f"<{n}f", raw[: n * 4])]
                elif bps == 16:
                    n = len(raw) // 2
                    vals = [v / 32768.0 for v in struct.unpack(f"<{n}h", raw[: n * 2])]
                elif bps == 24:
                    mv = memoryview(raw)
                    for i in range(0, len(raw) - 2, 3):
                        v = mv[i] | (mv[i + 1] << 8) | (mv[i + 2] << 16)
                        if v & 0x800000:
                            v -= 0x1000000
                        vals.append(v / 8388608.0)
                elif bps == 32:
                    n = len(raw) // 4
                    vals = [v / 2147483648.0 for v in struct.unpack(f"<{n}i", raw[: n * 4])]
                else:
                    return None

                if not vals:
                    continue
                sq = 0.0
                for v in vals:
                    av = abs(v)
                    if av > global_peak:
                        global_peak = av
                    sq += v * v
                block_rms.append(math.sqrt(sq / len(vals)))

            if not block_rms or global_peak < 1e-4:
                return None

            # Threshold -50 dBFS ~= 0.00316
            active_blocks = sum(1 for r in block_rms if r >= 0.00316)
            active_ratio = active_blocks / len(block_rms)
            mean_rms = sum(block_rms) / len(block_rms)
            crest = global_peak / max(mean_rms, 1e-5)

            # Find best highlight window if file exceeds max_sec
            if dur_sec > max_sec:
                win_blocks = max(2, int(round(n_probes * (slice_sec / dur_sec))))
                best_idx = 0
                best_energy = -1.0
                for i in range(0, max(1, len(block_rms) - win_blocks + 1)):
                    e = sum(block_rms[i : i + win_blocks])
                    if e > best_energy:
                        best_energy = e
                        best_idx = i
                slice_start = max(0.0, (best_idx / n_probes) * dur_sec)
                slice_dur = min(slice_sec, dur_sec - slice_start)
            else:
                slice_start = 0.0
                slice_dur = dur_sec

            return ch, sr, bps, dur_sec, active_ratio, crest, slice_start, slice_dur
    except OSError:
        return None


def _score_candidate(
    ch: int,
    dur_sec: float,
    active_ratio: float,
    crest: float,
    *,
    prefer_sustained: bool,
) -> float:
    score = 0.0
    if ch == 2:
        score += 2.2  # Stereo spatial cloud bonus
    if 3.0 <= dur_sec <= 18.0:
        score += 3.0  # Grainer golden duration sweet spot
    elif 1.8 <= dur_sec < 3.0 or 18.0 < dur_sec <= 30.0:
        score += 1.5
    score += 3.5 * active_ratio  # Low silence ratio is crucial for Grainer POS scanning
    if prefer_sustained:
        # Lower crest factor = smoother sustained pad/drone/ambience
        score += 4.0 / max(1.5, min(crest, 20.0))
    else:
        score += 2.0 / max(1.5, min(crest, 20.0))
    return round(score, 4)


def _quick_audio_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        # Hash file size + first/middle/last 64KB for fast dedup across large libraries
        sz = path.stat().st_size
        h.update(str(sz).encode())
        h.update(f.read(65536))
        if sz > 131072:
            f.seek(sz // 2)
            h.update(f.read(65536))
    return h.hexdigest()[:24]


def _generic_grainer_target(rel_path_low: str, ch: int, dur: float, crest: float) -> str | None:
    """Keyword + DSP auto-discovery fallback for any user's arbitrary sample library."""
    if any(k in rel_path_low for k in ("kick", "snare", "hihat", "clap", "hat", "drum_hit", "drums/")):
        return None
    if any(k in rel_path_low for k in ("chord", "stab")):
        return "2-Tonal/Chords"
    if any(k in rel_path_low for k in ("drone", "vortex")):
        return "2-Tonal/Drones"
    if any(k in rel_path_low for k in ("pad", "string", "choir", "synth")):
        return "2-Tonal/Pads"
    if any(k in rel_path_low for k in ("ambien", "atmos", "soundscape", "room")):
        return "3-Textures/1-Ambience"
    if any(k in rel_path_low for k in ("found", "foley", "field", "texture", "nature", "rain", "wind", "metal", "wood")):
        return "3-Textures/2-Found Sounds"
    if any(k in rel_path_low for k in ("guitar", "gtr", "piano", "rhodes", "melod", "phrase", "vocal", "vox")):
        return "2-Tonal/Phrases"
    if any(k in rel_path_low for k in ("fx", "sfx", "glitch", "riser", "sweep")):
        return "4-FX"
    # Pure DSP fallback when path has no semantic keywords
    if dur >= 3.0 and ch == 2 and crest <= 6.5:
        return "2-Tonal/Pads"
    if dur >= 2.5 and crest <= 8.0:
        return "3-Textures/2-Found Sounds"
    return None


def plan_grainer_curation(
    *,
    user_root: Path,
    source_library_root: Path | None = None,
    uncler_m_root: Path | None = None,
    single_samples_dir: Path,
    buckets: tuple[CurationBucket, ...] = DEFAULT_SCHEME_A_BUCKETS,
) -> GrainerPlan:
    """Scan read-only source pools, score candidates by DSP suitability, and build curation plan.

    Automatically falls back to generic Keyword + DSP auto-discovery when none of the named
    default subfolders exist in `source_library_root`.
    """
    lib_root_in = source_library_root if source_library_root is not None else uncler_m_root
    if lib_root_in is None:
        raise ValueError("source_library_root is required")
    user_root = user_root.expanduser().resolve()
    lib_root = lib_root_in.expanduser().resolve()
    single_samples_dir = single_samples_dir.expanduser().resolve()
    if not lib_root.is_dir():
        raise FileNotFoundError(
            f"Source sample library directory not found: {lib_root}\n"
            "Make sure your Tonverk SD card is mounted and `grainer.source_library_root` is set in config.toml."
        )
    plan = GrainerPlan(single_samples_dir=single_samples_dir)

    seen_hashes: set[str] = set()
    used_dst_lower: set[str] = set()
    library_matched_any = False

    for bucket in buckets:
        base_root = (user_root / "Recordings") if bucket.source_root_key == "recordings" else lib_root
        by_sub: dict[str, list[GrainerCandidate]] = {}
        scanned_here = 0

        for sub in bucket.source_subfolders:
            src_dir = base_root if sub == "." else (base_root / sub)
            if not src_dir.is_dir():
                continue
            if bucket.source_root_key != "recordings":
                library_matched_any = True
            cands: list[GrainerCandidate] = []
            for p in sorted(src_dir.rglob("*.wav")):
                if not p.is_file() or p.name.startswith("._"):
                    continue
                scanned_here += 1
                metrics = _analyze_wav_for_grainer(p, max_sec=bucket.max_sec)
                if metrics is None:
                    continue
                ch, sr, bps, dur, active_ratio, crest, s_start, s_dur = metrics
                if dur < bucket.min_sec:
                    continue
                # Reject heavily silent files when filtering large pools
                if bucket.quota > 0 and active_ratio < 0.45:
                    continue
                score = _score_candidate(
                    ch, dur, active_ratio, crest, prefer_sustained=bucket.prefer_sustained
                )
                cands.append(
                    GrainerCandidate(
                        src_path=p,
                        source_subfolder=sub,
                        target_rel_dir=bucket.target_rel_dir,
                        clean_filename=sanitize_grainer_filename(p.stem),
                        channels=ch,
                        sample_rate=sr,
                        bits_per_sample=bps,
                        duration_sec=dur,
                        active_ratio=active_ratio,
                        crest_factor=crest,
                        score=score,
                        slice_start_sec=s_start,
                        slice_dur_sec=s_dur,
                    )
                )
            # Sort best DSP-scored candidates first
            cands.sort(key=lambda c: (-c.score, c.src_path.name.lower()))
            by_sub[sub] = cands

        plan.bucket_scanned[bucket.target_rel_dir] = scanned_here

        # Select items: quota==0 takes all; otherwise balanced round-robin across subfolders
        chosen: list[GrainerCandidate] = []
        if bucket.quota <= 0:
            for sub in bucket.source_subfolders:
                chosen.extend(by_sub.get(sub, []))
        else:
            # Special boost: keep all Tier-1 GTR in Phrases before filling remaining with melodic loops
            remaining = bucket.quota
            if "GTR" in by_sub and len(bucket.source_subfolders) > 1:
                gtr_take = by_sub["GTR"][: min(25, remaining)]
                chosen.extend(gtr_take)
                remaining -= len(gtr_take)
                other_subs = [s for s in bucket.source_subfolders if s != "GTR"]
            else:
                other_subs = list(bucket.source_subfolders)

            cursors = {s: 0 for s in other_subs}
            while remaining > 0:
                progressed = False
                for s in other_subs:
                    pool = by_sub.get(s, [])
                    idx = cursors[s]
                    if idx < len(pool) and remaining > 0:
                        chosen.append(pool[idx])
                        cursors[s] = idx + 1
                        remaining -= 1
                        progressed = True
                if not progressed:
                    break

        accepted = 0
        for c in chosen:
            h = _quick_audio_sha256(c.src_path)
            if h in seen_hashes:
                plan.duplicates_skipped += 1
                continue
            seen_hashes.add(h)
            c.sha256 = h

            # Resolve unique destination filename within target_rel_dir
            fn = c.clean_filename
            cand_rel = f"{bucket.target_rel_dir}/{fn}"
            if cand_rel.lower() in used_dst_lower:
                stem = Path(fn).stem
                n = 2
                while f"{bucket.target_rel_dir}/{stem} {n}.wav".lower() in used_dst_lower:
                    n += 1
                fn = f"{stem} {n}.wav"
                cand_rel = f"{bucket.target_rel_dir}/{fn}"
            used_dst_lower.add(cand_rel.lower())
            c.clean_filename = fn
            plan.selected.append(c)
            accepted += 1

        plan.bucket_selected[bucket.target_rel_dir] = accepted

    # Generic Keyword + DSP Auto-Discovery Fallback when none of the named default subfolders exist
    if not library_matched_any:
        quotas = {
            "2-Tonal/Chords": 25,
            "2-Tonal/Pads": 30,
            "2-Tonal/Drones": 30,
            "2-Tonal/Phrases": 40,
            "3-Textures/1-Ambience": 25,
            "3-Textures/2-Found Sounds": 40,
            "4-FX": 30,
        }
        discovered: dict[str, list[GrainerCandidate]] = {k: [] for k in quotas}
        scanned_generic = 0
        for p in sorted(lib_root.rglob("*.wav")):
            if not p.is_file() or p.name.startswith("._"):
                continue
            scanned_generic += 1
            metrics = _analyze_wav_for_grainer(p, max_sec=MAX_GRAINER_SEC)
            if metrics is None:
                continue
            ch, sr, bps, dur, active_ratio, crest, s_start, s_dur = metrics
            if dur < MIN_GRAINER_SEC or active_ratio < 0.45:
                continue
            rel_low = p.relative_to(lib_root).as_posix().lower()
            target_dir = _generic_grainer_target(rel_low, ch, dur, crest)
            if target_dir is None:
                continue
            score = _score_candidate(
                ch,
                dur,
                active_ratio,
                crest,
                prefer_sustained=(target_dir != "4-FX"),
            )
            discovered[target_dir].append(
                GrainerCandidate(
                    src_path=p,
                    source_subfolder=p.parent.relative_to(lib_root).as_posix(),
                    target_rel_dir=target_dir,
                    clean_filename=sanitize_grainer_filename(p.stem),
                    channels=ch,
                    sample_rate=sr,
                    bits_per_sample=bps,
                    duration_sec=dur,
                    active_ratio=active_ratio,
                    crest_factor=crest,
                    score=score,
                    slice_start_sec=s_start,
                    slice_dur_sec=s_dur,
                )
            )
        for target_dir, cands in discovered.items():
            cands.sort(key=lambda c: (-c.score, c.src_path.name.lower()))
            plan.bucket_scanned[target_dir] = len(cands)
            accepted = 0
            for c in cands[: quotas[target_dir]]:
                h = _quick_audio_sha256(c.src_path)
                if h in seen_hashes:
                    plan.duplicates_skipped += 1
                    continue
                seen_hashes.add(h)
                c.sha256 = h
                fn = c.clean_filename
                cand_rel = f"{target_dir}/{fn}"
                if cand_rel.lower() in used_dst_lower:
                    stem = Path(fn).stem
                    n = 2
                    while f"{target_dir}/{stem} {n}.wav".lower() in used_dst_lower:
                        n += 1
                    fn = f"{stem} {n}.wav"
                    cand_rel = f"{target_dir}/{fn}"
                used_dst_lower.add(cand_rel.lower())
                c.clean_filename = fn
                plan.selected.append(c)
                accepted += 1
            plan.bucket_selected[target_dir] = accepted

    return plan


def _transcode_grainer_sample(cand: GrainerCandidate, dst_path: Path) -> bool:
    """Convert & normalize sample to 48 kHz / 24-bit PCM WAV (-1.0 dBFS peak, 8ms fades) via ffmpeg."""
    ffmpeg = shutil.which("ffmpeg")
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    if not ffmpeg:
        raise RuntimeError(
            "ffmpeg is required for 48 kHz / 24-bit Grainer transcoding & normalization.\n"
            "  macOS:   brew install ffmpeg\n"
            "  Windows: winget install Gyan.FFmpeg\n"
            "  Linux:   sudo apt install ffmpeg"
        )

    # Build slice + trim filter
    trim_args: list[str] = []
    if cand.slice_start_sec > 0.01:
        trim_args.extend(["-ss", f"{cand.slice_start_sec:.3f}"])
    if cand.slice_dur_sec < cand.duration_sec - 0.05:
        trim_args.extend(["-t", f"{cand.slice_dur_sec:.3f}"])

    # Pass 1: measure true max_volume of the target slice via volumedetect
    p1 = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-nostats",
            "-v",
            "info",
            *trim_args,
            "-i",
            str(cand.src_path),
            "-af",
            "silenceremove=start_periods=1:start_threshold=-60dB:stop_periods=-1:stop_duration=0.35:stop_threshold=-60dB,volumedetect",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    max_vol_m = re.search(r"max_volume:\s*(-?\d+(?:\.\d+)?)\s*dB", p1.stderr)
    gain_db = 0.0
    if max_vol_m:
        max_db = float(max_vol_m.group(1))
        if -60.0 < max_db < 30.0:
            gain_db = TARGET_PEAK_DBFS - max_db

    # Pass 2: high-quality 48kHz swresample, 24-bit PCM, -1.0 dBFS peak normalize, 8ms fade-in/out
    fade_d = 0.008
    fade_out_st = max(0.1, cand.slice_dur_sec - fade_d)
    afilter = (
        f"silenceremove=start_periods=1:start_threshold=-60dB:stop_periods=-1:stop_duration=0.35:stop_threshold=-60dB,"
        f"volume={gain_db:.2f}dB,"
        f"aresample={TARGET_SAMPLE_RATE}:filter_size=64:phase_shift=10:cutoff=0.98,"
        f"afade=t=in:st=0:d={fade_d},"
        f"areverse,afade=t=in:st=0:d={fade_d},areverse"
    )

    p2 = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            *trim_args,
            "-i",
            str(cand.src_path),
            "-af",
            afilter,
            "-c:a",
            "pcm_s24le",
            "-ar",
            str(TARGET_SAMPLE_RATE),
            "-map_metadata",
            "-1",
            "-fflags",
            "+bitexact",
            str(dst_path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if p2.returncode != 0 or not dst_path.is_file() or dst_path.stat().st_size < 1024:
        # Safe fallback without silenceremove in case entire tail was below -60dB
        afilter_fb = (
            f"volume={gain_db:.2f}dB,"
            f"aresample={TARGET_SAMPLE_RATE}:filter_size=64:phase_shift=10:cutoff=0.98,"
            f"afade=t=in:st=0:d={fade_d},"
            f"afade=t=out:st={fade_out_st:.3f}:d={fade_d}"
        )
        p3 = subprocess.run(
            [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                *trim_args,
                "-i",
                str(cand.src_path),
                "-af",
                afilter_fb,
                "-c:a",
                "pcm_s24le",
                "-ar",
                str(TARGET_SAMPLE_RATE),
                "-map_metadata",
                "-1",
                "-fflags",
                "+bitexact",
                str(dst_path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        return p3.returncode == 0 and dst_path.is_file() and dst_path.stat().st_size >= 1024
    return True


def curate_grainer_library(
    *,
    user_root: Path,
    source_library_root: Path | None = None,
    uncler_m_root: Path | None = None,
    single_samples_dir: Path,
    manifest_path: Path,
    dry_run: bool = True,
    clean_sd: bool = True,
    buckets: tuple[CurationBucket, ...] = DEFAULT_SCHEME_A_BUCKETS,
) -> tuple[GrainerPlan, GrainerCurateResult]:
    """Run Grainer curation (read-only on source library -> normalized 48kHz/24-bit in User/Single Samples)."""
    plan = plan_grainer_curation(
        user_root=user_root,
        source_library_root=source_library_root,
        uncler_m_root=uncler_m_root,
        single_samples_dir=single_samples_dir,
        buckets=buckets,
    )
    if dry_run:
        return plan, GrainerCurateResult(
            dry_run=True,
            manifest_path=None,
            clean_message="Dry-Run 模式（未寫入任何檔案）",
        )

    ss_root = single_samples_dir.expanduser().resolve()
    written = 0
    failed = 0
    total_bytes = 0
    entries: list[dict[str, object]] = []

    for cand in plan.selected:
        dst = ss_root / cand.target_rel_dir / cand.clean_filename
        ok = _transcode_grainer_sample(cand, dst)
        if ok:
            sz = dst.stat().st_size
            written += 1
            total_bytes += sz
            entries.append(
                {
                    "src": str(cand.src_path),
                    "dst_rel": str(dst.relative_to(ss_root)),
                    "bucket": cand.target_rel_dir,
                    "source_subfolder": cand.source_subfolder,
                    "src_dur_sec": round(cand.duration_sec, 2),
                    "slice_start_sec": round(cand.slice_start_sec, 2),
                    "slice_dur_sec": round(cand.slice_dur_sec, 2),
                    "score": cand.score,
                    "dst_bytes": sz,
                }
            )
        else:
            failed += 1

    # Remove any .DS_Store and AppleDouble files inside Single Samples
    for ds in list(ss_root.rglob(".DS_Store")):
        if ds.is_file():
            try:
                ds.unlink()
            except OSError:
                pass
    clean_msg = "略過 macOS 幽靈檔清理"
    if clean_sd:
        _ok, clean_msg = clean_appledouble_files(ss_root)

    mpath = manifest_path.expanduser().resolve()
    mpath.parent.mkdir(parents=True, exist_ok=True)
    mpath.write_text(
        json.dumps(
            {
                "created_at": datetime.now().isoformat(timespec="seconds"),
                "single_samples_dir": str(ss_root),
                "written_count": written,
                "failed_count": failed,
                "duplicates_skipped": plan.duplicates_skipped,
                "total_dst_bytes": total_bytes,
                "bucket_selected": plan.bucket_selected,
                "files": entries,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    return plan, GrainerCurateResult(
        dry_run=False,
        manifest_path=mpath,
        written_count=written,
        failed_count=failed,
        total_dst_bytes=total_bytes,
        clean_message=clean_msg,
    )
