"""Shared zero-dependency WAV I/O, hashing, filename hygiene, and FFmpeg DSP helpers.

Consolidates RIFF/WAVE parsing, PCM decoding, SHA-256 hashing, ASCII filename
sanitization, SD-card ghost cleanup, and adaptive FFmpeg resampling across all
Tonverk Sample Manager submodules.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import shutil
import struct
import subprocess
import tempfile
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .ffmpeg_bin import find_ffmpeg
from .validator import clean_appledouble_files

_UNSAFE_FILENAME_CHARS_RE = re.compile(r"[*?!'\"&+#%@()\[\]:<>|/\\]")
_WT_TAIL_RE = re.compile(r"(_wt\d+r?)$", re.IGNORECASE)


@dataclass(frozen=True)
class WavMeta:
    """Unified RIFF/WAVE header and metadata representation."""

    audio_fmt: int  # 1 = PCM, 3 = IEEE float, 65534 = WAVE_FORMAT_EXTENSIBLE
    subfmt: int | None
    channels: int
    sample_rate: int
    byte_rate: int
    bits_per_sample: int
    block_align: int
    data_offset: int
    data_size: int
    file_size: int
    chunks: tuple[str, ...] = ()
    clm_text: str | None = None
    acid_is_oneshot: bool | None = None
    has_smpl_loop: bool = False

    @property
    def is_pcm(self) -> bool:
        return self.audio_fmt == 1 or (self.audio_fmt == 65534 and self.subfmt == 1)

    @property
    def is_float32(self) -> bool:
        return self.bits_per_sample == 32 and (
            self.audio_fmt == 3 or (self.audio_fmt == 65534 and self.subfmt == 3)
        )

    @property
    def total_frames(self) -> int:
        if self.block_align <= 0 or self.data_size <= 0:
            return 0
        return self.data_size // self.block_align

    @property
    def duration_sec(self) -> float | None:
        if self.byte_rate > 0 and self.data_size > 0:
            return self.data_size / float(self.byte_rate)
        if self.sample_rate > 0 and self.total_frames > 0:
            return self.total_frames / float(self.sample_rate)
        if (
            self.sample_rate > 0
            and self.channels > 0
            and self.bits_per_sample > 0
            and self.data_size > 0
        ):
            bps = self.sample_rate * self.channels * (self.bits_per_sample // 8)
            if bps > 0:
                return self.data_size / float(bps)
        return None


def parse_wav_meta(path: Path, *, max_chunks: int = 64) -> WavMeta | None:
    """Safely parse RIFF/WAVE chunks without loading PCM payload into memory.

    Supports PCM, IEEE float, WAVE_FORMAT_EXTENSIBLE (65534), ACID, SMPL, and
    Serum `clm ` chunks, with chunk-count and EOF bounds protection against
    malformed files.
    """
    try:
        file_size = path.stat().st_size
        if file_size < 12:
            return None
        with path.open("rb") as f:
            riff = f.read(12)
            if len(riff) < 12 or riff[:4] != b"RIFF" or riff[8:12] != b"WAVE":
                return None

            audio_fmt = 0
            subfmt: int | None = None
            channels = 0
            sample_rate = 0
            byte_rate = 0
            block_align = 0
            bits_per_sample = 0
            data_offset = 0
            data_size = 0
            chunks: list[str] = []
            clm_text: str | None = None
            acid_is_oneshot: bool | None = None
            has_smpl_loop = False

            for _ in range(max_chunks):
                chunk_hdr = f.read(8)
                if len(chunk_hdr) < 8:
                    break
                chunk_id, chunk_size = struct.unpack("<4sI", chunk_hdr)
                chunk_data_pos = f.tell()

                if chunk_id == b"fmt " and chunk_size >= 16:
                    to_read = min(chunk_size, 40)
                    body = f.read(to_read)
                    if len(body) >= 16:
                        (
                            audio_fmt,
                            channels,
                            sample_rate,
                            byte_rate,
                            block_align,
                            bits_per_sample,
                        ) = struct.unpack("<HHIIHH", body[:16])
                        if audio_fmt == 65534 and len(body) >= 26:
                            subfmt = struct.unpack("<H", body[24:26])[0]
                elif chunk_id == b"data":
                    data_offset = chunk_data_pos
                    data_size = min(chunk_size, max(0, file_size - chunk_data_pos))
                else:
                    cid_str = chunk_id.decode("latin1", errors="replace")
                    chunks.append(cid_str)
                    if chunk_id == b"clm " and chunk_size > 0:
                        raw = f.read(min(chunk_size, 256))
                        clm_text = raw.decode("latin1", errors="replace").strip("\x00 ")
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

                next_pos = chunk_data_pos + chunk_size + (chunk_size % 2)
                if next_pos <= chunk_data_pos or next_pos > file_size:
                    break
                f.seek(next_pos)

            if block_align <= 0 or data_size <= 0:
                return None

            return WavMeta(
                audio_fmt=audio_fmt,
                subfmt=subfmt,
                channels=channels,
                sample_rate=sample_rate,
                byte_rate=byte_rate,
                bits_per_sample=bits_per_sample,
                block_align=block_align,
                data_offset=data_offset,
                data_size=data_size,
                file_size=file_size,
                chunks=tuple(chunks),
                clm_text=clm_text,
                acid_is_oneshot=acid_is_oneshot,
                has_smpl_loop=has_smpl_loop,
            )
    except OSError:
        return None


def decode_pcm_bytes(
    raw: bytes,
    *,
    bits_per_sample: int,
    is_float: bool = False,
    channels: int = 1,
    first_channel_only: bool = False,
) -> list[float] | None:
    """Decode raw little-endian PCM/float bytes into normalized floats in [-1.0, 1.0]."""
    step = channels if first_channel_only and channels > 1 else 1
    if is_float and bits_per_sample == 32:
        n = len(raw) // 4
        vals = struct.unpack(f"<{n}f", raw[: n * 4])
        if step > 1:
            vals = vals[::step]
        return [v if math.isfinite(v) else 0.0 for v in vals]
    if bits_per_sample == 16:
        n = len(raw) // 2
        vals = struct.unpack(f"<{n}h", raw[: n * 2])
        if step > 1:
            vals = vals[::step]
        return [v / 32768.0 for v in vals]
    if bits_per_sample == 24:
        mv = memoryview(raw)
        stride = 3 * step
        out: list[float] = []
        for i in range(0, len(raw) - 2, stride):
            val = mv[i] | (mv[i + 1] << 8) | (mv[i + 2] << 16)
            if val & 0x800000:
                val -= 0x1000000
            out.append(val / 8388608.0)
        return out
    if bits_per_sample == 32:
        n = len(raw) // 4
        vals = struct.unpack(f"<{n}i", raw[: n * 4])
        if step > 1:
            vals = vals[::step]
        return [v / 2147483648.0 for v in vals]
    return None


def file_sha256(path: Path, *, chunk_size: int = 65536) -> str:
    """Compute full SHA-256 hex digest of a file using streaming reads."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(chunk_size):
            h.update(chunk)
    return h.hexdigest()


def quick_audio_sha256(path: Path) -> str:
    """Fast SHA-256 fingerprint hashing file size + head 64 KB + middle 64 KB + tail 32 KB (24 hex chars)."""
    h = hashlib.sha256()
    sz = path.stat().st_size
    h.update(struct.pack("<Q", sz))
    with path.open("rb") as f:
        if sz <= 2 * 1024 * 1024:
            while chunk := f.read(65536):
                h.update(chunk)
        else:
            h.update(f.read(65536))
            f.seek(sz // 2)
            h.update(f.read(65536))
            f.seek(max(0, sz - 32768))
            h.update(f.read(32768))
    return h.hexdigest()[:24]


def wav_data_sha256(path: Path, data_offset: int, data_size: int) -> str:
    """Compute SHA-256 fingerprint over WAV PCM payload (full payload <=2 MB; head+mid+tail for larger)."""
    h = hashlib.sha256()
    h.update(struct.pack("<Q", data_size))
    with path.open("rb") as f:
        if data_size <= 2 * 1024 * 1024:
            f.seek(data_offset)
            remaining = data_size
            while remaining > 0:
                chunk = f.read(min(65536, remaining))
                if not chunk:
                    break
                h.update(chunk)
                remaining -= len(chunk)
        else:
            f.seek(data_offset)
            h.update(f.read(min(65536, data_size)))
            f.seek(data_offset + data_size // 2)
            h.update(f.read(min(65536, data_size - data_size // 2)))
            tail_len = min(32768, data_size)
            f.seek(data_offset + data_size - tail_len)
            h.update(f.read(tail_len))
    return h.hexdigest()[:24]


def clean_ascii_stem(text: str, *, max_len: int = 28, default: str = "Sample") -> str:
    """Produce a clean, pure-ASCII, Tonverk OLED-friendly filename stem."""
    s = text.encode("ascii", "ignore").decode("ascii")
    s = _UNSAFE_FILENAME_CHARS_RE.sub(" ", s)
    s = s.replace("_", " ").replace("-", " ")
    s = re.sub(r"\s+", " ", s).strip()
    if not s:
        return default
    if len(s) > max_len:
        s = s[:max_len].rstrip()
    return s or default


def resolve_unique_rel_path(
    folder: str,
    filename: str,
    used_lower: set[str],
    *,
    preserve_wt_suffix: bool = False,
    paren_style: bool = False,
) -> str:
    """Ensure case-insensitive path uniqueness on FAT32/exFAT/macOS without silent overwrites."""
    cand = f"{folder}/{filename}"
    if cand.lower() not in used_lower:
        used_lower.add(cand.lower())
        return cand

    p = Path(filename)
    stem = p.stem
    suffix = p.suffix or ".wav"
    wt_tail = ""
    if preserve_wt_suffix:
        m = _WT_TAIL_RE.search(stem)
        if m:
            wt_tail = m.group(1)
            stem = stem[: -len(wt_tail)]

    idx = 2
    while True:
        tag = f" ({idx})" if paren_style else f" {idx}"
        alt = f"{folder}/{stem}{tag}{wt_tail}{suffix}"
        if alt.lower() not in used_lower:
            used_lower.add(alt.lower())
            return alt
        idx += 1


def safe_replace(src: Path, dst: Path, *, retries: int = 5, base_delay: float = 0.05) -> None:
    """Atomically replace `dst` with `src`, retrying transient Windows exFAT PermissionErrors."""
    for attempt in range(retries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == retries - 1:
                raise
            time.sleep(base_delay * (2**attempt))


def atomic_write_bytes(target_path: Path, payload: bytes) -> None:
    """Write bytes atomically in the same directory with flush + os.fsync for exFAT/SD safety."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(target_path.parent),
        prefix=f".{target_path.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(payload)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        safe_replace(tmp_path, target_path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def atomic_write_text(target_path: Path, content: str, *, encoding: str = "utf-8") -> None:
    """Write UTF-8 text atomically with LF line endings and fsync."""
    atomic_write_bytes(target_path, content.replace("\r\n", "\n").encode(encoding))


def cleanup_sd_hygiene(root: Path, *, clean_appledouble: bool = True) -> tuple[int, str]:
    """Remove `.DS_Store` files and optionally clean macOS `._*` AppleDouble files."""
    removed_ds = 0
    if root.is_dir():
        for ds in list(root.rglob(".DS_Store")):
            if ds.is_file():
                try:
                    ds.unlink()
                    removed_ds += 1
                except OSError:
                    pass
    if clean_appledouble:
        _ok, clean_msg = clean_appledouble_files(root)
        return removed_ds, clean_msg
    return removed_ds, "Skipped macOS ghost-file cleanup"


@lru_cache(maxsize=4)
def ffmpeg_supports_soxr(ffmpeg_bin: str | None = None) -> bool:
    """Detect at runtime whether the available ffmpeg binary is compiled with libsoxr."""
    exe = find_ffmpeg(ffmpeg_bin)
    if not exe:
        return False
    try:
        proc = subprocess.run(
            [exe, "-buildconf"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
        return "--enable-libsoxr" in (proc.stdout + proc.stderr)
    except Exception:
        return False


def build_ffmpeg_resample_filter(
    target_sr: int,
    *,
    codec: str = "pcm_s24le",
    ffmpeg_bin: str | None = None,
) -> str:
    """Build mastering-grade FFmpeg `aresample` filter with automatic libsoxr detection.

    Uses `soxr` (precision=28) when compiled into FFmpeg for transparent non-integer
    44.1->48 kHz conversion, falling back to high-tap `swr` otherwise. Applies TPDF
    dithering when targeting 16-bit PCM.
    """
    dither = ":dither_method=triangular_hp" if codec == "pcm_s16le" else ""
    if ffmpeg_supports_soxr(ffmpeg_bin):
        return f"aresample={target_sr}:resampler=soxr:precision=28{dither}"
    return f"aresample={target_sr}:filter_size=64:phase_shift=10:cutoff=0.98{dither}"
