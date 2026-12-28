"""Elektron Tonverk Wavefinder / Waveswarmer wavetable specification, parser & DSP normalizer.

Zero external dependencies (Python 3.11+ stdlib only).
"""

from __future__ import annotations

import hashlib
import math
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

from ..wav_io import atomic_write_bytes, decode_pcm_bytes, parse_wav_meta

# Elektron Tonverk Wavefinder & OS 1.5 Waveswarmer specifications
# Verified against official Elektron manual & all 75 factory wavetables.
VALID_FRAME_SIZES: tuple[int, ...] = (64, 128, 256, 512, 1024, 2048, 4096)
DEFAULT_FRAME_SIZE: int = 2048
MIN_FRAMES: int = 2
MAX_NATIVE_FRAMES: int = 64
TARGET_SAMPLE_RATE: int = 48000
AUDIO_EXTS: frozenset[str] = frozenset(
    {".wav", ".aif", ".aiff", ".flac", ".m4a", ".caf", ".mp3", ".ogg", ".wt"}
)

_WT_SUFFIX_RE = re.compile(r"_wt(\d+)(r)?$", re.IGNORECASE)
_CLM_FRAME_RE = re.compile(r"<!>(\d+)")


@dataclass(frozen=True)
class WavHeader:
    audio_fmt: int  # 1=PCM, 3=IEEE float, 65534=Extensible
    channels: int
    sample_rate: int
    bits_per_sample: int
    block_align: int
    total_samples: int
    data_offset: int
    data_size: int
    chunks: tuple[str, ...]
    clm_text: str | None = None
    subfmt: int | None = None

    @property
    def is_pcm(self) -> bool:
        return self.audio_fmt == 1 or (self.audio_fmt == 65534 and self.subfmt == 1)

    @property
    def is_float32(self) -> bool:
        return self.bits_per_sample == 32 and (
            self.audio_fmt == 3 or (self.audio_fmt == 65534 and self.subfmt == 3)
        )


@dataclass
class WavetableInfo:
    path: Path
    rel_path: str
    file_size: int
    header: WavHeader | None
    detected_frame_size: int | None = None
    frame_count: int = 0
    is_raw_stepped: bool = False
    has_wt_suffix: bool = False
    tier: str = "invalid"  # "native" | "decimate" | "missing_suffix" | "invalid"
    pcm_sha256: str = ""
    issues: list[str] = field(default_factory=list)

    @property
    def is_valid_wavetable(self) -> bool:
        return self.tier in {"native", "decimate", "missing_suffix"}


def parse_wav_header(path: Path) -> WavHeader | None:
    """Parse RIFF/WAVE header, data offset/size, and metadata chunks without loading full PCM."""
    meta = parse_wav_meta(path)
    if meta is None:
        return None
    return WavHeader(
        audio_fmt=meta.audio_fmt,
        channels=meta.channels,
        sample_rate=meta.sample_rate,
        bits_per_sample=meta.bits_per_sample,
        block_align=meta.block_align,
        total_samples=meta.total_frames,
        data_offset=meta.data_offset,
        data_size=meta.data_size,
        chunks=meta.chunks,
        clm_text=meta.clm_text,
        subfmt=meta.subfmt,
    )


def read_mono_float_samples(path: Path, header: WavHeader | None = None) -> list[float]:
    """Decode mono WAV PCM/float (including WAVE_FORMAT_EXTENSIBLE) data into floats in [-1.0, 1.0]."""
    hdr = header or parse_wav_header(path)
    if hdr is None:
        raise ValueError(f"Failed to parse WAV header: {path}")
    if hdr.channels != 1:
        raise ValueError(f"Wavefinder requires Mono audio, got {hdr.channels}ch: {path}")

    with path.open("rb") as f:
        f.seek(hdr.data_offset)
        raw = f.read(hdr.data_size)

    if not (hdr.is_pcm or hdr.is_float32):
        raise ValueError(
            f"Unsupported WAV encoding (audio_fmt={hdr.audio_fmt}, subfmt={hdr.subfmt}, bps={hdr.bits_per_sample}): {path}"
        )
    samples = decode_pcm_bytes(
        raw[: hdr.total_samples * hdr.block_align],
        bits_per_sample=hdr.bits_per_sample,
        is_float=hdr.is_float32,
        channels=1,
    )
    if samples is None:
        raise ValueError(
            f"Unsupported WAV encoding (audio_fmt={hdr.audio_fmt}, subfmt={hdr.subfmt}, bps={hdr.bits_per_sample}): {path}"
        )
    return samples


def compute_pcm_sha256(path: Path, header: WavHeader) -> str:
    """Hash ONLY the raw PCM data chunk (ignoring RIFF header / clm chunk differences)."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        f.seek(header.data_offset)
        remaining = header.data_size
        while remaining > 0:
            chunk = f.read(min(remaining, 65536))
            if not chunk:
                break
            h.update(chunk)
            remaining -= len(chunk)
    return h.hexdigest()


def inspect_wavetable(path: Path, rel_path: str, *, compute_hash: bool = True) -> WavetableInfo:
    """Inspect an audio file and determine Tonverk Wavefinder compliance tier."""
    file_size = path.stat().st_size if path.exists() else 0
    if path.suffix.lower() != ".wav":
        return WavetableInfo(
            path=path,
            rel_path=rel_path,
            file_size=file_size,
            header=None,
            tier="invalid",
            issues=[f"非 .wav 檔 ({path.suffix.lower()})"],
        )

    hdr = parse_wav_header(path)
    if hdr is None:
        return WavetableInfo(
            path=path,
            rel_path=rel_path,
            file_size=file_size,
            header=None,
            tier="invalid",
            issues=["無效的 RIFF/WAVE 檔頭"],
        )

    issues: list[str] = []
    if hdr.channels != 1:
        return WavetableInfo(
            path=path,
            rel_path=rel_path,
            file_size=file_size,
            header=hdr,
            tier="invalid",
            issues=[f"非單聲道 ({hdr.channels}ch)"],
        )

    if hdr.bits_per_sample not in (16, 24, 32) or not (hdr.is_pcm or hdr.is_float32):
        return WavetableInfo(
            path=path,
            rel_path=rel_path,
            file_size=file_size,
            header=hdr,
            tier="invalid",
            issues=[f"Unsupported bit/encoding format (fmt={hdr.audio_fmt}, subfmt={hdr.subfmt}, {hdr.bits_per_sample}-bit)"],
        )

    stem = path.stem
    wt_match = _WT_SUFFIX_RE.search(stem)
    has_wt_suffix = wt_match is not None
    is_raw_stepped = False
    detected_frame_size: int | None = None
    missing_suffix = False

    if wt_match:
        cand = int(wt_match.group(1))
        if cand in VALID_FRAME_SIZES:
            detected_frame_size = cand
            is_raw_stepped = wt_match.group(2) is not None
        else:
            issues.append(f"檔名 _wt{cand} 非合法 2 的次方幀長")

    # Detect Serum clm chunk frame size
    if detected_frame_size is None and hdr.clm_text:
        cm = _CLM_FRAME_RE.search(hdr.clm_text)
        if cm:
            cand = int(cm.group(1))
            if cand in VALID_FRAME_SIZES:
                detected_frame_size = cand
                if cand != DEFAULT_FRAME_SIZE:
                    missing_suffix = True
                    issues.append(f"clm 標示幀長 {cand}，缺少 _wt{cand} 檔名後綴")

    # Special ground-truth detection: Intellijel Shapeshifter Raw banks (8 frames x 512 samples = 4096)
    rel_lower = rel_path.lower().replace("\\", "/")
    if (
        detected_frame_size is None
        and "shapeshifter" in rel_lower
        and "/raw/" in f"/{rel_lower}"
        and hdr.total_samples == 4096
        and hdr.bits_per_sample == 16
        and hdr.clm_text is None
    ):
        detected_frame_size = 512
        is_raw_stepped = True
        missing_suffix = True
        issues.append("Shapeshifter Raw (8x512) 缺少 _wt512r 後綴，直接載入會音高錯升 2 個八度")

    # Default Wavefinder assumption: 2048 samples per frame
    if detected_frame_size is None:
        detected_frame_size = DEFAULT_FRAME_SIZE

    if hdr.total_samples % detected_frame_size != 0:
        return WavetableInfo(
            path=path,
            rel_path=rel_path,
            file_size=file_size,
            header=hdr,
            detected_frame_size=detected_frame_size,
            tier="invalid",
            issues=[f"總取樣數 {hdr.total_samples} 無法整除幀長 {detected_frame_size}"],
        )

    frame_count = hdr.total_samples // detected_frame_size
    if frame_count < MIN_FRAMES:
        return WavetableInfo(
            path=path,
            rel_path=rel_path,
            file_size=file_size,
            header=hdr,
            detected_frame_size=detected_frame_size,
            frame_count=frame_count,
            tier="invalid",
            issues=[f"幀數不足 ({frame_count} < {MIN_FRAMES})"],
        )

    # Guard against accidental huge normal recordings that happen to be multiples of 2048
    if frame_count > 512:
        return WavetableInfo(
            path=path,
            rel_path=rel_path,
            file_size=file_size,
            header=hdr,
            detected_frame_size=detected_frame_size,
            frame_count=frame_count,
            tier="invalid",
            issues=[f"幀數過大 ({frame_count} > 512)，疑似一般長音檔"],
        )

    if hdr.sample_rate != TARGET_SAMPLE_RATE:
        issues.append(f"Header 取樣率為 {hdr.sample_rate} Hz（原廠基準為 48000 Hz）")
    if hdr.clm_text:
        issues.append("含 Serum clm chunk")

    if missing_suffix:
        tier = "missing_suffix"
    elif frame_count > MAX_NATIVE_FRAMES:
        tier = "decimate"
        issues.append(f"幀數 {frame_count} 超過原生上限 64（建議均勻降幀至 64）")
    else:
        tier = "native"

    pcm_hash = compute_pcm_sha256(path, hdr) if compute_hash else ""
    return WavetableInfo(
        path=path,
        rel_path=rel_path,
        file_size=file_size,
        header=hdr,
        detected_frame_size=detected_frame_size,
        frame_count=frame_count,
        is_raw_stepped=is_raw_stepped,
        has_wt_suffix=has_wt_suffix,
        tier=tier,
        pcm_sha256=pcm_hash,
        issues=issues,
    )


def select_decimated_frame_indices(total_frames: int, max_frames: int = MAX_NATIVE_FRAMES) -> list[int]:
    """Endpoint-preserving uniform frame selection: round(i * (N-1) / (M-1)).

    Guarantees frame 0 and frame N-1 are preserved with zero cross-frame averaging.
    """
    if total_frames <= max_frames:
        return list(range(total_frames))
    if max_frames < 2:
        raise ValueError("max_frames 必須 >= 2")
    return [round(i * (total_frames - 1) / (max_frames - 1)) for i in range(max_frames)]


def write_clean_float32_wav(
    output_path: Path,
    samples: list[float],
    sample_rate: int = TARGET_SAMPLE_RATE,
) -> str:
    """Write a pure Elektron-factory-identical 32-bit IEEE float Mono WAV (no extra chunks).

    Returns SHA-256 of the written file.
    """
    n = len(samples)
    data_bytes = struct.pack(f"<{n}f", *samples)
    channels = 1
    bits_per_sample = 32
    block_align = channels * (bits_per_sample // 8)
    byte_rate = sample_rate * block_align
    fmt_chunk = struct.pack(
        "<4sIHHIIHH",
        b"fmt ",
        16,
        3,  # IEEE float
        channels,
        sample_rate,
        byte_rate,
        block_align,
        bits_per_sample,
    )
    data_chunk = struct.pack("<4sI", b"data", len(data_bytes)) + data_bytes
    riff_size = 4 + len(fmt_chunk) + len(data_chunk)
    riff_header = struct.pack("<4sI4s", b"RIFF", riff_size, b"WAVE")

    payload = riff_header + fmt_chunk + data_chunk
    atomic_write_bytes(output_path, payload)
    return hashlib.sha256(payload).hexdigest()


@dataclass(frozen=True)
class NormalizeResult:
    src_frames: int
    dst_frames: int
    frame_size: int
    sample_rate: int
    dc_removed: bool
    peak_before: float
    peak_after: float
    dst_sha256: str


def normalize_wavetable(
    src_path: Path,
    dst_path: Path,
    *,
    frame_size: int,
    max_frames: int = MAX_NATIVE_FRAMES,
    target_sample_rate: int = TARGET_SAMPLE_RATE,
    remove_dc_offset: bool = True,
    peak_ceiling: float = 0.999,
) -> NormalizeResult:
    """Normalize a wavetable to Elektron Tonverk Factory standard WITHOUT time-axis SRC.

    - Preserves exact per-cycle `frame_size` samples (NO resampling!)
    - Writes 48 kHz header, 32-bit IEEE float Mono, zero extraneous chunks
    - Endpoint-preserving decimation if frame_count > max_frames
    - Per-frame DC offset removal & peak ceiling safety clamp
    """
    hdr = parse_wav_header(src_path)
    if hdr is None:
        raise ValueError(f"無效 WAV 檔：{src_path}")
    samples = read_mono_float_samples(src_path, hdr)
    if len(samples) % frame_size != 0:
        raise ValueError(
            f"取樣數 {len(samples)} 無法整除幀長 {frame_size}：{src_path}"
        )

    total_frames = len(samples) // frame_size
    indices = select_decimated_frame_indices(total_frames, max_frames=max_frames)

    out_frames: list[list[float]] = []
    peak_before = 0.0
    for idx in indices:
        start = idx * frame_size
        frame = samples[start : start + frame_size]
        # Replace NaN/Inf defensively
        cleaned = [0.0 if not math.isfinite(x) else x for x in frame]
        for x in cleaned:
            ax = abs(x)
            if ax > peak_before:
                peak_before = ax
        if remove_dc_offset and cleaned:
            mean = sum(cleaned) / len(cleaned)
            if abs(mean) > 1e-7:
                cleaned = [x - mean for x in cleaned]
        out_frames.append(cleaned)

    flat: list[float] = [x for fr in out_frames for x in fr]
    peak_after = max((abs(x) for x in flat), default=0.0)
    if peak_after > peak_ceiling and peak_after > 0.0:
        scale = peak_ceiling / peak_after
        flat = [x * scale for x in flat]
        peak_after = peak_ceiling

    dst_sha = write_clean_float32_wav(dst_path, flat, sample_rate=target_sample_rate)
    return NormalizeResult(
        src_frames=total_frames,
        dst_frames=len(out_frames),
        frame_size=frame_size,
        sample_rate=target_sample_rate,
        dc_removed=remove_dc_offset,
        peak_before=peak_before,
        peak_after=peak_after,
        dst_sha256=dst_sha,
    )
