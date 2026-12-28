"""Phase 1 (safe ASCII & lossless -1.0 dBFS peak repair) and Phase 2 (Ref-Lock safe organization)."""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import struct
import tomllib
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from ..exporters.tonverk import _format_toml_string
from ..validator import clean_appledouble_files
from ..wav_io import atomic_write_text, safe_replace
from .auditor import (
    InstrumentAudit,
    MultiAuditReport,
    audit_multisamples,
    compute_true_float32_peak,
    parse_multi_wav_info,
)
from .classifier import classify_multisample, sanitize_ascii_instrument_name

TARGET_PEAK_LINEAR: float = 10.0 ** (-1.0 / 20.0)  # -1.0 dBFS (~0.8912509)


@dataclass
class FixSummary:
    dry_run: bool
    backup_dir: Path | None
    manifest_path: Path | None
    renamed_count: int = 0
    peak_fixed_count: int = 0
    skipped_ref_locked_clip: list[str] = field(default_factory=list)
    clean_message: str = ""


@dataclass
class OrganizeSummary:
    dry_run: bool
    manifest_path: Path | None
    moved_count: int = 0
    ref_locked_kept: list[str] = field(default_factory=list)
    folder_counts: dict[str, int] = field(default_factory=dict)
    clean_message: str = ""


def _backup_instrument_dir(inst_dir: Path, backup_root_dir: Path) -> None:
    dst = backup_root_dir / inst_dir.name
    dst.mkdir(parents=True, exist_ok=True)
    for f in sorted(inst_dir.iterdir()):
        if not f.is_file() or f.name.startswith("._") or f.name == ".DS_Store":
            continue
        shutil.copy2(f, dst / f.name)


def _safe_rename_path(old_path: Path, desired_path: Path) -> Path:
    """Safely rename a file or directory on case-insensitive / NFD-normalizing filesystems.

    Distinguishes same-inode case/Unicode collisions (using a two-step temporary rename)
    from genuine collisions with a distinct existing path (allocating a unique sibling name).
    """
    if old_path == desired_path:
        return old_path

    target = desired_path
    if target.exists():
        try:
            is_same = os.path.samefile(old_path, target)
        except OSError:
            is_same = False

        if is_same:
            tmp_path = old_path.parent / f".__tmp_rename_{os.getpid()}_{target.name}"
            idx = 2
            while tmp_path.exists():
                tmp_path = old_path.parent / f".__tmp_rename_{os.getpid()}_{idx}_{target.name}"
                idx += 1
            old_path.rename(tmp_path)
            tmp_path.rename(target)
            return target

        # Genuine collision with a different file or directory: allocate unique sibling name
        if old_path.is_dir():
            stem, suffix = target.name, ""
        else:
            stem, suffix = target.stem, target.suffix
        idx = 2
        while True:
            cand = target.parent / f"{stem} ({idx}){suffix}"
            if not cand.exists():
                target = cand
                break
            idx += 1

    old_path.rename(target)
    return target


def _rewrite_elmulti_references(
    elmulti_path: Path,
    *,
    new_name: str,
    new_wav_filename: str | None = None,
    wav_renames: dict[str, str] | None = None,
) -> None:
    """Update `name = '...'` and `sample = '...'` inside `.elmulti` atomically.

    Supports both single-WAV (`new_wav_filename`) and multi-WAV (`wav_renames` mapping
    old WAV filenames to new ASCII filenames) without clobbering multi-zone mappings.
    """
    text = elmulti_path.read_text(encoding="utf-8")
    toml_name = _format_toml_string(new_name)
    text = re.sub(
        r"^name\s*=\s*(['\"]).*?\1",
        lambda _m: f"name = {toml_name}",
        text,
        count=1,
        flags=re.MULTILINE,
    )

    if wav_renames is not None:
        lookup: dict[str, str] = {}
        for old_fn, new_fn in wav_renames.items():
            for key in (
                old_fn,
                unicodedata.normalize("NFC", old_fn),
                unicodedata.normalize("NFD", old_fn),
                unicodedata.normalize("NFC", old_fn).lower(),
            ):
                lookup[key] = new_fn

        def _replace_sample(match: re.Match[str]) -> str:
            raw_line = match.group(0)
            try:
                parsed = tomllib.loads(raw_line)
                cur_ref = parsed.get("sample")
            except Exception:
                return raw_line
            if not isinstance(cur_ref, str):
                return raw_line
            # Preserve any relative subfolder prefix if present
            if "/" in cur_ref:
                prefix, base = cur_ref.rsplit("/", 1)
            else:
                prefix, base = "", cur_ref
            mapped = (
                lookup.get(base)
                or lookup.get(unicodedata.normalize("NFC", base))
                or lookup.get(unicodedata.normalize("NFD", base))
                or lookup.get(unicodedata.normalize("NFC", base).lower())
            )
            if not mapped:
                return raw_line
            new_ref = f"{prefix}/{mapped}" if prefix else mapped
            return f"sample = {_format_toml_string(new_ref)}"

        text = re.sub(
            r"^sample\s*=\s*(?:'[^']*'|\"(?:\\.|[^\"])*\")",
            _replace_sample,
            text,
            flags=re.MULTILINE,
        )
    elif new_wav_filename is not None:
        toml_wav = _format_toml_string(new_wav_filename)
        text = re.sub(
            r"^sample\s*=\s*(['\"]).*?\1",
            lambda _m: f"sample = {toml_wav}",
            text,
            flags=re.MULTILINE,
        )

    atomic_write_text(elmulti_path, text, encoding="utf-8")


def _rescale_float32_wav_inplace(
    wav_path: Path,
    *,
    target_peak: float = TARGET_PEAK_LINEAR,
    clip_threshold: float = 1.05,
) -> tuple[bool, float, float]:
    """Losslessly rescale a 32-bit IEEE float WAV to target_peak WITHOUT changing sample count or header.

    Returns (modified, peak_before, peak_after).
    """
    info = parse_multi_wav_info(wav_path)
    if info is None:
        return False, 0.0, 0.0
    is_float32 = info.bits_per_sample == 32 and (
        info.audio_fmt == 3 or (info.audio_fmt == 65534 and info.subfmt == 3)
    )
    if not is_float32:
        return False, 0.0, 0.0

    true_peak = compute_true_float32_peak(wav_path, info)
    if true_peak <= clip_threshold or true_peak <= 0.0:
        return False, true_peak, true_peak

    scale = target_peak / true_peak
    tmp_path = wav_path.with_suffix(".wav.tmp_norm")
    chunk_bytes = 4 * 1024 * 1024  # 4 MB
    new_peak = 0.0

    try:
        with wav_path.open("rb") as src, tmp_path.open("wb") as dst:
            # Copy exact header bytes before data payload verbatim
            header_bytes = src.read(info.data_offset)
            dst.write(header_bytes)

            remaining = info.data_size
            while remaining > 0:
                to_read = min(remaining, chunk_bytes)
                to_read -= to_read % 4
                if to_read <= 0:
                    break
                raw = src.read(to_read)
                if not raw:
                    break
                nvals = len(raw) // 4
                vals = struct.unpack(f"<{nvals}f", raw[: nvals * 4])
                scaled = []
                for v in vals:
                    if not math.isfinite(v):
                        sv = 0.0
                    else:
                        sv = v * scale
                        av = abs(sv)
                        if av > new_peak:
                            new_peak = av
                    scaled.append(sv)
                dst.write(struct.pack(f"<{nvals}f", *scaled))
                remaining -= len(raw)

            # Copy any trailing chunks after data payload verbatim
            while True:
                tail = src.read(chunk_bytes)
                if not tail:
                    break
                dst.write(tail)
            dst.flush()
            try:
                os.fsync(dst.fileno())
            except OSError:
                pass

        # Verify exact byte size preserved (proves zero sample count / trim offset drift!)
        if tmp_path.stat().st_size != wav_path.stat().st_size:
            raise OSError(
                f"檔案大小不一致 ({tmp_path.stat().st_size} != {wav_path.stat().st_size})，中止替換：{wav_path}"
            )
        safe_replace(tmp_path, wav_path)
        return True, true_peak, new_peak
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise


def fix_multisamples(
    user_root: Path,
    multi_dir: Path,
    *,
    backup_root: Path,
    manifest_path: Path,
    dry_run: bool = True,
    fix_ascii: bool = True,
    fix_clipping: bool = True,
    skip_ref_locked_clip: bool = True,
    clip_threshold: float = 1.05,
    clean_sd: bool = True,
) -> tuple[MultiAuditReport, FixSummary]:
    """Phase 1: Backup and repair NFC/NFD broken names, special chars, and non-Ref-Lock clipped peaks."""
    report = audit_multisamples(user_root, multi_dir, clip_threshold=clip_threshold)

    rename_targets: list[tuple[InstrumentAudit, str]] = []
    clip_targets: list[InstrumentAudit] = []
    skipped_ref_clip: list[str] = []

    for ia in report.instruments:
        if fix_ascii and (ia.nfc_nfd_mismatch or ia.has_non_ascii or ia.has_special_chars):
            if ia.ref_locked:
                # Never rename a Ref-Locked instrument in Phase 1
                continue
            new_name = sanitize_ascii_instrument_name(ia.name)
            if new_name and new_name != ia.name:
                rename_targets.append((ia, new_name))

        if fix_clipping and ia.is_clipped:
            if skip_ref_locked_clip and ia.ref_locked:
                skipped_ref_clip.append(ia.name)
            else:
                clip_targets.append(ia)

    if dry_run:
        return report, FixSummary(
            dry_run=True,
            backup_dir=None,
            manifest_path=None,
            renamed_count=len(rename_targets),
            peak_fixed_count=len(clip_targets),
            skipped_ref_locked_clip=sorted(skipped_ref_clip),
            clean_message="Dry-Run 模式（未修改任何檔案）",
        )

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = backup_root.expanduser().resolve() / f"multisample_fix_{ts}"
    to_backup_dirs: dict[Path, InstrumentAudit] = {}
    for ia, _ in rename_targets:
        to_backup_dirs[ia.dir_path] = ia
    for ia in clip_targets:
        to_backup_dirs[ia.dir_path] = ia

    for p in sorted(to_backup_dirs.keys()):
        _backup_instrument_dir(p, backup_dir)

    rename_log: list[dict[str, str]] = []
    renamed_dir_map: dict[Path, Path] = {}

    for ia, new_name in rename_targets:
        old_dir = ia.dir_path
        # 1. Rename WAV file(s) safely (supports both single-WAV Auto-Sampler & multi-WAV elmconv/SFZ!)
        wav_renames: dict[str, str] = {}
        if len(ia.wav_paths) == 1:
            old_wav = ia.wav_paths[0]
            desired_wav = old_dir / f"{new_name}.wav"
            final_wav = _safe_rename_path(old_wav, desired_wav)
            wav_renames[old_wav.name] = final_wav.name
        else:
            for old_wav in ia.wav_paths:
                clean_wav_stem = sanitize_ascii_instrument_name(old_wav.stem)
                desired_wav = old_dir / f"{clean_wav_stem}{old_wav.suffix.lower()}"
                final_wav = _safe_rename_path(old_wav, desired_wav)
                wav_renames[old_wav.name] = final_wav.name

        # 2. Rewrite & rename .elmulti atomically using exact per-WAV mapping
        if ia.elmulti_path is not None:
            _rewrite_elmulti_references(
                ia.elmulti_path,
                new_name=new_name,
                wav_renames=wav_renames,
            )
            desired_em = old_dir / f"{new_name}.elmulti"
            _safe_rename_path(ia.elmulti_path, desired_em)

        # 3. Rename directory safely (handles both NFD/case collision and distinct sibling collision)
        desired_dir = old_dir.parent / new_name
        final_dir = _safe_rename_path(old_dir, desired_dir)
        renamed_dir_map[old_dir] = final_dir
        rename_log.append({"old_name": ia.name, "new_name": final_dir.name})

    peak_log: list[dict[str, object]] = []
    for ia in clip_targets:
        cur_dir = renamed_dir_map.get(ia.dir_path, ia.dir_path)
        wavs = [
            f
            for f in sorted(cur_dir.iterdir())
            if f.is_file() and not f.name.startswith("._") and f.suffix.lower() == ".wav"
        ]
        for wp in wavs:
            modified, pk_before, pk_after = _rescale_float32_wav_inplace(
                wp,
                target_peak=TARGET_PEAK_LINEAR,
                clip_threshold=clip_threshold,
            )
            if modified:
                peak_log.append(
                    {
                        "instrument": cur_dir.name,
                        "wav": wp.name,
                        "peak_before": round(pk_before, 4),
                        "peak_after": round(pk_after, 4),
                    }
                )

    clean_msg = "Skipped macOS ghost-file cleanup"
    if clean_sd:
        _ok, clean_msg = clean_appledouble_files(multi_dir)

    mpath = manifest_path.expanduser().resolve()
    atomic_write_text(
        mpath,
        json.dumps(
            {
                "created_at": datetime.now().isoformat(timespec="seconds"),
                "multi_dir": str(multi_dir),
                "backup_dir": str(backup_dir),
                "renamed": rename_log,
                "peak_fixed": peak_log,
                "skipped_ref_locked_clip": sorted(skipped_ref_clip),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    return report, FixSummary(
        dry_run=False,
        backup_dir=backup_dir,
        manifest_path=mpath,
        renamed_count=len(rename_log),
        peak_fixed_count=len(peak_log),
        skipped_ref_locked_clip=sorted(skipped_ref_clip),
        clean_message=clean_msg,
    )


def organize_multisamples(
    user_root: Path,
    multi_dir: Path,
    *,
    manifest_path: Path,
    dry_run: bool = True,
    clean_sd: bool = True,
) -> tuple[MultiAuditReport, OrganizeSummary]:
    """Phase 2: Organize non-Ref-Lock instruments into Scheme A taxonomy, keeping Ref-Locked in place."""
    report = audit_multisamples(user_root, multi_dir, check_peaks=False)
    moves: list[tuple[InstrumentAudit, str, str]] = []
    ref_kept: list[str] = []
    folder_counts: dict[str, int] = {}

    for ia in report.instruments:
        # Only process instruments currently sitting flat at top-level of multi_dir
        if ia.dir_path.parent != multi_dir.expanduser().resolve():
            # Already organized; count it for display
            parent_rel = str(ia.dir_path.parent.relative_to(multi_dir.expanduser().resolve()))
            folder_counts[parent_rel] = folder_counts.get(parent_rel, 0) + 1
            continue

        if ia.ref_locked:
            ref_kept.append(ia.name)
            continue

        dec = classify_multisample(ia.name)
        moves.append((ia, dec.target_parent, dec.reason))
        folder_counts[dec.target_parent] = folder_counts.get(dec.target_parent, 0) + 1

    if dry_run:
        return report, OrganizeSummary(
            dry_run=True,
            manifest_path=None,
            moved_count=len(moves),
            ref_locked_kept=sorted(ref_kept),
            folder_counts=dict(sorted(folder_counts.items())),
            clean_message="Dry-Run 模式（未搬移任何目錄）",
        )

    move_log: list[dict[str, str]] = []
    root_res = multi_dir.expanduser().resolve()
    for ia, target_parent, reason in moves:
        dst_parent = root_res / target_parent
        dst_parent.mkdir(parents=True, exist_ok=True)
        dst_dir = dst_parent / ia.dir_path.name
        if dst_dir.exists():
            raise FileExistsError(f"目標目錄已存在，中止搬移：{dst_dir}")
        shutil.move(str(ia.dir_path), str(dst_dir))
        move_log.append(
            {
                "instrument": ia.dir_path.name,
                "src_rel": ia.rel_dir,
                "dst_rel": str(dst_dir.relative_to(root_res)),
                "reason": reason,
            }
        )

    clean_msg = "Skipped macOS ghost-file cleanup"
    if clean_sd:
        _ok, clean_msg = clean_appledouble_files(root_res)

    mpath = manifest_path.expanduser().resolve()
    atomic_write_text(
        mpath,
        json.dumps(
            {
                "created_at": datetime.now().isoformat(timespec="seconds"),
                "multi_dir": str(root_res),
                "ref_locked_kept": sorted(ref_kept),
                "moved_count": len(move_log),
                "moves": move_log,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    return report, OrganizeSummary(
        dry_run=False,
        manifest_path=mpath,
        moved_count=len(move_log),
        ref_locked_kept=sorted(ref_kept),
        folder_counts=dict(sorted(folder_counts.items())),
        clean_message=clean_msg,
    )


def rollback_multisample_moves(manifest_path: Path, *, dry_run: bool = False) -> int:
    """Move organized Multi-sampled Instruments back to their original top-level paths."""
    mpath = manifest_path.expanduser().resolve()
    if not mpath.is_file():
        raise FileNotFoundError(f"找不到遷移清單：{mpath}")
    data = json.loads(mpath.read_text(encoding="utf-8"))
    multi_dir = Path(data["multi_dir"])
    moves = data.get("moves", [])
    if dry_run:
        return len(moves)

    restored = 0
    for m in moves:
        dst = multi_dir / m["dst_rel"]
        src = multi_dir / m["src_rel"]
        if dst.is_dir() and not src.exists():
            src.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(dst), str(src))
            restored += 1
    # Prune empty organized folders
    for top in ("1-Digitone", "2-MiniFreak", "3-Syntakt", "4-Instruments", "4-Custom-Auto"):
        tp = multi_dir / top
        if tp.is_dir():
            for sub in sorted(tp.rglob("*"), reverse=True):
                if sub.is_dir() and not any(sub.iterdir()):
                    sub.rmdir()
            if not any(tp.iterdir()):
                tp.rmdir()
    clean_appledouble_files(multi_dir)
    return restored
