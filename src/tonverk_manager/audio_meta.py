"""Lightweight WAV header parser, content hasher, and 4-signal One-Shot vs Loop detector.

Zero external dependencies (pure Python stdlib: struct, hashlib, math, re).
"""

from __future__ import annotations

import hashlib
import math
import re
import struct
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class WavInfo:
    duration_sec: float | None = None
    sample_rate: int | None = None
    bit_depth: int | None = None
    channels: int | None = None
    audio_format: int | None = None  # 1 = PCM, 3 = IEEE float
    data_offset: int = 0
    data_size: int = 0
    acid_is_oneshot: bool | None = None
    has_smpl_loop: bool = False
    content_hash: str = ""


_LOOP_FOLDER_RE = re.compile(
    r"(?:^|[\s._\-])(?:loops?|breaks?|breakbeats?|top[\s._\-]?loops?|full[\s._\-]?loops?|grooves?|patterns?)(?:$|[\s._\-])",
    re.IGNORECASE,
)
_ONESHOT_FOLDER_RE = re.compile(
    r"(?:^|[\s._\-])(?:one[\s._\-]?shots?|single[\s._\-]?hits?|individual[\s._\-]?hits?|hits?)(?:$|[\s._\-])",
    re.IGNORECASE,
)
_LOOP_NAME_RE = re.compile(
    r"(?:^|[^a-zA-Z])(?:loop|drumloop|toploop|top[\s._\-]?loop|break|brk|groove|\d+[\s._\-]?bars?)(?:[^a-zA-Z]|$)",
    re.IGNORECASE,
)
_BPM_TAG_RE = re.compile(
    r"(?:^|[^a-zA-Z0-9])(?:(?:[6-9]\d|1\d\d|2[0-2]\d)\s*bpm|bpm\s*(?:[6-9]\d|1\d\d|2[0-2]\d))(?:[^a-zA-Z0-9]|$)",
    re.IGNORECASE,
)
_ONESHOT_NAME_RE = re.compile(
    r"(?:^|[^a-zA-Z])(?:one[\s._\-]?shot|oneshot)(?:[^a-zA-Z]|$)",
    re.IGNORECASE,
)

LONG_DECAY_CATEGORIES = {"Cymbal"}


def inspect_wav(path: Path, *, compute_hash: bool = True) -> WavInfo:
    """Parse WAV RIFF chunks quickly without loading the entire file into memory."""
    try:
        file_size = path.stat().st_size
        with path.open("rb") as f:
            riff_hdr = f.read(12)
            if len(riff_hdr) < 12 or riff_hdr[:4] != b"RIFF" or riff_hdr[8:12] != b"WAVE":
                return WavInfo()

            audio_format = None
            channels = None
            sample_rate = None
            byte_rate = None
            bit_depth = None
            data_offset = 0
            data_size = 0
            acid_is_oneshot: bool | None = None
            has_smpl_loop = False

            # Walk RIFF chunks (cap at 64 chunks to avoid pathological files)
            for _ in range(64):
                chunk_hdr = f.read(8)
                if len(chunk_hdr) < 8:
                    break
                chunk_id, chunk_size = struct.unpack("<4sI", chunk_hdr)
                chunk_data_pos = f.tell()

                if chunk_id == b"fmt " and chunk_size >= 16:
                    fmt_bytes = f.read(16)
                    if len(fmt_bytes) == 16:
                        (
                            audio_format,
                            channels,
                            sample_rate,
                            byte_rate,
                            _block_align,
                            bit_depth,
                        ) = struct.unpack("<HHIIHH", fmt_bytes)
                elif chunk_id == b"data":
                    data_offset = chunk_data_pos
                    data_size = chunk_size
                elif chunk_id == b"acid" and chunk_size >= 4:
                    flags_bytes = f.read(4)
                    if len(flags_bytes) == 4:
                        (acid_flags,) = struct.unpack("<I", flags_bytes)
                        # ACID WAV spec: bit 0 (0x01) = One-Shot, 0 = Loop/Beatmapped
                        acid_is_oneshot = bool(acid_flags & 0x01)
                elif chunk_id == b"smpl" and chunk_size >= 32:
                    smpl_bytes = f.read(32)
                    if len(smpl_bytes) == 32:
                        num_loops = struct.unpack_from("<I", smpl_bytes, 28)[0]
                        has_smpl_loop = num_loops > 0

                # Advance to next chunk (chunks are word-aligned)
                next_pos = chunk_data_pos + chunk_size + (chunk_size % 2)
                if next_pos <= chunk_data_pos or next_pos > file_size:
                    break
                f.seek(next_pos)

            duration_sec: float | None = None
            if byte_rate and byte_rate > 0 and data_size > 0:
                duration_sec = data_size / float(byte_rate)
            elif sample_rate and channels and bit_depth and data_size > 0:
                bps = sample_rate * channels * (bit_depth // 8)
                if bps > 0:
                    duration_sec = data_size / float(bps)

            content_hash = ""
            if compute_hash and data_offset > 0 and data_size > 0:
                f.seek(data_offset)
                head = f.read(min(65536, data_size))
                h = hashlib.sha1()
                h.update(struct.pack("<Q", data_size))
                h.update(head)
                content_hash = h.hexdigest()[:16]

            return WavInfo(
                duration_sec=duration_sec,
                sample_rate=sample_rate,
                bit_depth=bit_depth,
                channels=channels,
                audio_format=audio_format,
                data_offset=data_offset,
                data_size=data_size,
                acid_is_oneshot=acid_is_oneshot,
                has_smpl_loop=has_smpl_loop,
                content_hash=content_hash,
            )
    except OSError:
        return WavInfo()


def _analyze_envelope_is_loop(path: Path, info: WavInfo) -> tuple[bool, str]:
    """Signal 4: Lightweight RMS envelope & multi-peak rhythm detector for ambiguous durations.

    Samples 32 short windows across the PCM data without decoding the whole file.
    A true drum one-shot peaks early and decays; a drum loop has multiple distinct
    rhythmic peaks (>=3) and sustained energy into the second half of the file.
    """
    if (
        info.audio_format != 1
        or info.bit_depth not in (16, 24)
        or not info.channels
        or not info.sample_rate
        or info.data_size <= 0
    ):
        return False, ""

    bytes_per_sample = info.bit_depth // 8
    frame_size = bytes_per_sample * info.channels
    total_frames = info.data_size // frame_size
    if total_frames < 512:
        return False, ""

    num_windows = 32
    window_frames = min(256, max(32, total_frames // (num_windows * 2)))
    step_frames = max(1, (total_frames - window_frames) // num_windows)

    rms_values: list[float] = []
    try:
        with path.open("rb") as f:
            for i in range(num_windows):
                frame_idx = i * step_frames
                f.seek(info.data_offset + frame_idx * frame_size)
                raw = f.read(window_frames * frame_size)
                if len(raw) < frame_size:
                    rms_values.append(0.0)
                    continue

                sq_sum = 0.0
                count = 0
                if info.bit_depth == 16:
                    # Read first channel samples
                    step = info.channels
                    samples = struct.unpack(f"<{len(raw) // 2}h", raw)
                    for s in samples[::step]:
                        val = s / 32768.0
                        sq_sum += val * val
                        count += 1
                else:  # 24-bit little-endian PCM
                    for off in range(0, len(raw) - 2, frame_size):
                        b0, b1, b2 = raw[off], raw[off + 1], raw[off + 2]
                        val_int = b0 | (b1 << 8) | (b2 << 16)
                        if val_int & 0x800000:
                            val_int -= 0x1000000
                        val = val_int / 8388608.0
                        sq_sum += val * val
                        count += 1

                rms_values.append(math.sqrt(sq_sum / count) if count else 0.0)
    except OSError:
        return False, ""

    peak_rms = max(rms_values, default=0.0)
    if peak_rms < 1e-4:
        return False, ""

    norm = [v / peak_rms for v in rms_values]
    # Count distinct onset peaks (rising edges above 0.32 after a dip)
    peaks = 0
    in_peak = False
    for v in norm:
        if v >= 0.35 and not in_peak:
            peaks += 1
            in_peak = True
        elif v < 0.20:
            in_peak = False

    first_half_avg = sum(norm[:16]) / 16.0
    second_half_avg = sum(norm[16:]) / 16.0
    sustain_ratio = (second_half_avg / first_half_avg) if first_half_avg > 1e-4 else 0.0

    # Multi-hit rhythmic loop signature: >= 3 distinct peaks AND sustained energy in 2nd half
    if peaks >= 3 and sustain_ratio >= 0.42:
        return True, f"envelope:multi_peak({peaks}p,ratio={sustain_ratio:.2f})"

    return False, ""


def detect_loop(
    path: Path,
    *,
    stem: str,
    subfolders: list[str],
    drum_type: str | None,
    info: WavInfo,
    default_max_sec: float = 2.5,
    cymbal_max_sec: float = 6.5,
    enable_envelope_analysis: bool = True,
) -> tuple[bool, str]:
    """4-signal precision One-Shot vs Loop classifier.

    Returns (is_loop, reason).
    """
    # --- Signal 1: Explicit folder / filename semantics ---
    for folder in subfolders:
        if _LOOP_FOLDER_RE.search(folder):
            return True, f"folder:{folder}"
        if _ONESHOT_FOLDER_RE.search(folder):
            # Still reject absurdly long files (> 12s) even in a one-shot folder
            if info.duration_sec is not None and info.duration_sec > 12.0:
                return True, f"duration:{info.duration_sec:.2f}s>12s"
            return False, ""

    if _ONESHOT_NAME_RE.search(stem):
        if info.duration_sec is not None and info.duration_sec > 12.0:
            return True, f"duration:{info.duration_sec:.2f}s>12s"
        return False, ""

    if _LOOP_NAME_RE.search(stem):
        return True, "name:loop_keyword"

    bpm_match = _BPM_TAG_RE.search(stem)
    if bpm_match:
        return True, f"name:bpm_tag({bpm_match.group(0).strip()})"

    # --- Signal 2: Embedded WAV ACID / SMPL loop chunks ---
    if info.acid_is_oneshot is False:
        return True, "wav_chunk:acid_loop"
    if info.has_smpl_loop and (info.duration_sec or 0.0) >= 1.2:
        return True, "wav_chunk:smpl_loop"

    # --- Signal 3: Category-aware duration bounds ---
    dur = info.duration_sec
    if dur is None:
        return False, ""

    soft_limit = cymbal_max_sec if drum_type in LONG_DECAY_CATEGORIES else default_max_sec
    hard_limit = max(soft_limit * 1.6, 4.5)

    if dur > hard_limit:
        return True, f"duration:{dur:.2f}s>{hard_limit:.1f}s"

    # --- Signal 4: Envelope multi-peak rhythm check in the gray zone ---
    if enable_envelope_analysis and dur >= 1.1:
        is_env_loop, env_reason = _analyze_envelope_is_loop(path, info)
        if is_env_loop:
            return True, env_reason

    # If still above soft_limit and didn't show a clean single-hit decay (e.g. non-PCM)
    if dur > soft_limit:
        # For Cymbals we already raised soft_limit to 6.5s; for Kick/Snare/Hat > 2.5s
        # check if it's truly decaying cleanly or just a long stem/loop
        if enable_envelope_analysis and info.audio_format == 1 and info.bit_depth in (16, 24):
            # Already passed envelope check as non-multi-peak (e.g. long reverb tail one-shot!)
            # Allow up to hard_limit for clean decaying reverb one-shots!
            return False, ""
        return True, f"duration:{dur:.2f}s>{soft_limit:.1f}s"

    return False, ""
