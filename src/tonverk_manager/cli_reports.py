"""Modular CLI report printers and JSON serializers for Tonverk Sample Manager."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from .classifier import SampleClassifier
from .config import AppConfig
from .exporters import TonverkExporter
from .i18n import t, tr
from .models import PackingReport, SampleEntry
from .multisample import MultiAuditReport
from .validator import GhostCleanResult, ValidationReport
from .wavetables import AuditReport


def format_bytes(num_bytes: int) -> str:
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            return f"{value:.2f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024.0
    return f"{num_bytes} B"


def print_preview_report(
    cfg: AppConfig,
    entries: list[SampleEntry],
    classifier: SampleClassifier,
    report: PackingReport,
    *,
    show_files: bool = False,
    show_unclassified: bool = False,
    show_sample_toml: bool = False,
    lang: str = "en",
) -> None:
    total_scanned = len(entries)
    total_excluded = len(report.excluded_samples)
    total_unclassified = len(report.unclassified_samples)
    total_packed_samples = sum(k.sample_count for k in report.kits)
    full_kits = sum(1 for k in report.kits if not k.is_partial)
    partial_kits = sum(1 for k in report.kits if k.is_partial)
    skipped_rem_samples = sum(len(s) for _, _, s in report.skipped_remainders)

    print("=" * 72)
    print(t(lang, "cli_preview_title"))
    print("=" * 72)
    print(f"{tr(lang, 'Source dir    ', '來源目錄      ', 'ソースフォルダ ')}: {cfg.paths.source_root}")
    print(f"{tr(lang, 'Output dir    ', '輸出目錄      ', '出力フォルダ   ')}: {cfg.paths.output_dir}")
    print(
        f"{tr(lang, 'Path mode     ', '路徑模式      ', 'パス形式       ')}: {cfg.tonverk.path_mode}"
        + (f" (prefix='{cfg.tonverk.sample_path_prefix}')" if cfg.tonverk.path_mode == "prefix_override" else "")
    )
    layout_str = (
        tr(lang, "Grouped by genre", "依樂風分資料夾", "ジャンル別フォルダ")
        if cfg.tonverk.group_output_by_genre
        else tr(lang, "Flat output directory", "扁平輸出於輸出目錄", "フラット出力")
    )
    print(f"{tr(lang, 'Folder layout ', '目錄結構      ', 'フォルダ構造   ')}: {layout_str}")
    print(
        f"{tr(lang, 'Remainder     ', '餘數策略      ', '端数ポリシー   ')}: {cfg.packing.remainder_policy} "
        f"(min_partial={cfg.packing.min_samples_for_partial})"
    )
    print("-" * 72)
    print(f"{tr(lang, 'Scanned WAVs  ', '掃描音檔總數  ', 'スキャンWAV数  ')}: {total_scanned}")
    print(
        f"{tr(lang, 'Packed        ', '已納入打包    ', 'パック対象     ')}: {total_packed_samples} samples -> "
        f"{len(report.kits)} Drum Kits (full 8-slot: {full_kits}, partial: {partial_kits})"
    )
    print(
        f"{tr(lang, 'Loops isolated', '已隔離 Loop   ', '隔離ループ     ')}: {len(report.loop_samples)} "
        f"(filter_loops={cfg.audio.filter_loops})"
    )
    print(
        f"{tr(lang, 'Duplicates    ', '已去除重複    ', '重複除外       ')}: {len(report.duplicate_samples)} "
        f"(deduplicate={cfg.audio.deduplicate})"
    )
    print(
        f"{tr(lang, 'Skipped rem.  ', '餘數略過      ', 'スキップ端数   ')}: {skipped_rem_samples} "
        f"({len(report.skipped_remainders)} groups)"
    )
    print(f"{tr(lang, 'Unclassified  ', '非鼓類/未分類 ', '未分類         ')}: {total_unclassified}")
    print(f"{tr(lang, 'Excluded dirs ', '排除資料夾    ', '除外フォルダ   ')}: {total_excluded}")
    print("=" * 72)

    by_genre: dict[str, dict[str, list]] = defaultdict(lambda: defaultdict(list))
    for kit in report.kits:
        by_genre[kit.genre][kit.drum_type].append(kit)

    genre_folders = classifier.summarize_folder_genres(entries)

    for genre in sorted(by_genre.keys(), key=str.lower):
        folders = genre_folders.get(genre, [])
        drum_map = by_genre[genre]
        genre_kit_count = sum(len(ks) for ks in drum_map.values())
        genre_sample_count = sum(k.sample_count for ks in drum_map.values() for k in ks)
        print(f"\n■ {genre}  ({genre_sample_count} samples -> {genre_kit_count} kits)")
        if folders:
            print(f"  {tr(lang, 'Source folders', '來源資料夾')}: {', '.join(folders)}")
        for drum_type in sorted(drum_map.keys(), key=str.lower):
            kits = drum_map[drum_type]
            s_count = sum(k.sample_count for k in kits)
            kit_names = ", ".join(f"{k.name} [{k.sample_count}/8]" for k in kits)
            print(f"    - {drum_type:<8}: {s_count:>3} samples -> {len(kits)} kits | {kit_names}")
            if show_files:
                for k in kits:
                    print(f"        [{k.name}]")
                    for slot in k.slots:
                        meta_parts: list[str] = []
                        if slot.sample.effective_decay_sec is not None:
                            meta_parts.append(f"decay={slot.sample.effective_decay_sec * 1000:.0f}ms")
                        if slot.sample.brightness_hz is not None:
                            meta_parts.append(f"bright={slot.sample.brightness_hz:.0f}Hz")
                        meta_str = f"  [{', '.join(meta_parts)}]" if meta_parts else ""
                        print(
                            f"          pitch={slot.pitch} ({slot.key_center:.1f}) <- "
                            f"{slot.sample.rel_path}{meta_str}"
                        )

    if report.skipped_remainders:
        print(f"\n{tr(lang, 'Skipped Remainders:', '略過的未滿 8 格餘數 (Skipped Remainders):')}")
        for genre, drum_type, samples in report.skipped_remainders:
            print(f"  - {genre} / {drum_type}: {len(samples)} samples below threshold")

    if show_unclassified and report.unclassified_samples:
        print(
            f"\n{tr(lang, 'Unclassified samples', '未分類音檔抽樣')} "
            f"(total {len(report.unclassified_samples)}, showing first 40):"
        )
        for s in report.unclassified_samples[:40]:
            print(f"  - [{s.genre}] {s.rel_path}")

    if show_sample_toml and report.kits:
        exporter = TonverkExporter(cfg.tonverk)
        first_kit = report.kits[0]
        out_path = exporter.target_path(first_kit, cfg.paths.output_dir)
        print("\n" + "=" * 72)
        print(f"{tr(lang, 'Sample output preview', '範例輸出預覽')}: {out_path}")
        print("=" * 72)
        print(exporter.render(first_kit, out_path))


def validate_to_dict(target: str, report: ValidationReport) -> dict[str, Any]:
    return {
        "target_dir": target,
        "is_healthy": report.is_healthy,
        "scanned_eldrum_count": report.scanned_eldrum_count,
        "total_sample_links": report.total_sample_links,
        "broken_links": [
            {
                "eldrum_path": str(b.eldrum_path),
                "sample_ref": b.sample_ref,
                "resolved_path": str(b.resolved_path),
            }
            for b in report.broken_links
        ],
        "parse_errors": [{"path": str(p), "error": err} for p, err in report.parse_errors],
        "appledouble_files": [str(p) for p in report.appledouble_files],
    }


def print_validate_report(target: str, report: ValidationReport, *, lang: str = "en") -> None:
    print("=" * 72)
    print(f"{t(lang, 'cli_validate_title')} — {target}")
    print("=" * 72)
    print(f"{tr(lang, 'Scanned .eldrum files', '檢查 .eldrum 檔數 ', '検査 .eldrum 数    ') } : {report.scanned_eldrum_count}")
    print(f"{tr(lang, 'Total sample links   ', '總 sample 連結數  ', '総サンプルリンク数 ') } : {report.total_sample_links}")
    print(f"{tr(lang, 'Broken links         ', '斷鏈數量          ', 'リンク切れ数       ') } : {len(report.broken_links)}")
    print(f"{tr(lang, 'TOML parse errors    ', 'TOML 解析錯誤     ', 'TOML 解析エラー    ') } : {len(report.parse_errors)}")
    print(f"{tr(lang, 'macOS ._* ghost files', 'macOS ._* 幽靈檔  ', 'macOS ._* ゴミ数   ') } : {len(report.appledouble_files)}")
    if report.broken_links:
        print(f"\n{tr(lang, 'Broken links (first 30):', '斷鏈清單 (前 30 筆):')}")
        for b in report.broken_links[:30]:
            print(f"  - {b.eldrum_path.name} -> {b.sample_ref} (missing: {b.resolved_path})")
    if report.parse_errors:
        print(f"\n{tr(lang, 'Parse errors:', '解析錯誤:')}")
        for p, err in report.parse_errors:
            print(f"  - {p}: {err}")


def clean_sd_to_dict(result: GhostCleanResult, *, include_ds: bool, scope: str) -> dict[str, Any]:
    before = result.before
    return {
        "scope": scope,
        "root": str(result.root),
        "dry_run": result.dry_run,
        "include_ds_store": include_ds,
        "scanned_dirs": before.scanned_dirs,
        "scanned_files": before.scanned_files,
        "found": {
            "appledouble": len(before.appledouble_files),
            "ds_store": len(before.ds_store_files),
            "macosx_dirs": len(before.macosx_dirs),
            "logical_bytes": before.logical_bytes,
            "allocated_bytes": before.allocated_bytes,
            "by_top_folder": before.by_top_folder,
        },
        "removed": {
            "appledouble": result.removed_appledouble,
            "ds_store": result.removed_ds_store,
            "macosx_dirs": result.removed_macosx_dirs,
        },
        "remaining": {
            "appledouble": result.remaining_appledouble,
            "ds_store": result.remaining_ds_store,
            "macosx_dirs": result.remaining_macosx_dirs,
        },
        "verified_clean": result.verified_clean,
        "errors": [{"path": str(p), "error": e} for p, e in result.errors],
    }


def print_clean_sd_report(
    result: GhostCleanResult,
    *,
    scope_label: str,
    include_ds: bool,
    lang: str = "en",
) -> None:
    before = result.before
    print("=" * 72)
    print(
        f"{t(lang, 'cli_clean_title')} — {scope_label}"
        + (" [Dry-Run]" if result.dry_run else "")
    )
    print("=" * 72)
    print(f"{tr(lang, 'Target path     ', '目標路徑        ', '対象パス        ')}: {result.root}")
    print(
        f"{tr(lang, 'Scanned         ', '掃描範圍        ', 'スキャン範囲    ')}: "
        f"{before.scanned_dirs} dirs, {before.scanned_files} files"
    )
    print(f"{tr(lang, '._* ghost files ', '._* 幽靈檔      ', '._* ゴミファイル')}: {len(before.appledouble_files)}")
    if include_ds:
        print(f"{tr(lang, '.DS_Store       ', '.DS_Store       ', '.DS_Store       ')}: {len(before.ds_store_files)}")
    print(f"{tr(lang, '__MACOSX dirs   ', '__MACOSX 目錄   ', '__MACOSX フォルダ')}: {len(before.macosx_dirs)}")
    print(
        f"{tr(lang, 'Disk footprint  ', '估計佔用空間    ', '推定占有容量    ')}: "
        f"logical {format_bytes(before.logical_bytes)} / allocated {format_bytes(before.allocated_bytes)}"
    )

    if before.by_top_folder:
        print("-" * 72)
        print(tr(lang, "Top-level distribution (top 15):", "頂層分佈 (前 15 項):"))
        items = list(before.by_top_folder.items())
        for folder, cnt in items[:15]:
            print(f"  - {folder:<30}: {cnt:>6}")
        if len(items) > 15:
            print(f"  ... and {len(items) - 15} more directories")

    print("-" * 72)
    if result.dry_run:
        if before.is_clean:
            print(tr(lang, "✅ Clean: zero ghost files detected.", "✅ 檢查完成：無發現任何幽靈檔案。"))
        else:
            print(
                tr(
                    lang,
                    "[Dry-Run] No files deleted. Remove --dry-run to clean.",
                    "[Dry-Run] 未刪除任何檔案。移除 --dry-run 以正式執行清理。",
                )
            )
        return

    print(
        f"{tr(lang, 'Removed         ', '已清理          ')}: ._*={result.removed_appledouble}"
        + (f", .DS_Store={result.removed_ds_store}" if include_ds else "")
        + (f", __MACOSX={result.removed_macosx_dirs}" if result.removed_macosx_dirs else "")
    )
    if result.verified_clean:
        ds_status = ", .DS_Store=0" if include_ds else " (.DS_Store kept by flag)"
        print(
            tr(
                lang,
                f"✅ Verification  : 0 remaining (._*=0, __MACOSX=0{ds_status})",
                f"✅ 複驗結果      : 全區已歸零（剩餘 ._*=0, __MACOSX=0{ds_status}）",
            )
        )
    else:
        print(
            f"⚠️  Remaining     : ._*={result.remaining_appledouble}, "
            f".DS_Store={result.remaining_ds_store}, __MACOSX={result.remaining_macosx_dirs}"
        )
    if result.errors:
        print(f"⚠️  Errors ({len(result.errors)}, showing first 10):")
        for p, err in result.errors[:10]:
            print(f"  - {p}: {err}")


def wt_audit_to_dict(report: AuditReport) -> dict[str, Any]:
    return {
        "user_root": str(report.user_root),
        "wavetables_dir": str(report.wavetables_dir),
        "total_audio_scanned": report.total_audio_scanned,
        "total_valid_wavetables": report.total_valid_wavetables,
        "tier_counts": report.tier_counts,
        "unique_planned_count": len(report.unique_planned),
        "duplicates_skipped_count": len(report.duplicates_skipped),
        "invalid_count": len(report.invalid_samples),
        "ghost_files": {
            "ds_store": report.ds_store_count,
            "appledouble": report.appledouble_count,
        },
        "protected_rel_dirs": sorted(report.ref_audit.protected_rel_dirs),
        "legacy_dirs_to_cleanup": report.legacy_dirs_to_cleanup,
        "folder_distribution": report.folder_distribution(),
    }


def print_wt_audit_report(report: AuditReport, *, show_files: bool = False, lang: str = "en") -> None:
    print("=" * 72)
    print(
        tr(
            lang,
            "Tonverk Wavefinder Wavetable Audit & Taxonomy Preview",
            "Tonverk Wavefinder 波表掃描與分類預覽報告 (Wavetable Audit)",
        )
    )
    print("=" * 72)
    print(f"{tr(lang, 'User root       ', '掃描 User 根目錄 ')}: {report.user_root}")
    print(f"{tr(lang, 'Wavetables dir  ', '目標 Wavetables  ')}: {report.wavetables_dir}")
    print("-" * 72)
    print(f"{tr(lang, 'Audio scanned   ', '全域音檔總數     ')}: {report.total_audio_scanned}")
    for top, cnt in report.scanned_by_top_folder.items():
        v = report.valid_by_top_folder.get(top, 0)
        print(f"  - {top:<26}: scanned {cnt:>4} -> valid wavetables {v:>4}")
    print("-" * 72)
    print(f"{tr(lang, 'Valid wavetables', '合格波表總數     ')}: {report.total_valid_wavetables}")
    print(f"  Tier A (native <=64 frames)  : {report.tier_counts.get('native', 0)}")
    print(f"  Tier B (65..256f decimate)   : {report.tier_counts.get('decimate', 0)}")
    print(f"  Tier C (missing _wt512r)     : {report.tier_counts.get('missing_suffix', 0)}")
    print(f"{tr(lang, 'Unique planned  ', '預計輸出不重複   ')}: {len(report.unique_planned)}")
    print(f"{tr(lang, 'Duplicates skip ', '預計去除重複     ')}: {len(report.duplicates_skipped)}")
    print(
        f"{tr(lang, 'Ghost files     ', '待清理幽靈檔     ')}: "
        f".DS_Store={report.ds_store_count}, ._*={report.appledouble_count}"
    )
    print("-" * 72)
    print(tr(lang, "Project Ref-Lock Protection:", "專案引用保護稽核 (Ref-Lock):"))
    if report.ref_audit.protected_rel_dirs:
        for p in sorted(report.ref_audit.protected_rel_dirs):
            print(f"  [PROTECTED] {p}")
        for h in report.ref_audit.hits:
            print(f"      <- {h.source_file} (matched: {h.matched_token})")
    else:
        print(f"  ({tr(lang, 'No active project references found', '無發現既有專案引用')})")
    print(f"{tr(lang, 'Legacy dirs to clean', '預計清理舊目錄  ')}: {len(report.legacy_dirs_to_cleanup)}")
    for d in report.legacy_dirs_to_cleanup:
        print(f"  [CLEANUP] {d}")
    print("-" * 72)
    print(tr(lang, "Target Taxonomy Distribution:", "目標分類樹分佈:"))
    print("  - 00-User                             :   0 (reserved for OS 1.5 Recorder)")
    for folder, cnt in report.folder_distribution().items():
        print(f"  - {folder:<36}: {cnt:>3}")
    if report.duplicates_skipped:
        print(f"\n{tr(lang, 'Duplicates skipped:', '去除重複清單:')}")
        for d in report.duplicates_skipped:
            print(f"  - skip {d.info.rel_path}  ==  keep {d.duplicate_of}")
    if show_files:
        print(f"\n{tr(lang, 'Detailed mapping sample (first 40):', '詳細映射抽樣 (前 40 筆):')}")
        for item in report.unique_planned[:40]:
            print(
                f"  {item.info.rel_path} -> {item.dst_rel_path} "
                f"[{item.info.frame_count}f x {item.info.detected_frame_size}]"
            )


def multi_audit_to_dict(
    report: MultiAuditReport,
    *,
    clip_threshold: float,
    large_mb_threshold: float,
) -> dict[str, Any]:
    return {
        "user_root": str(report.user_root),
        "multi_dir": str(report.multi_dir),
        "total_instruments": len(report.instruments),
        "ref_locked_count": len(report.ref_locked_names),
        "nfc_nfd_broken_count": len(report.nfc_nfd_broken),
        "special_char_risk_count": len(report.special_char_risks),
        "clipped_count": len(report.clipped),
        "large_files_count": len(report.large_files),
        "clip_threshold": clip_threshold,
        "large_mb_threshold": large_mb_threshold,
        "total_ram_bytes": report.total_ram_bytes,
        "total_ram_mb": round(report.total_ram_bytes / (1024 * 1024), 2),
        "top_ram_instruments": [
            {
                "rel_dir": ia.rel_dir,
                "ram_mb": round(ia.total_bytes / (1024 * 1024), 2),
                "zones": ia.zone_count,
                "wav_count": len(ia.wav_paths),
                "ref_locked": ia.ref_locked,
            }
            for ia in report.top_ram_instruments(10)
        ],
        "flagged_instruments": [
            {
                "rel_dir": ia.rel_dir,
                "ref_locked": ia.ref_locked,
                "ref_match_mode": ia.ref_match_mode,
                "ram_mb": round(ia.total_bytes / (1024 * 1024), 2),
                "probe_peak": round(ia.probe_peak, 4),
                "issues": ia.issues,
            }
            for ia in report.instruments
            if ia.issues
        ],
    }


def print_multi_audit_report(
    report: MultiAuditReport,
    *,
    clip_threshold: float,
    large_mb_threshold: float,
    show_issues: bool = False,
    lang: str = "en",
) -> None:
    total_mb = report.total_ram_bytes / (1024 * 1024)
    print("=" * 72)
    print(
        f"{tr(lang, 'Multi Player (.elmulti) Health & RAM Audit', 'Multi Player (.elmulti) 健檢與 RAM 佔用報告')} "
        f"— {report.multi_dir}"
    )
    print("=" * 72)
    print(f"{tr(lang, 'Total instruments   ', '總樂器數           ')}: {len(report.instruments)}")
    print(f"{tr(lang, 'Ref-Locked (active) ', 'Ref-Lock 受專案引用')}: {len(report.ref_locked_names)}")
    print(f"{tr(lang, 'NFC/NFD broken links', 'NFC/NFD 編碼斷鏈   ')}: {len(report.nfc_nfd_broken)}")
    print(f"{tr(lang, 'Risky symbols (%)   ', '特殊符號風險       ')}: {len(report.special_char_risks)}")
    print(f"{tr(lang, f'32f clipped >{clip_threshold:.2f}  ', f'32f 峰值爆表 >{clip_threshold:.2f} ')}: {len(report.clipped)}")
    print(f"{tr(lang, f'Large RAM >{large_mb_threshold:.0f} MB   ', f'超大單檔 >{large_mb_threshold:.0f} MB   ')}: {len(report.large_files)}")
    print(f"{tr(lang, 'Total WAV footprint ', '總 Multisample 體積')}: {total_mb:.1f} MB (OS 1.5.2 RAM pressure check)")

    top_ram = [i for i in report.top_ram_instruments(10) if i.total_bytes > 0]
    if top_ram:
        print("-" * 72)
        print(tr(lang, "Heaviest Instruments by Estimated RAM Footprint (Top 10):", "最佔用 RAM 樂器排行 (Top 10):"))
        for ia in top_ram:
            mb = ia.total_bytes / (1024 * 1024)
            lock_tag = f" [REF-LOCK:{ia.ref_match_mode or 'exact'}]" if ia.ref_locked else ""
            print(f"  - {mb:>7.1f} MB | {ia.zone_count:>3} zones | {len(ia.wav_paths):>2} wav(s) | {ia.rel_dir}{lock_tag}")

    flagged = [i for i in report.instruments if i.issues]
    if flagged:
        limit = len(flagged) if show_issues else min(15, len(flagged))
        print("-" * 72)
        print(
            tr(
                lang,
                f"Flagged instruments ({len(flagged)}, showing {limit}; pass --show-issues for all):",
                f"發現問題樂器 ({len(flagged)} 組，顯示前 {limit} 組；加 --show-issues 顯示全部):",
            )
        )
        for ia in flagged[:limit]:
            lock_tag = " [REF-LOCK]" if ia.ref_locked else ""
            print(f"  - {ia.rel_dir}{lock_tag}: {'; '.join(ia.issues)}")
