"""Audit Elektron Tonverk Multi Player (.elmulti) instruments and active project references."""

from __future__ import annotations

import math
import re
import struct
import tomllib
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from ..wav_io import parse_wav_meta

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
    ref_match_mode: str = ""  # "exact" | "heuristic" | ""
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
    def total_ram_bytes(self) -> int:
        return sum(i.total_bytes for i in self.instruments)

    def top_ram_instruments(self, limit: int = 10) -> list[InstrumentAudit]:
        return sorted(self.instruments, key=lambda i: (-i.total_bytes, i.rel_dir.lower()))[:limit]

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
    meta = parse_wav_meta(path)
    if meta is None or meta.file_size < 44:
        return None
    return MultiWavInfo(
        audio_fmt=meta.audio_fmt,
        subfmt=meta.subfmt,
        channels=meta.channels,
        sample_rate=meta.sample_rate,
        bits_per_sample=meta.bits_per_sample,
        block_align=meta.block_align,
        data_offset=meta.data_offset,
        data_size=meta.data_size,
        total_frames=meta.total_frames,
        file_size=meta.file_size,
    )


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
) -> tuple[dict[str, list[str]], dict[str, str]]:
    """Scan User/Projects and User/Presets for references to Multi-sampled Instruments.

    Uses exact path/full-name matching first, falling back to dual-anchor (head+tail)
    matching for long compressed `.sst` names to avoid false locks between sibling
    instruments sharing a 12-char prefix (e.g. `DN AMBIENT 1` vs `DN AMBIENT 2`).

    Returns ({instrument_dir_name: [referencing rel paths]}, {instrument_dir_name: match_mode}).
    """
    refs: dict[str, list[str]] = {}
    modes: dict[str, str] = {}
    if not user_root.is_dir():
        return refs, modes

    probes: list[tuple[str, tuple[bytes, ...], tuple[tuple[bytes, bytes], ...]]] = []
    for name in instrument_names:
        nfc = unicodedata.normalize("NFC", name)
        nfd = unicodedata.normalize("NFD", name)
        exact_tokens: list[bytes] = []
        for form in dict.fromkeys((nfc, nfd)):
            exact_tokens.append(f"/{form}/".encode())
            exact_tokens.append(f"/{form}.elmulti".encode())
            exact_tokens.append(form.encode("utf-8"))
        # Dual-anchor fallback only for long names (>= 16 chars) split across LZ4/Snappy blocks
        dual_anchors: list[tuple[bytes, bytes]] = []
        if len(nfc) >= 16:
            for form in dict.fromkeys((nfc, nfd)):
                head = form[:12].encode("utf-8")
                tail = form[-8:].encode("utf-8")
                if head and tail and head != tail:
                    dual_anchors.append((head, tail))
        probes.append((name, tuple(exact_tokens), tuple(dual_anchors)))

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
            rel = p.relative_to(user_root).as_posix()
            for name, exact_tokens, dual_anchors in probes:
                if any(tok in data for tok in exact_tokens):
                    refs.setdefault(name, []).append(rel)
                    modes[name] = "exact"
                elif dual_anchors and any(h in data and t in data for h, t in dual_anchors):
                    refs.setdefault(name, []).append(rel)
                    modes.setdefault(name, "heuristic")
    return refs, modes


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
        raise FileNotFoundError(f"Multi-sampled Instruments directory not found: {multi_dir}")

    inst_dirs = _iter_instrument_dirs(multi_dir)
    all_names = [d.name for d in inst_dirs]
    ref_map, ref_modes = find_project_referenced_instruments(user_root, all_names)
    report.ref_locked_names = set(ref_map.keys())

    for d in inst_dirs:
        rel_dir = d.relative_to(multi_dir).as_posix()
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
        disk_nfc = {unicodedata.normalize("NFC", name) for name in disk_names}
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
            ref_match_mode=ref_modes.get(d.name, ""),
            has_non_ascii=(not d.name.isascii()),
            has_special_chars=bool(_SPECIAL_CHAR_RE.search(d.name)),
            is_large=(total_bytes > large_mb_threshold * 1024 * 1024),
        )
        if ia.has_non_ascii:
            ia.issues.append("Non-ASCII filename")
        if ia.has_special_chars:
            ia.issues.append("Risky symbol in filename (e.g. %)")
        if ia.is_large:
            ia.issues.append(f"Large RAM footprint ({total_bytes / (1024 * 1024):.1f} MB)")

        if ia.elmulti_path is None:
            ia.issues.append("Missing .elmulti file")
            report.instruments.append(ia)
            continue

        try:
            data = tomllib.loads(ia.elmulti_path.read_text(encoding="utf-8", errors="replace"))
        except Exception as exc:
            ia.issues.append(f"TOML parse error: {exc}")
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
                        # Check if file exists under a different Unicode normalization (NFC vs NFD)
                        # or case/unicode-insensitively on macOS
                        if unicodedata.normalize("NFC", sref) in disk_nfc or (d / sref).is_file():
                            ia.nfc_nfd_mismatch = True
                            if "macOS NFD vs Linux NFC link mismatch" not in ia.issues:
                                ia.issues.append("macOS NFD vs Linux NFC link mismatch")
                        else:
                            ia.issues.append(f"Missing WAV file: {sref}")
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
                ia.issues.append(f"Invalid WAV: {sref}")
                continue
            for _ts, te in zlist:
                if te is not None and te >= winfo.total_frames:
                    ia.issues.append(f"trim-end out of bounds ({te} >= {winfo.total_frames})")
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
            ia.issues.append(f"32-bit float peak clipping ({max_pk:.3f})")

        report.instruments.append(ia)

    return report
