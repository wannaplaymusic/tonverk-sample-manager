"""Lightweight WAV header parser, content hasher, and 4-signal One-Shot vs Loop detector.

Zero external dependencies (pure Python stdlib: struct, hashlib, math, re).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path

from .wav_io import decode_pcm_bytes, parse_wav_meta, wav_data_sha256


@dataclass(frozen=True)
class WavInfo:
    duration_sec: float | None = None
    sample_rate: int | None = None
    bit_depth: int | None = None
    channels: int | None = None
    audio_format: int | None = None  # 1 = PCM, 3 = IEEE float, 65534 = Extensible
    subfmt: int | None = None
    data_offset: int = 0
    data_size: int = 0
    acid_is_oneshot: bool | None = None
    has_smpl_loop: bool = False
    content_hash: str = ""

    @property
    def is_pcm(self) -> bool:
        return self.audio_format == 1 or (self.audio_format == 65534 and self.subfmt == 1)

    @property
    def is_float32(self) -> bool:
        return self.bit_depth == 32 and (
            self.audio_format == 3 or (self.audio_format == 65534 and self.subfmt == 3)
        )


@dataclass(frozen=True)
class OneshotFeatures:
    """Lightweight acoustic descriptors for gradient kit ordering."""

    effective_decay_sec: float | None = None
    brightness_hz: float | None = None
    hat_openness_hint: int = 0  # -1 = closed, 0 = neutral, +1 = open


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
_CLOSED_HAT_HINT_RE = re.compile(
    r"(?:^|[^a-zA-Z])(?:chh?|closed[\s._\-]?hat|cl[\s._\-]?hat|closed|tight)(?:[^a-zA-Z]|$)",
    re.IGNORECASE,
)
_OPEN_HAT_HINT_RE = re.compile(
    r"(?:^|[^a-zA-Z])(?:ohh?|open[\s._\-]?hat|op[\s._\-]?hat|open|sizzle)(?:[^a-zA-Z]|$)",
    re.IGNORECASE,
)

LONG_DECAY_CATEGORIES = {"Cymbal"}


def inspect_wav(path: Path, *, compute_hash: bool = True) -> WavInfo:
    """Parse WAV RIFF chunks quickly without loading the entire file into memory."""
    meta = parse_wav_meta(path)
    if meta is None:
        return WavInfo()

    content_hash = ""
    if compute_hash and meta.data_offset > 0 and meta.data_size > 0:
        try:
            content_hash = wav_data_sha256(path, meta.data_offset, meta.data_size)
        except OSError:
            content_hash = ""

    return WavInfo(
        duration_sec=meta.duration_sec,
        sample_rate=meta.sample_rate or None,
        bit_depth=meta.bits_per_sample or None,
        channels=meta.channels or None,
        audio_format=meta.audio_fmt or None,
        subfmt=meta.subfmt,
        data_offset=meta.data_offset,
        data_size=meta.data_size,
        acid_is_oneshot=meta.acid_is_oneshot,
        has_smpl_loop=meta.has_smpl_loop,
        content_hash=content_hash,
    )


def _envelope_autocorr_peak(norm: list[float]) -> float:
    """Compute max normalized autocorrelation at rhythmic lags (4..16 windows) on RMS envelope."""
    n = len(norm)
    if n < 16:
        return 0.0
    mean = sum(norm) / n
    centered = [v - mean for v in norm]
    denom = sum(v * v for v in centered)
    if denom < 1e-8:
        return 0.0
    best = 0.0
    for lag in range(4, n // 2 + 1):
        corr = sum(centered[i] * centered[i + lag] for i in range(n - lag)) / denom
        if corr > best:
            best = corr
    return best


def _analyze_envelope_is_loop(path: Path, info: WavInfo) -> tuple[bool, str]:
    """Signal 4: Lightweight RMS envelope, multi-peak & autocorrelation rhythm detector.

    Samples 32 short windows across the PCM/float data without decoding the whole file.
    A true drum one-shot peaks early and decays; a drum loop has multiple distinct
    rhythmic peaks (>=3) and sustained energy or periodic autocorrelation into the
    second half of the file.
    """
    supported = (info.is_pcm and info.bit_depth in (16, 24, 32)) or info.is_float32
    if (
        not supported
        or not info.bit_depth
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

                vals = decode_pcm_bytes(
                    raw,
                    bits_per_sample=info.bit_depth,
                    is_float=info.is_float32,
                    channels=info.channels,
                    first_channel_only=True,
                )
                if not vals:
                    rms_values.append(0.0)
                    continue
                sq_sum = sum(v * v for v in vals)
                rms_values.append(math.sqrt(sq_sum / len(vals)))
    except OSError:
        return False, ""

    peak_rms = max(rms_values, default=0.0)
    if peak_rms < 1e-4:
        return False, ""

    norm = [v / peak_rms for v in rms_values]
    # Count distinct onset peaks (rising edges above 0.35 after a dip below 0.20)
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

    # Periodic envelope autocorrelation catches steady quantized 2-beat / 4-beat loops
    if peaks >= 2 and sustain_ratio >= 0.55:
        ac_peak = _envelope_autocorr_peak(norm)
        if ac_peak >= 0.50:
            return True, f"envelope:periodic({peaks}p,ac={ac_peak:.2f})"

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
        # Many sampler/DAW-exported drum one-shots carry an embedded `smpl` chunk.
        # When envelope analysis is available on PCM/float WAVs, verify whether the
        # audio actually has multi-peak rhythmic loop energy before rejecting it.
        can_check_env = enable_envelope_analysis and (
            (info.is_pcm and info.bit_depth in (16, 24, 32)) or info.is_float32
        )
        if can_check_env:
            is_env_loop, env_reason = _analyze_envelope_is_loop(path, info)
            if is_env_loop:
                return True, f"wav_chunk:smpl_loop+{env_reason}"
        else:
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
        if enable_envelope_analysis and (
            (info.is_pcm and info.bit_depth in (16, 24, 32)) or info.is_float32
        ):
            # Already passed envelope check as non-multi-peak (e.g. long reverb tail one-shot!)
            # Allow up to hard_limit for clean decaying reverb one-shots!
            return False, ""
        return True, f"duration:{dur:.2f}s>{soft_limit:.1f}s"

    return False, ""


def _detect_hat_openness_hint(stem: str, subfolders: list[str] | None = None) -> int:
    """Return -1 for closed hat hints, +1 for open hat hints, 0 for neutral."""
    texts = [stem]
    if subfolders:
        texts.extend(subfolders)
    for text in texts:
        is_open = bool(_OPEN_HAT_HINT_RE.search(text))
        is_closed = bool(_CLOSED_HAT_HINT_RE.search(text))
        if is_open and not is_closed:
            return 1
        if is_closed and not is_open:
            return -1
    return 0


def analyze_oneshot_features(
    path: Path,
    info: WavInfo,
    *,
    stem: str = "",
    subfolders: list[str] | None = None,
    drum_type: str | None = None,
) -> OneshotFeatures:
    """Compute lightweight effective decay (sec) and brightness (Hz) in pure Python.

    - Effective decay blends the -26 dB tail duration from onset with the 90%
      cumulative energy time, making it immune to trailing silence in WAV files.
    - Brightness is the energy-weighted zero-crossing frequency (Hz) over active
      windows (>= 15% of peak RMS), naturally separating dark/sub hits from
      bright/crisp hits without external DSP libraries.
    """
    hat_hint = (
        _detect_hat_openness_hint(stem, subfolders) if drum_type == "Hat" else 0
    )

    supported = (info.is_pcm and info.bit_depth in (16, 24, 32)) or info.is_float32
    if (
        not supported
        or not info.bit_depth
        or not info.channels
        or not info.sample_rate
        or info.data_size <= 0
    ):
        return OneshotFeatures(
            effective_decay_sec=info.duration_sec,
            brightness_hz=None,
            hat_openness_hint=hat_hint,
        )

    bytes_per_sample = info.bit_depth // 8
    frame_size = bytes_per_sample * info.channels
    total_frames = info.data_size // frame_size
    if total_frames < 64:
        return OneshotFeatures(
            effective_decay_sec=info.duration_sec,
            brightness_hz=None,
            hat_openness_hint=hat_hint,
        )

    # Cap analysis span to first 6.0 seconds for speed on long reverb tails
    max_frames = min(total_frames, int(info.sample_rate * 6.0))
    num_windows = 48
    window_frames = min(256, max(32, max_frames // (num_windows * 2)))
    if max_frames <= window_frames:
        num_windows = 1
        step_frames = 1
    else:
        step_frames = max(1, (max_frames - window_frames) // max(1, num_windows - 1))

    rms_values: list[float] = []
    zcr_hz_values: list[float] = []
    window_times: list[float] = []

    try:
        with path.open("rb") as f:
            for i in range(num_windows):
                frame_idx = min(i * step_frames, max(0, max_frames - window_frames))
                f.seek(info.data_offset + frame_idx * frame_size)
                raw = f.read(window_frames * frame_size)
                if len(raw) < frame_size:
                    break
                vals = decode_pcm_bytes(
                    raw,
                    bits_per_sample=info.bit_depth,
                    is_float=info.is_float32,
                    channels=info.channels,
                    first_channel_only=True,
                )
                n_vals = len(vals)
                if n_vals < 2:
                    continue

                sq_sum = 0.0
                crossings = 0
                prev = vals[0]
                sq_sum += prev * prev
                for cur in vals[1:]:
                    sq_sum += cur * cur
                    if (prev >= 0.0 and cur < 0.0) or (prev < 0.0 and cur >= 0.0):
                        crossings += 1
                    prev = cur

                rms = math.sqrt(sq_sum / n_vals)
                # Zero crossings per second / 2 approximates dominant frequency in Hz
                zcr_hz = (crossings * info.sample_rate) / (2.0 * (n_vals - 1))
                rms_values.append(rms)
                zcr_hz_values.append(zcr_hz)
                window_times.append((frame_idx + window_frames * 0.5) / info.sample_rate)
    except OSError:
        return OneshotFeatures(
            effective_decay_sec=info.duration_sec,
            brightness_hz=None,
            hat_openness_hint=hat_hint,
        )

    if not rms_values:
        return OneshotFeatures(
            effective_decay_sec=info.duration_sec,
            brightness_hz=None,
            hat_openness_hint=hat_hint,
        )

    peak_rms = max(rms_values)
    if peak_rms < 1e-5:
        return OneshotFeatures(
            effective_decay_sec=0.0,
            brightness_hz=0.0,
            hat_openness_hint=hat_hint,
        )

    peak_idx = rms_values.index(peak_rms)
    onset_idx = 0
    for i, r in enumerate(rms_values):
        if r >= 0.10 * peak_rms:
            onset_idx = i
            break

    onset_t = window_times[onset_idx]

    # 1. Tail duration where RMS stays >= 5% of peak (~ -26 dB)
    tail_idx = peak_idx
    for i in range(len(rms_values) - 1, peak_idx - 1, -1):
        if rms_values[i] >= 0.05 * peak_rms:
            tail_idx = i
            break
    t_tail = max(0.005, window_times[tail_idx] - onset_t)

    # 2. Cumulative 90% energy time from onset
    energies = [r * r for r in rms_values[onset_idx:]]
    total_energy = sum(energies)
    t_e90 = t_tail
    if total_energy > 0.0:
        acc = 0.0
        target = 0.90 * total_energy
        for offset, e in enumerate(energies):
            acc += e
            if acc >= target:
                t_e90 = max(0.005, window_times[onset_idx + offset] - onset_t)
                break

    effective_decay = round(0.5 * t_tail + 0.5 * t_e90, 4)

    # 3. Energy-weighted ZCR brightness over active windows (>= 15% of peak RMS)
    w_sum = 0.0
    wz_sum = 0.0
    for r, z in zip(rms_values, zcr_hz_values, strict=True):
        if r >= 0.15 * peak_rms:
            w = r * r
            w_sum += w
            wz_sum += w * z
    brightness_hz = round(wz_sum / w_sum, 1) if w_sum > 0.0 else 0.0

    return OneshotFeatures(
        effective_decay_sec=effective_decay,
        brightness_hz=brightness_hz,
        hat_openness_hint=hat_hint,
    )
