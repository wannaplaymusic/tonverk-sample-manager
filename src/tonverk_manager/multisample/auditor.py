"""Audit Elektron Tonverk Multi Player (.elmulti) instruments and active project references."""

from __future__ import annotations

import math
import re
import struct
import tomllib
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

_ORGANIZED_MS_RE = re.compile(r"^[1-9]-")
_SPECIAL_CHAR_RE = re.compile(r"[*?!'\"&+#%@()\[\]:<>|/\\]")


@dataclass
class MultiWavInfo:
    audio_fmt: int
    subfmt: int | None
    channels: int
    sample_rate: int
    bits_per_sample: int
    block_align: int
    data_offset: int
    data_size: int
    total_frames: int
    file_size: int


@dataclass
class InstrumentAudit:
    dir_path: Path
    rel_dir: str
    name: str
    elmulti_path: Path | None
    wav_paths: list[Path] = field(default_factory=list)
    total_bytes: int = 0
    zone_count: int = 0
    max_velocity_layers: int = 1
    ref_locked: bool = False
    ref_projects: list[str] = field(default_factory=list)
    nfc_nfd_mismatch: bool = False
    has_non_ascii: bool = False
    has_special_chars: bool = False
    probe_peak: float = 0.0
    is_clipped: bool = False
    is_large: bool = False
    issues: list[str] = field(default_factory=list)


@dataclass
class MultiAuditReport:
    user_root: Path
    multi_dir: Path
    instruments: list[InstrumentAudit] = field(default_factory=list)
    ref_locked_names: set[str] = field(default_factory=set)

    @property
    def nfc_nfd_broken(self) -> list[InstrumentAudit]:
        return [i for i in self.instruments if i.nfc_nfd_mismatch]

    @property
    def special_char_risks(self) -> list[InstrumentAudit]:
        return [i for i in self.instruments if i.has_special_chars]

    @property
    def clipped(self) -> list[InstrumentAudit]:
        return [i for i in self.instruments if i.is_clipped]

    @property
    def large_files(self) -> list[InstrumentAudit]:
        return [i for i in self.instruments if i.is_large]


def parse_multi_wav_info(path: Path) -> MultiWavInfo | None:
    """Parse WAV header including WAVE_FORMAT_EXTENSIBLE (65534) subformat."""
    try:
        sz = path.stat().st_size
        if sz < 44:
            return None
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
            if ba <= 0 or data_sz <= 0:
                return None
            return MultiWavInfo(
                audio_fmt=afmt,
                subfmt=subfmt,
                channels=ch,
                sample_rate=sr,
                bits_per_sample=bps,
                block_align=ba,
                data_offset=data_off,
                data_size=data_sz,
                total_frames=data_sz // ba,
                file_size=sz,
            )
    except OSError:
        return None


def compute_true_float32_peak(path: Path, info: MultiWavInfo) -> float:
    """Stream the entire 32-bit float WAV data chunk (4 MB blocks) to compute exact global peak."""
    is_float32 = info.bits_per_sample == 32 and (
        info.audio_fmt == 3 or (info.audio_fmt == 65534 and info.subfmt == 3)
    )
    if not is_float32:
        return 0.0

    peak = 0.0
    chunk_bytes = 4 * 1024 * 1024  # 4 MB aligned to 4 bytes
    with path.open("rb") as f:
        f.seek(info.data_offset)
        remaining = info.data_size
        while remaining > 0:
            to_read = min(remaining, chunk_bytes)
            to_read -= to_read % 4
            if to_read <= 0:
                break
            raw = f.read(to_read)
            if not raw:
                break
            nvals = len(raw) // 4
            for v in struct.unpack(f"<{nvals}f", raw[: nvals * 4]):
                if math.isfinite(v):
                    av = abs(v)
                    if av > peak:
                        peak = av
            remaining -= len(raw)
    return peak


def _fast_probe_peak(path: Path, info: MultiWavInfo, zones: list[tuple[int | None, int | None]]) -> float:
    """Fast 5-zone peak probe for quick audit listing."""
    is_float32 = info.bits_per_sample == 32 and (
        info.audio_fmt == 3 or (info.audio_fmt == 65534 and info.subfmt == 3)
    )
    if not is_float32 or not zones:
        return 0.0

    sample_idxs = sorted({0, len(zones) // 4, len(zones) // 2, (3 * len(zones)) // 4, len(zones) - 1})
    peak = 0.0
    with path.open("rb") as f:
        for idx in sample_idxs:
            ts, te = zones[idx]
            ts_c = max(0, ts if ts is not None else 0)
            te_c = min(info.total_frames, te if te is not None else info.total_frames)
            zlen = te_c - ts_c
            if zlen <= 0:
                continue
            bf = min(256, zlen)
            for frac in (0.08, 0.35):
                pos = ts_c + min(zlen - bf, int(zlen * frac))
                f.seek(info.data_offset + pos * info.block_align)
                raw = f.read(bf * info.block_align)
                nvals = len(raw) // 4
                for v in struct.unpack(f"<{nvals}f", raw[: nvals * 4]):
                    if math.isfinite(v):
                        av = abs(v)
                        if av > peak:
                            peak = av
    return peak


def find_project_referenced_instruments(
    user_root: Path,
    instrument_names: list[str],
) -> dict[str, list[str]]:
    """Scan User/Projects and User/Presets for references to Multi-sampled Instruments.

    Returns {instrument_dir_name: [list of referencing project/preset rel paths]}.
    """
    refs: dict[str, list[str]] = {}
    if not user_root.is_dir():
        return refs

    for sub in ("Projects", "Presets"):
        sdir = user_root / sub
        if not sdir.is_dir():
            continue
        for p in sorted(sdir.rglob("*")):
            if not p.is_file() or p.name.startswith("._") or p.name == ".DS_Store":
                continue
            try:
                data = p.read_bytes()
            except OSError:
                continue
            if b"Multi-sampled" not in data and b".elmulti" not in data:
                continue
            rel = str(p.relative_to(user_root))
            for name in instrument_names:
                probe_nfc = unicodedata.normalize("NFC", name)[:12].encode("utf-8")
                probe_nfd = unicodedata.normalize("NFD", name)[:12].encode("utf-8")
                if probe_nfc in data or probe_nfd in data:
                    refs.setdefault(name, []).append(rel)
    return refs


def _iter_instrument_dirs(multi_dir: Path) -> list[Path]:
    """Find all instrument directories (each containing an .elmulti file)."""
    found: list[Path] = []
    seen: set[Path] = set()
    for em in sorted(multi_dir.rglob("*.elmulti")):
        if em.name.startswith("._"):
            continue
        parent = em.parent
        if parent not in seen:
            seen.add(parent)
            found.append(parent)
    return sorted(found, key=lambda p: str(p).lower())


def audit_multisamples(
    user_root: Path,
    multi_dir: Path,
    *,
    clip_threshold: float = 1.05,
    large_mb_threshold: float = 128.0,
    exact_peak: bool = False,
    check_peaks: bool = True,
) -> MultiAuditReport:
    """Run a comprehensive audit of all user Multi-sampled Instruments."""
    user_root = user_root.expanduser().resolve()
    multi_dir = multi_dir.expanduser().resolve()
    report = MultiAuditReport(user_root=user_root, multi_dir=multi_dir)

    if not multi_dir.is_dir():
        raise FileNotFoundError(f"找不到 Multi-sampled Instruments 目錄：{multi_dir}")

    inst_dirs = _iter_instrument_dirs(multi_dir)
    all_names = [d.name for d in inst_dirs]
    ref_map = find_project_referenced_instruments(user_root, all_names)
    report.ref_locked_names = set(ref_map.keys())

    for d in inst_dirs:
        rel_dir = str(d.relative_to(multi_dir))
        em_files = [
            f
            for f in sorted(d.iterdir())
            if f.is_file() and not f.name.startswith("._") and f.suffix.lower() == ".elmulti"
        ]
        wav_files = [
            f
            for f in sorted(d.iterdir())
            if f.is_file() and not f.name.startswith("._") and f.suffix.lower() == ".wav"
        ]
        disk_names = {f.name for f in d.iterdir() if f.is_file() and not f.name.startswith("._")}
        total_bytes = sum(f.stat().st_size for f in wav_files)

        ia = InstrumentAudit(
            dir_path=d,
            rel_dir=rel_dir,
            name=d.name,
            elmulti_path=em_files[0] if em_files else None,
            wav_paths=wav_files,
            total_bytes=total_bytes,
            ref_locked=(d.name in ref_map),
            ref_projects=ref_map.get(d.name, []),
            has_non_ascii=(not d.name.isascii()),
            has_special_chars=bool(_SPECIAL_CHAR_RE.search(d.name)),
            is_large=(total_bytes > large_mb_threshold * 1024 * 1024),
        )
        if ia.has_non_ascii:
            ia.issues.append("檔名含非 ASCII 字元")
        if ia.has_special_chars:
            ia.issues.append("檔名含特殊符號（如 %）")
        if ia.is_large:
            ia.issues.append(f"超大單檔 ({total_bytes / (1024 * 1024):.1f} MB)")

        if ia.elmulti_path is None:
            ia.issues.append("缺少 .elmulti 檔")
            report.instruments.append(ia)
            continue

        try:
            data = tomllib.loads(ia.elmulti_path.read_text(encoding="utf-8", errors="replace"))
        except Exception as exc:
            ia.issues.append(f"TOML 解析失敗: {exc}")
            report.instruments.append(ia)
            continue

        kzs = data.get("key-zones", [])
        ia.zone_count = len(kzs)
        zones_by_wav: dict[str, list[tuple[int | None, int | None]]] = {}

        for kz in kzs:
            vls = kz.get("velocity-layers", [])
            if len(vls) > ia.max_velocity_layers:
                ia.max_velocity_layers = len(vls)
            for vl in vls:
                for sl in vl.get("sample-slots", []):
                    sref = sl.get("sample")
                    if not isinstance(sref, str):
                        continue
                    if sref not in disk_names:
                        # Check if file exists case/unicode-insensitively on macOS
                        if (d / sref).is_file():
                            ia.nfc_nfd_mismatch = True
                            if "macOS NFD vs Linux NFC 編碼斷鏈" not in ia.issues:
                                ia.issues.append("macOS NFD vs Linux NFC 編碼斷鏈")
                        else:
                            ia.issues.append(f"找不到音檔: {sref}")
                    zones_by_wav.setdefault(sref, []).append(
                        (sl.get("trim-start"), sl.get("trim-end"))
                    )

        max_pk = 0.0
        for sref, zlist in zones_by_wav.items():
            wp = d / sref
            if not wp.is_file():
                continue
            winfo = parse_multi_wav_info(wp)
            if winfo is None:
                ia.issues.append(f"無效 WAV: {sref}")
                continue
            for ts, te in zlist:
                if te is not None and te >= winfo.total_frames:
                    ia.issues.append(f"trim-end 越界 ({te} >= {winfo.total_frames})")
                    break
            if check_peaks:
                pk = (
                    compute_true_float32_peak(wp, winfo)
                    if exact_peak
                    else _fast_probe_peak(wp, winfo, zlist)
                )
                if pk > max_pk:
                    max_pk = pk

        ia.probe_peak = max_pk
        if max_pk > clip_threshold:
            ia.is_clipped = True
            ia.issues.append(f"32-bit float 峰值爆表 ({max_pk:.3f})")

        report.instruments.append(ia)

    return report
