"""Safe end-to-end Wavefinder wavetable audit, backup, normalization, organization & rollback."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from ..validator import clean_appledouble_files
from .classifier import USER_CUSTOM_FOLDER, ClassificationDecision, classify_wavetable
from .ref_auditor import RefAuditResult, audit_wavetable_references
from .spec import (
    AUDIO_EXTS,
    DEFAULT_FRAME_SIZE,
    MAX_NATIVE_FRAMES,
    TARGET_SAMPLE_RATE,
    WavetableInfo,
    inspect_wavetable,
    normalize_wavetable,
)


@dataclass
class PlannedItem:
    info: WavetableInfo
    decision: ClassificationDecision
    dst_rel_path: str  # relative to wavetables_dir
    will_normalize: bool
    duplicate_of: str | None = None  # rel_path of canonical file if skipped as duplicate


@dataclass
class AuditReport:
    user_root: Path
    wavetables_dir: Path
    scanned_by_top_folder: dict[str, int] = field(default_factory=dict)
    valid_by_top_folder: dict[str, int] = field(default_factory=dict)
    tier_counts: dict[str, int] = field(default_factory=dict)
    total_audio_scanned: int = 0
    total_valid_wavetables: int = 0
    unique_planned: list[PlannedItem] = field(default_factory=list)
    duplicates_skipped: list[PlannedItem] = field(default_factory=list)
    invalid_samples: list[WavetableInfo] = field(default_factory=list)
    ref_audit: RefAuditResult = field(default_factory=RefAuditResult)
    legacy_dirs_to_cleanup: list[str] = field(default_factory=list)
    ds_store_count: int = 0
    appledouble_count: int = 0

    def folder_distribution(self) -> dict[str, int]:
        counts: Counter[str] = Counter()
        for item in self.unique_planned:
            counts[item.decision.target_folder] += 1
        return dict(sorted(counts.items()))


@dataclass
class OrganizeResult:
    dry_run: bool
    backup_dir: Path | None
    manifest_path: Path | None
    written_count: int
    normalized_count: int
    skipped_duplicates: int
    removed_legacy_files: int
    removed_ds_store: int
    protected_rel_dirs: list[str]
    clean_message: str
    total_src_bytes: int
    total_dst_bytes: int


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _is_already_organized_dir(name: str) -> bool:
    return bool(re.match(r"^\d{2}-", name))


def _resolve_unique_dst_rel_path(
    target_folder: str,
    clean_filename: str,
    used_lower: set[str],
) -> str:
    """Ensure case-insensitive uniqueness on exFAT/macOS without silent overwrites."""
    candidate = f"{target_folder}/{clean_filename}"
    if candidate.lower() not in used_lower:
        used_lower.add(candidate.lower())
        return candidate

    p = Path(clean_filename)
    stem = p.stem
    suffix = p.suffix
    # Keep _wt<N>[r] at the very end when disambiguating collisions
    wt_m = re.search(r"(_wt\d+r?)$", stem, re.IGNORECASE)
    wt_tail = wt_m.group(1) if wt_m else ""
    base_stem = stem[: -len(wt_tail)] if wt_tail else stem

    idx = 2
    while True:
        alt = f"{target_folder}/{base_stem} ({idx}){wt_tail}{suffix}"
        if alt.lower() not in used_lower:
            used_lower.add(alt.lower())
            return alt
        idx += 1


def audit_wavetables(
    user_root: Path,
    wavetables_dir: Path,
    *,
    normalize: bool = True,
    max_frames: int = MAX_NATIVE_FRAMES,
    include_raw_512: bool = True,
    extra_protected_dirs: tuple[str, ...] = (),
) -> AuditReport:
    """Scan `/Volumes/TONVERK/User`, filter valid Wavefinder wavetables, dedup & plan taxonomy."""
    user_root = user_root.expanduser().resolve()
    wavetables_dir = wavetables_dir.expanduser().resolve()
    report = AuditReport(user_root=user_root, wavetables_dir=wavetables_dir)

    if not user_root.is_dir():
        raise FileNotFoundError(f"找不到 User 根目錄：{user_root}")

    scanned_top: Counter[str] = Counter()
    valid_top: Counter[str] = Counter()
    tier_counts: Counter[str] = Counter()
    valid_infos: list[WavetableInfo] = []

    for root, dirs, files in os.walk(user_root):
        dirs.sort()
        root_path = Path(root)
        for fn in sorted(files):
            fp = root_path / fn
            if fn.startswith("._"):
                if wavetables_dir in fp.parents or fp.parent == wavetables_dir:
                    report.appledouble_count += 1
                continue
            if fn == ".DS_Store":
                if wavetables_dir in fp.parents or fp.parent == wavetables_dir:
                    report.ds_store_count += 1
                continue

            ext = fp.suffix.lower()
            if ext not in AUDIO_EXTS:
                continue

            rel_user = str(fp.relative_to(user_root))
            top = Path(rel_user).parts[0] if Path(rel_user).parts else "."
            scanned_top[top] += 1
            report.total_audio_scanned += 1

            # Determine path relative to wavetables_dir if inside it, else relative to user_root
            try:
                rel_wt = str(fp.relative_to(wavetables_dir))
                inside_wt = True
            except ValueError:
                rel_wt = rel_user
                inside_wt = False

            # Skip already-organized target folders if re-running audit on an organized library
            # unless user wants to audit only legacy/inbox folders; wait: we inspect everything
            # inside legacy folders and outside Wavetables!
            if inside_wt and Path(rel_wt).parts and _is_already_organized_dir(Path(rel_wt).parts[0]):
                # Already in organized 00-..10- folder; skip planning re-migration
                continue

            info = inspect_wavetable(fp, rel_wt, compute_hash=True)
            if info.is_valid_wavetable:
                valid_top[top] += 1
                tier_counts[info.tier] += 1
                valid_infos.append(info)
            else:
                report.invalid_samples.append(info)

    report.scanned_by_top_folder = dict(sorted(scanned_top.items()))
    report.valid_by_top_folder = dict(sorted(valid_top.items()))
    report.tier_counts = dict(sorted(tier_counts.items()))
    report.total_valid_wavetables = len(valid_infos)

    # Audit active project references before planning cleanup
    report.ref_audit = audit_wavetable_references(
        user_root, wavetables_dir, extra_protected_dirs=extra_protected_dirs
    )

    # Deduplicate by (pcm_sha256, detected_frame_size, is_raw_stepped)
    # so Raw (8x512) and Processed (256x2048) never collide, while exact duplicates collapse cleanly.
    seen_pcm: dict[tuple[str, int, bool], str] = {}
    used_dst_lower: set[str] = set()

    for info in sorted(valid_infos, key=lambda x: x.rel_path.lower()):
        if not include_raw_512 and info.is_raw_stepped and info.detected_frame_size == 512:
            continue

        decision = classify_wavetable(info)
        dedup_key = (
            info.pcm_sha256,
            info.detected_frame_size or DEFAULT_FRAME_SIZE,
            info.is_raw_stepped,
        )
        if dedup_key in seen_pcm:
            report.duplicates_skipped.append(
                PlannedItem(
                    info=info,
                    decision=decision,
                    dst_rel_path="",
                    will_normalize=False,
                    duplicate_of=seen_pcm[dedup_key],
                )
            )
            continue

        seen_pcm[dedup_key] = info.rel_path
        dst_rel = _resolve_unique_dst_rel_path(
            decision.target_folder,
            decision.clean_filename,
            used_dst_lower,
        )
        will_norm = normalize
        report.unique_planned.append(
            PlannedItem(
                info=info,
                decision=decision,
                dst_rel_path=dst_rel,
                will_normalize=will_norm,
            )
        )

    # Identify legacy directories eligible for cleanup (excluding protected ref-locked dirs)
    if wavetables_dir.is_dir():
        protected = report.ref_audit.protected_rel_dirs
        for child in sorted(wavetables_dir.iterdir()):
            if not child.is_dir() or child.name.startswith("."):
                continue
            if _is_already_organized_dir(child.name):
                continue
            # Check if whole top folder is protected
            if child.name in protected:
                continue
            # Check if any subfolder inside this top folder is protected
            sub_protected = [p for p in protected if p.startswith(f"{child.name}/")]
            if not sub_protected:
                report.legacy_dirs_to_cleanup.append(child.name)
            else:
                for sub in sorted(child.iterdir()):
                    if not sub.is_dir() or sub.name.startswith("."):
                        continue
                    rel_sub = f"{child.name}/{sub.name}"
                    if rel_sub not in protected:
                        report.legacy_dirs_to_cleanup.append(rel_sub)

    return report


def backup_wavetables_directory(wavetables_dir: Path, backup_dir: Path) -> tuple[int, dict[str, str]]:
    """Create a complete local cold backup of wavetables_dir (excluding ._* and .DS_Store).

    Returns (copied_file_count, {rel_path: sha256}).
    """
    backup_dir.mkdir(parents=True, exist_ok=True)
    hashes: dict[str, str] = {}
    copied = 0
    for root, dirs, files in os.walk(wavetables_dir):
        dirs.sort()
        root_path = Path(root)
        for fn in sorted(files):
            if fn.startswith("._") or fn == ".DS_Store":
                continue
            src = root_path / fn
            rel = str(src.relative_to(wavetables_dir))
            dst = backup_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            src_h = _file_sha256(src)
            dst_h = _file_sha256(dst)
            if src_h != dst_h:
                raise IOError(f"備份雜湊校驗失敗：{rel} ({src_h} != {dst_h})")
            hashes[rel] = src_h
            copied += 1
    return copied, hashes


def organize_wavetables(
    user_root: Path,
    wavetables_dir: Path,
    *,
    backup_root: Path,
    manifest_path: Path,
    dry_run: bool = True,
    normalize: bool = True,
    max_frames: int = MAX_NATIVE_FRAMES,
    target_sample_rate: int = TARGET_SAMPLE_RATE,
    include_raw_512: bool = True,
    cleanup_legacy: bool = True,
    clean_sd: bool = True,
    extra_protected_dirs: tuple[str, ...] = (),
) -> tuple[AuditReport, OrganizeResult]:
    """Run the full safe wavetable reorganization workflow."""
    report = audit_wavetables(
        user_root,
        wavetables_dir,
        normalize=normalize,
        max_frames=max_frames,
        include_raw_512=include_raw_512,
        extra_protected_dirs=extra_protected_dirs,
    )

    if dry_run:
        return report, OrganizeResult(
            dry_run=True,
            backup_dir=None,
            manifest_path=None,
            written_count=0,
            normalized_count=0,
            skipped_duplicates=len(report.duplicates_skipped),
            removed_legacy_files=0,
            removed_ds_store=0,
            protected_rel_dirs=sorted(report.ref_audit.protected_rel_dirs),
            clean_message="Dry-Run 模式（未執行任何磁碟寫入）",
            total_src_bytes=sum(i.info.file_size for i in report.unique_planned),
            total_dst_bytes=0,
        )

    # 1. Local cold backup BEFORE any modification to SD card
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = backup_root.expanduser().resolve() / f"wavetables_backup_{ts}"
    backup_count, backup_hashes = backup_wavetables_directory(wavetables_dir, backup_dir)

    # 2. Ensure 00-User reserved folder exists
    (wavetables_dir / USER_CUSTOM_FOLDER).mkdir(parents=True, exist_ok=True)

    # 3. Write normalized/copied wavetables into new numbered taxonomy folders
    written = 0
    normalized_cnt = 0
    total_src_bytes = 0
    total_dst_bytes = 0
    manifest_entries: list[dict[str, object]] = []

    for item in report.unique_planned:
        src = item.info.path
        dst = wavetables_dir / item.dst_rel_path
        dst.parent.mkdir(parents=True, exist_ok=True)
        total_src_bytes += item.info.file_size

        if item.will_normalize:
            nres = normalize_wavetable(
                src,
                dst,
                frame_size=item.info.detected_frame_size or DEFAULT_FRAME_SIZE,
                max_frames=max_frames,
                target_sample_rate=target_sample_rate,
                remove_dc_offset=True,
            )
            dst_sha = nres.dst_sha256
            dst_frames = nres.dst_frames
            normalized_cnt += 1
        else:
            shutil.copy2(src, dst)
            dst_sha = _file_sha256(dst)
            dst_frames = item.info.frame_count

        dst_size = dst.stat().st_size
        total_dst_bytes += dst_size
        written += 1

        manifest_entries.append(
            {
                "src_rel": item.info.rel_path,
                "dst_rel": item.dst_rel_path,
                "source_tag": item.decision.source_tag,
                "category": item.decision.target_folder,
                "reason": item.decision.reason,
                "tier": item.info.tier,
                "frame_size": item.info.detected_frame_size,
                "src_frames": item.info.frame_count,
                "dst_frames": dst_frames,
                "normalized": item.will_normalize,
                "src_pcm_sha256": item.info.pcm_sha256,
                "dst_file_sha256": dst_sha,
                "src_bytes": item.info.file_size,
                "dst_bytes": dst_size,
            }
        )

    # 4. Safe cleanup of unprotected legacy directories (keeping Ref-Locked paths intact!)
    removed_legacy_files = 0
    if cleanup_legacy:
        for rel_legacy in report.legacy_dirs_to_cleanup:
            target = wavetables_dir / rel_legacy
            if not target.exists():
                continue
            # Double-check protection safety invariant
            if rel_legacy in report.ref_audit.protected_rel_dirs:
                continue
            if any(p.startswith(f"{rel_legacy}/") for p in report.ref_audit.protected_rel_dirs):
                continue
            for p in target.rglob("*"):
                if p.is_file() and not p.name.startswith("._") and p.name != ".DS_Store":
                    removed_legacy_files += 1
            shutil.rmtree(target)

    # 5. Remove all .DS_Store files and clean macOS AppleDouble (._*) ghost files
    removed_ds = 0
    for ds in list(wavetables_dir.rglob(".DS_Store")):
        if ds.is_file():
            try:
                ds.unlink()
                removed_ds += 1
            except OSError:
                pass

    clean_msg = "略過 macOS 幽靈檔清理"
    if clean_sd:
        _ok, clean_msg = clean_appledouble_files(wavetables_dir)

    # 6. Persist migration manifest for full auditability & rollback
    manifest_out = manifest_path.expanduser().resolve()
    manifest_out.parent.mkdir(parents=True, exist_ok=True)
    manifest_payload = {
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "user_root": str(user_root),
        "wavetables_dir": str(wavetables_dir),
        "backup_dir": str(backup_dir),
        "backup_file_count": backup_count,
        "normalize": normalize,
        "max_frames": max_frames,
        "target_sample_rate": target_sample_rate,
        "protected_rel_dirs": sorted(report.ref_audit.protected_rel_dirs),
        "project_reference_hits": [
            {
                "source_file": h.source_file,
                "matched_token": h.matched_token,
                "protected_rel_dir": h.protected_rel_dir,
            }
            for h in report.ref_audit.hits
        ],
        "legacy_dirs_cleaned": report.legacy_dirs_to_cleanup if cleanup_legacy else [],
        "duplicates_skipped": [
            {
                "skipped_rel": d.info.rel_path,
                "canonical_rel": d.duplicate_of,
                "pcm_sha256": d.info.pcm_sha256,
            }
            for d in report.duplicates_skipped
        ],
        "summary": {
            "written_count": written,
            "normalized_count": normalized_cnt,
            "skipped_duplicates": len(report.duplicates_skipped),
            "removed_legacy_files": removed_legacy_files,
            "removed_ds_store": removed_ds,
            "total_src_bytes": total_src_bytes,
            "total_dst_bytes": total_dst_bytes,
        },
        "files": manifest_entries,
        "backup_hashes": backup_hashes,
    }
    manifest_out.write_text(
        json.dumps(manifest_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    return report, OrganizeResult(
        dry_run=False,
        backup_dir=backup_dir,
        manifest_path=manifest_out,
        written_count=written,
        normalized_count=normalized_cnt,
        skipped_duplicates=len(report.duplicates_skipped),
        removed_legacy_files=removed_legacy_files,
        removed_ds_store=removed_ds,
        protected_rel_dirs=sorted(report.ref_audit.protected_rel_dirs),
        clean_message=clean_msg,
        total_src_bytes=total_src_bytes,
        total_dst_bytes=total_dst_bytes,
    )


def rollback_wavetables(manifest_path: Path, *, dry_run: bool = False) -> tuple[int, int]:
    """Restore wavetables_dir back to the pre-migration backup recorded in manifest_path.

    Returns (removed_organized_files, restored_backup_files).
    """
    mpath = manifest_path.expanduser().resolve()
    if not mpath.is_file():
        raise FileNotFoundError(f"找不到遷移清單檔：{mpath}")

    data = json.loads(mpath.read_text(encoding="utf-8"))
    wavetables_dir = Path(data["wavetables_dir"])
    backup_dir = Path(data["backup_dir"])
    if not backup_dir.is_dir():
        raise FileNotFoundError(f"找不到備份目錄：{backup_dir}")

    organized_files = [entry["dst_rel"] for entry in data.get("files", [])]
    backup_files = [
        str(p.relative_to(backup_dir))
        for p in sorted(backup_dir.rglob("*"))
        if p.is_file() and not p.name.startswith("._") and p.name != ".DS_Store"
    ]

    if dry_run:
        return len(organized_files), len(backup_files)

    # Remove organized numbered folders
    removed = 0
    for rel in organized_files:
        fp = wavetables_dir / rel
        if fp.is_file():
            fp.unlink()
            removed += 1
    if wavetables_dir.is_dir():
        for child in list(wavetables_dir.iterdir()):
            if child.is_dir() and _is_already_organized_dir(child.name):
                shutil.rmtree(child)

    # Restore backup files
    restored = 0
    for rel in backup_files:
        src = backup_dir / rel
        dst = wavetables_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        restored += 1

    clean_appledouble_files(wavetables_dir)
    return removed, restored
