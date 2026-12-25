"""Command-line interface for Tonverk Sample Manager."""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path

from . import __version__
from .classifier import SampleClassifier
from .config import AppConfig, load_config
from .exporters import TonverkExporter
from .grainer import curate_grainer_library
from .models import PackingReport, SampleEntry
from .multisample import (
    audit_multisamples,
    fix_multisamples,
    organize_multisamples,
    rollback_multisample_moves,
)
from .onboarding import (
    create_demo_sandbox,
    detect_tonverk_sd_card,
    run_doctor,
    run_init,
)
from .packer import DrumKitPacker
from .scanner import SampleScanner, save_catalog
from .singles import curate_single_player_library
from .validator import (
    clean_appledouble_files,
    clean_sd_ghost_files,
    eject_volume,
    validate_eldrum_directory,
)
from .wavetables import (
    AuditReport,
    audit_wavetables,
    organize_wavetables,
    rollback_wavetables,
)


def _default_config_path() -> Path:
    cwd_cfg = Path.cwd() / "config.toml"
    if cwd_cfg.is_file():
        return cwd_cfg
    repo_cfg = Path(__file__).resolve().parents[2] / "config.toml"
    return repo_cfg


def _apply_cli_overrides(cfg: AppConfig, args: argparse.Namespace) -> AppConfig:
    if getattr(args, "source", None):
        cfg.paths.source_root = Path(args.source).expanduser().resolve()
    if getattr(args, "output", None):
        cfg.paths.output_dir = Path(args.output).expanduser().resolve()
    if getattr(args, "remainder", None):
        cfg.packing.remainder_policy = args.remainder
    if getattr(args, "min_partial", None) is not None:
        cfg.packing.min_samples_for_partial = args.min_partial
    if getattr(args, "path_mode", None):
        cfg.tonverk.path_mode = args.path_mode
    if getattr(args, "prefix", None) is not None:
        cfg.tonverk.sample_path_prefix = args.prefix
    if getattr(args, "group_by_genre", False):
        cfg.tonverk.group_output_by_genre = True
    if getattr(args, "flat", False):
        cfg.tonverk.group_output_by_genre = False
    if getattr(args, "no_loop_filter", False):
        cfg.audio.filter_loops = False
    if getattr(args, "no_dedup", False):
        cfg.audio.deduplicate = False
    if getattr(args, "overwrite", None):
        cfg.tonverk.overwrite_policy = args.overwrite
    if getattr(args, "no_dot_clean", False):
        cfg.tonverk.clean_appledouble = False
    return cfg


def _run_pipeline(
    cfg: AppConfig,
    genre_filter: list[str] | None = None,
    *,
    include_size: bool = False,
) -> tuple[list[SampleEntry], SampleClassifier, PackingReport]:
    scanner = SampleScanner(cfg.scan)
    entries = scanner.scan(
        cfg.paths.source_root,
        exclude_top_folders=cfg.genre.exclude_folders,
        include_size=include_size,
    )

    classifier = SampleClassifier(cfg.genre, cfg.drum_classification, cfg.audio)
    if genre_filter:
        wanted = {g.lower() for g in genre_filter}
        # Pre-filter by genre before WAV header I/O for fast targeted preview/build
        filtered: list[SampleEntry] = []
        for e in entries:
            if not classifier.genre_classifier.is_excluded(e.top_folder):
                g = classifier.genre_classifier.extract_genre_for_entry(e)
                if g.lower() in wanted:
                    filtered.append(e)
        classifier.classify_all(filtered, analyze_audio=True)
    else:
        classifier.classify_all(entries, analyze_audio=True)
        filtered = entries

    packer = DrumKitPacker(
        cfg.packing,
        cfg.tonverk.slots,
        deduplicate=cfg.audio.deduplicate,
    )
    report = packer.pack(filtered)
    return entries, classifier, report


def _print_preview_report(
    cfg: AppConfig,
    entries: list[SampleEntry],
    classifier: SampleClassifier,
    report: PackingReport,
    *,
    show_files: bool = False,
    show_unclassified: bool = False,
    show_sample_toml: bool = False,
) -> None:
    total_scanned = len(entries)
    total_excluded = len(report.excluded_samples)
    total_unclassified = len(report.unclassified_samples)
    total_packed_samples = sum(k.sample_count for k in report.kits)
    full_kits = sum(1 for k in report.kits if not k.is_partial)
    partial_kits = sum(1 for k in report.kits if k.is_partial)
    skipped_rem_samples = sum(len(s) for _, _, s in report.skipped_remainders)

    print("=" * 72)
    print("Tonverk Sample Manager — Dry-Run 預覽報告")
    print("=" * 72)
    print(f"來源目錄      : {cfg.paths.source_root}")
    print(f"輸出目錄      : {cfg.paths.output_dir}")
    print(f"路徑模式      : {cfg.tonverk.path_mode}"
          + (f" (prefix='{cfg.tonverk.sample_path_prefix}')" if cfg.tonverk.path_mode == "prefix_override" else ""))
    print(f"目錄結構      : {'依樂風分資料夾' if cfg.tonverk.group_output_by_genre else '扁平輸出於輸出目錄'}")
    print(f"餘數策略      : {cfg.packing.remainder_policy} (min_partial={cfg.packing.min_samples_for_partial})")
    print("-" * 72)
    print(f"掃描音檔總數  : {total_scanned}")
    print(f"已納入打包    : {total_packed_samples} 個音檔 -> {len(report.kits)} 個 Drum Kits (完整 8 格: {full_kits}, 未滿 8 格: {partial_kits})")
    print(f"已隔離 Loop   : {len(report.loop_samples)} 個音檔 (filter_loops={cfg.audio.filter_loops})")
    print(f"已去除重複    : {len(report.duplicate_samples)} 個音檔 (deduplicate={cfg.audio.deduplicate})")
    print(f"餘數略過      : {skipped_rem_samples} 個音檔 ({len(report.skipped_remainders)} 組)")
    print(f"非鼓類/未分類 : {total_unclassified} 個音檔")
    print(f"排除資料夾    : {total_excluded} 個音檔")
    print("=" * 72)

    # Group kits by genre -> drum_type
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
            print(f"  來源資料夾: {', '.join(folders)}")
        for drum_type in sorted(drum_map.keys(), key=str.lower):
            kits = drum_map[drum_type]
            s_count = sum(k.sample_count for k in kits)
            kit_names = ", ".join(
                f"{k.name} [{k.sample_count}/8]" for k in kits
            )
            print(f"    - {drum_type:<8}: {s_count:>3} 個音檔 -> {len(kits)} kits | {kit_names}")
            if show_files:
                for k in kits:
                    print(f"        [{k.name}]")
                    for slot in k.slots:
                        print(
                            f"          pitch={slot.pitch} ({slot.key_center:.1f}) <- {slot.sample.rel_path}"
                        )

    if report.skipped_remainders:
        print("\n略過的未滿 8 格餘數 (Skipped Remainders):")
        for genre, drum_type, samples in report.skipped_remainders:
            print(f"  - {genre} / {drum_type}: {len(samples)} 個音檔未達門檻")

    if show_unclassified and report.unclassified_samples:
        print(f"\n未分類音檔抽樣 (共 {len(report.unclassified_samples)} 個，顯示前 40 筆):")
        for s in report.unclassified_samples[:40]:
            print(f"  - [{s.genre}] {s.rel_path}")

    if show_sample_toml and report.kits:
        exporter = TonverkExporter(cfg.tonverk)
        first_kit = report.kits[0]
        out_path = exporter.target_path(first_kit, cfg.paths.output_dir)
        print("\n" + "=" * 72)
        print(f"範例輸出預覽: {out_path}")
        print("=" * 72)
        print(exporter.render(first_kit, out_path))


def _cmd_preview(args: argparse.Namespace) -> int:
    cfg = _apply_cli_overrides(load_config(args.config), args)
    entries, classifier, report = _run_pipeline(cfg, genre_filter=args.genre)
    _print_preview_report(
        cfg,
        entries,
        classifier,
        report,
        show_files=args.show_files,
        show_unclassified=args.show_unclassified,
        show_sample_toml=args.show_sample_toml,
    )
    return 0


def _cmd_inspect_genres(args: argparse.Namespace) -> int:
    cfg = _apply_cli_overrides(load_config(args.config), args)
    classifier = SampleClassifier(cfg.genre, cfg.drum_classification)
    root = cfg.paths.source_root.expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Source directory not found: {root}")

    genre_to_folders: dict[str, list[str]] = defaultdict(list)
    excluded_folders: list[str] = []
    for child in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if not child.is_dir() or child.name.startswith("."):
            continue
        if classifier.genre_classifier.is_excluded(child.name):
            excluded_folders.append(child.name)
        else:
            genre = classifier.genre_classifier.extract_genre(child.name)
            genre_to_folders[genre].append(child.name)

    print("=" * 72)
    print(f"樂風分類檢視 (Genre Folder Mapping) — {root}")
    print("=" * 72)
    for genre in sorted(genre_to_folders.keys(), key=str.lower):
        folders = genre_to_folders[genre]
        print(f"  [{genre}]")
        print(f"      <- {', '.join(folders)}")

    if excluded_folders:
        print("\n已排除資料夾 (Excluded Folders):")
        for f in excluded_folders:
            print(f"  - {f}")
    return 0


def _cmd_scan(args: argparse.Namespace) -> int:
    cfg = _apply_cli_overrides(load_config(args.config), args)
    scanner = SampleScanner(cfg.scan)
    entries = scanner.scan(cfg.paths.source_root, include_size=True)
    classifier = SampleClassifier(cfg.genre, cfg.drum_classification, cfg.audio)
    classifier.classify_all(entries)

    out_path = (
        Path(args.catalog).expanduser().resolve()
        if args.catalog
        else cfg.paths.catalog_file
    )
    saved = save_catalog(entries, out_path, cfg.paths.source_root)
    print(f"已掃描 {len(entries)} 個音檔並寫入索引檔: {saved}")
    return 0


def _cmd_build(args: argparse.Namespace) -> int:
    cfg = _apply_cli_overrides(load_config(args.config), args)
    entries, classifier, report = _run_pipeline(cfg, genre_filter=args.genre)

    if args.dry_run:
        _print_preview_report(
            cfg,
            entries,
            classifier,
            report,
            show_files=args.show_files,
            show_sample_toml=True,
        )
        print("\n[Dry-Run] 未寫入任何檔案。移除 --dry-run 以正式產生 .eldrum 檔案。")
        return 0

    exporter = TonverkExporter(cfg.tonverk)
    results = exporter.export_all(
        report.kits,
        cfg.paths.output_dir,
        dry_run=False,
        overwrite_policy=cfg.tonverk.overwrite_policy,
    )

    written_count = sum(1 for r in results if r.written)
    skipped_count = sum(1 for r in results if r.status == "skipped_exists")
    backed_up_count = sum(1 for r in results if r.status == "backed_up_and_written")
    print(
        f"已完成匯出：寫入 {written_count} 個 .eldrum 檔案至 {cfg.paths.output_dir} "
        f"(備份覆寫: {backed_up_count}, 略過既有: {skipped_count})"
    )
    for r in results[:10]:
        print(f"  + [{r.status}] {r.output_path}")
    if len(results) > 10:
        print(f"  ... 以及其餘 {len(results) - 10} 個檔案")

    if cfg.tonverk.clean_appledouble:
        ok, clean_msg = clean_appledouble_files(cfg.paths.output_dir)
        print(f"[macOS 清理] {clean_msg}" if ok else f"[macOS 清理警告] {clean_msg}")

    if args.save_catalog:
        saved = save_catalog(entries, cfg.paths.catalog_file, cfg.paths.source_root)
        print(f"已同步更新 Sample 索引檔: {saved}")

    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    cfg = _apply_cli_overrides(load_config(args.config), args)
    target = cfg.paths.output_dir
    report = validate_eldrum_directory(target)
    print("=" * 72)
    print(f"Tonverk SD 卡 .eldrum 健康檢查 — {target}")
    print("=" * 72)
    print(f"檢查 .eldrum 檔數 : {report.scanned_eldrum_count}")
    print(f"總 sample 連結數  : {report.total_sample_links}")
    print(f"斷鏈數量          : {len(report.broken_links)}")
    print(f"TOML 解析錯誤     : {len(report.parse_errors)}")
    print(f"macOS ._* 幽靈檔  : {len(report.appledouble_files)}")
    if report.broken_links:
        print("\n斷鏈清單 (前 30 筆):")
        for b in report.broken_links[:30]:
            print(f"  - {b.eldrum_path.name} -> {b.sample_ref} (遺失: {b.resolved_path})")
    if report.parse_errors:
        print("\n解析錯誤:")
        for p, err in report.parse_errors:
            print(f"  - {p}: {err}")
    return 0 if report.is_healthy else 2


def _format_bytes(num_bytes: int) -> str:
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            return f"{value:.2f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024.0
    return f"{num_bytes} B"


def _resolve_sd_root(config_path: Path, explicit_root: str | None) -> Path:
    """Resolve the Tonverk SD card root directory for `clean-sd --all`."""
    if explicit_root:
        return Path(explicit_root).expanduser().resolve()

    fallback_expected: Path | None = None
    if config_path.is_file():
        cfg = load_config(config_path)
        candidates: list[Path] = []
        if cfg.wavetables.user_root.name.lower() == "user":
            candidates.append(cfg.wavetables.user_root.parent)
        if cfg.multisample.user_root.name.lower() == "user":
            candidates.append(cfg.multisample.user_root.parent)
        if cfg.paths.source_root.parent != cfg.paths.source_root:
            candidates.append(cfg.paths.source_root.parent)

        for cand in candidates:
            if fallback_expected is None:
                fallback_expected = cand
            if cand.is_dir() and ((cand / "User").is_dir() or (cand / "Elektron").is_dir()):
                return cand
        for cand in candidates:
            if cand.is_dir():
                return cand

    detected = detect_tonverk_sd_card()
    if detected is not None:
        return detected

    if fallback_expected is not None:
        return fallback_expected
    return Path("/Volumes/TONVERK")


def _cmd_clean_sd(args: argparse.Namespace) -> int:
    full_card = bool(args.all or args.root)
    if full_card:
        target = _resolve_sd_root(Path(args.config).expanduser().resolve(), args.root)
        scope_label = "全卡清理 (Full SD Card)"
    elif args.output:
        target = Path(args.output).expanduser().resolve()
        scope_label = "指定目錄 (Target Dir)"
    else:
        cfg = _apply_cli_overrides(load_config(args.config), args)
        target = cfg.paths.output_dir
        scope_label = "輸出目錄 (Drum Sets Dir)"

    if not target.is_dir():
        print(f"找不到目標目錄（SD 卡可能尚未掛載）：{target}", file=sys.stderr)
        return 1

    include_ds = not args.keep_ds_store
    result = clean_sd_ghost_files(
        target,
        dry_run=args.dry_run,
        include_ds_store=include_ds,
        include_macosx_dirs=True,
        verify=True,
    )
    before = result.before

    print("=" * 72)
    print(f"Tonverk SD 卡幽靈檔清理 — {scope_label}" + (" [Dry-Run]" if result.dry_run else ""))
    print("=" * 72)
    print(f"目標路徑        : {result.root}")
    print(f"掃描範圍        : {before.scanned_dirs} 個資料夾、{before.scanned_files} 個檔案")
    print(f"._* 幽靈檔      : {len(before.appledouble_files)} 個")
    if include_ds:
        print(f".DS_Store       : {len(before.ds_store_files)} 個")
    print(f"__MACOSX 目錄   : {len(before.macosx_dirs)} 個")
    print(
        f"估計佔用空間    : 邏輯 {_format_bytes(before.logical_bytes)} / "
        f"實際磁碟配置 {_format_bytes(before.allocated_bytes)}"
    )

    if before.by_top_folder:
        print("-" * 72)
        print("頂層分佈 (前 15 項):")
        items = list(before.by_top_folder.items())
        for folder, cnt in items[:15]:
            print(f"  - {folder:<30}: {cnt:>6} 個")
        if len(items) > 15:
            print(f"  ... 以及其他 {len(items) - 15} 個目錄")

    print("-" * 72)
    if result.dry_run:
        if before.is_clean:
            print("✅ 檢查完成：無發現任何幽靈檔案。")
        else:
            print("[Dry-Run] 未刪除任何檔案。移除 --dry-run 以正式執行清理。")
        return 0

    print(
        f"已清理          : ._*={result.removed_appledouble} 個"
        + (f", .DS_Store={result.removed_ds_store} 個" if include_ds else "")
        + (f", __MACOSX={result.removed_macosx_dirs} 個" if result.removed_macosx_dirs else "")
    )
    if result.verified_clean:
        ds_status = ", .DS_Store=0" if include_ds else "（已依設定保留 .DS_Store）"
        print(f"✅ 複驗結果      : 全區已歸零（剩餘 ._*=0, __MACOSX=0{ds_status}）")
    else:
        print(
            f"⚠️  複驗結果     : 仍有殘留 "
            f"(._*={result.remaining_appledouble}, .DS_Store={result.remaining_ds_store}, "
            f"__MACOSX={result.remaining_macosx_dirs})"
        )
    if result.errors:
        print(f"⚠️  錯誤數量     : {len(result.errors)} 筆（顯示前 10 筆）")
        for p, err in result.errors[:10]:
            print(f"  - {p}: {err}")

    if args.eject:
        if not result.verified_clean:
            print("⚠️  因仍有殘留檔案，略過自動退出。", file=sys.stderr)
            return 2
        ejected, eject_msg = eject_volume(result.root)
        print(f"{'✅ 安全退出' if ejected else '⚠️  退出狀態'}      : {eject_msg}")
        if not ejected:
            return 1

    return 0 if result.verified_clean and not result.errors else 2


def _print_wt_audit_report(report: AuditReport, *, show_files: bool = False) -> None:
    print("=" * 72)
    print("Tonverk Wavefinder 波表掃描與分類預覽報告 (Wavetable Audit)")
    print("=" * 72)
    print(f"掃描 User 根目錄 : {report.user_root}")
    print(f"目標 Wavetables  : {report.wavetables_dir}")
    print("-" * 72)
    print(f"全域音檔總數     : {report.total_audio_scanned}")
    for top, cnt in report.scanned_by_top_folder.items():
        v = report.valid_by_top_folder.get(top, 0)
        print(f"  - {top:<26}: 掃描 {cnt:>4} 檔 -> 合格波表 {v:>4} 檔")
    print("-" * 72)
    print(f"合格波表總數     : {report.total_valid_wavetables}")
    print(f"  Tier A (原生 <=64 幀)        : {report.tier_counts.get('native', 0)}")
    print(f"  Tier B (65~256 幀需降幀)     : {report.tier_counts.get('decimate', 0)}")
    print(f"  Tier C (缺 _wt512r 後綴)     : {report.tier_counts.get('missing_suffix', 0)}")
    print(f"預計輸出不重複   : {len(report.unique_planned)} 檔")
    print(f"預計去除重複     : {len(report.duplicates_skipped)} 檔")
    print(f"待清理幽靈檔     : .DS_Store={report.ds_store_count}, ._*={report.appledouble_count}")
    print("-" * 72)
    print("專案引用保護稽核 (Ref-Lock):")
    if report.ref_audit.protected_rel_dirs:
        for p in sorted(report.ref_audit.protected_rel_dirs):
            print(f"  [PROTECTED] {p}")
        for h in report.ref_audit.hits:
            print(f"      <- 來源 {h.source_file} (符合: {h.matched_token})")
    else:
        print("  (無發現既有專案引用)")
    print(f"預計清理舊目錄   : {len(report.legacy_dirs_to_cleanup)} 個")
    for d in report.legacy_dirs_to_cleanup:
        print(f"  [CLEANUP] {d}")
    print("-" * 72)
    print("目標分類樹分佈:")
    print("  - 00-User                             :   0 檔 (預留給 OS 1.5 Recorder)")
    for folder, cnt in report.folder_distribution().items():
        print(f"  - {folder:<36}: {cnt:>3} 檔")
    if report.duplicates_skipped:
        print("\n去除重複清單:")
        for d in report.duplicates_skipped:
            print(f"  - 略過 {d.info.rel_path}  ==  保留 {d.duplicate_of}")
    if show_files:
        print("\n詳細映射抽樣 (前 40 筆):")
        for item in report.unique_planned[:40]:
            print(
                f"  {item.info.rel_path} -> {item.dst_rel_path} "
                f"[{item.info.frame_count}f x {item.info.detected_frame_size}]"
            )


def _cmd_wt_audit(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    wt = cfg.wavetables
    user_root = Path(args.user_root).expanduser().resolve() if args.user_root else wt.user_root
    wt_dir = Path(args.wavetables_dir).expanduser().resolve() if args.wavetables_dir else wt.wavetables_dir
    report = audit_wavetables(
        user_root,
        wt_dir,
        normalize=not args.no_normalize and wt.normalize,
        max_frames=args.max_frames or wt.max_frames,
        include_raw_512=not args.no_raw_512 and wt.include_raw_512,
        extra_protected_dirs=wt.extra_protected_dirs,
    )
    _print_wt_audit_report(report, show_files=args.show_files)
    return 0


def _cmd_wt_organize(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    wt = cfg.wavetables
    user_root = Path(args.user_root).expanduser().resolve() if args.user_root else wt.user_root
    wt_dir = Path(args.wavetables_dir).expanduser().resolve() if args.wavetables_dir else wt.wavetables_dir
    backup_root = Path(args.backup_root).expanduser().resolve() if args.backup_root else wt.backup_root
    manifest_path = Path(args.manifest).expanduser().resolve() if args.manifest else wt.manifest_file
    do_normalize = (not args.no_normalize) and wt.normalize
    do_cleanup = (not args.no_cleanup_legacy) and wt.cleanup_legacy
    do_raw = (not args.no_raw_512) and wt.include_raw_512
    do_clean_sd = (not args.no_dot_clean) and cfg.tonverk.clean_appledouble

    report, result = organize_wavetables(
        user_root,
        wt_dir,
        backup_root=backup_root,
        manifest_path=manifest_path,
        dry_run=args.dry_run,
        normalize=do_normalize,
        max_frames=args.max_frames or wt.max_frames,
        target_sample_rate=wt.target_sample_rate,
        include_raw_512=do_raw,
        cleanup_legacy=do_cleanup,
        clean_sd=do_clean_sd,
        extra_protected_dirs=wt.extra_protected_dirs,
    )
    _print_wt_audit_report(report, show_files=args.show_files)
    print("\n" + "=" * 72)
    if result.dry_run:
        print("[Dry-Run] 未修改任何檔案。移除 --dry-run 以正式執行備份、正規化與整理。")
    else:
        src_mb = result.total_src_bytes / (1024 * 1024)
        dst_mb = result.total_dst_bytes / (1024 * 1024)
        print("Tonverk Wavefinder 波表整理完成！")
        print(f"  本機冷備份目錄 : {result.backup_dir}")
        print(f"  遷移清單檔案   : {result.manifest_path}")
        print(f"  寫入波表數量   : {result.written_count} 檔 (正規化: {result.normalized_count} 檔)")
        print(f"  去除重複數量   : {result.skipped_duplicates} 檔")
        print(f"  音訊容量變化   : {src_mb:.1f} MB -> {dst_mb:.1f} MB")
        print(f"  清理舊目錄檔數 : {result.removed_legacy_files} 檔 (Ref-Lock 保留: {result.protected_rel_dirs})")
        print(f"  清理 .DS_Store : {result.removed_ds_store} 檔")
        print(f"  macOS 幽靈檔   : {result.clean_message}")
    print("=" * 72)
    return 0


def _cmd_wt_rollback(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    manifest = Path(args.manifest).expanduser().resolve() if args.manifest else cfg.wavetables.manifest_file
    removed, restored = rollback_wavetables(manifest, dry_run=args.dry_run)
    if args.dry_run:
        print(f"[Dry-Run] 回滾預計移除 {removed} 個新整理檔案，並自備份還原 {restored} 個原檔。")
    else:
        print(f"回滾完成：已移除 {removed} 個新整理檔案，並自備份還原 {restored} 個原檔。")
    return 0


def _cmd_multi_audit(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    ms = cfg.multisample
    user_root = Path(args.user_root).expanduser().resolve() if args.user_root else ms.user_root
    multi_dir = Path(args.multi_dir).expanduser().resolve() if args.multi_dir else ms.multi_dir
    report = audit_multisamples(
        user_root,
        multi_dir,
        clip_threshold=ms.clip_threshold,
        large_mb_threshold=ms.large_mb_threshold,
    )
    print("=" * 72)
    print(f"Multi Player (.elmulti) 健檢報告 — {report.multi_dir}")
    print("=" * 72)
    print(f"總樂器數           : {len(report.instruments)}")
    print(f"Ref-Lock 受專案引用: {len(report.ref_locked_names)}")
    print(f"NFC/NFD 編碼斷鏈   : {len(report.nfc_nfd_broken)}")
    print(f"特殊符號風險       : {len(report.special_char_risks)}")
    print(f"32f 峰值爆表 >{ms.clip_threshold:.2f} : {len(report.clipped)}")
    print(f"超大單檔 >{ms.large_mb_threshold:.0f} MB   : {len(report.large_files)}")
    flagged = [i for i in report.instruments if i.issues]
    if flagged:
        limit = len(flagged) if args.show_issues else min(15, len(flagged))
        print("-" * 72)
        print(f"發現問題樂器 ({len(flagged)} 組，顯示前 {limit} 組；加 --show-issues 顯示全部):")
        for ia in flagged[:limit]:
            lock_tag = " [REF-LOCK]" if ia.ref_locked else ""
            print(f"  - {ia.rel_dir}{lock_tag}: {'; '.join(ia.issues)}")
    return 0


def _cmd_multi_fix(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    ms = cfg.multisample
    user_root = Path(args.user_root).expanduser().resolve() if args.user_root else ms.user_root
    multi_dir = Path(args.multi_dir).expanduser().resolve() if args.multi_dir else ms.multi_dir
    _rep, res = fix_multisamples(
        user_root,
        multi_dir,
        backup_root=ms.backup_root,
        manifest_path=ms.fix_manifest_file,
        dry_run=args.dry_run,
        fix_ascii=not args.no_ascii,
        fix_clipping=not args.no_clip,
        skip_ref_locked_clip=ms.skip_ref_locked_clip and not args.include_ref_locked_clip,
        clip_threshold=ms.clip_threshold,
        clean_sd=not args.no_dot_clean,
    )
    print("=" * 72)
    print("Multi Player Phase 1 急救修復" + (" (Dry-Run)" if res.dry_run else " 完成！"))
    print("=" * 72)
    print(f"ASCII / 特殊字元修復 : {res.renamed_count} 組")
    print(f"峰值 -1.0 dBFS 修復  : {res.peak_fixed_count} 組")
    print(f"Ref-Lock 略過爆表    : {len(res.skipped_ref_locked_clip)} 組 {res.skipped_ref_locked_clip}")
    if res.backup_dir:
        print(f"本機冷備份目錄       : {res.backup_dir}")
    if res.manifest_path:
        print(f"修復清單檔案         : {res.manifest_path}")
    print(f"macOS 幽靈檔         : {res.clean_message}")
    return 0


def _cmd_multi_organize(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    ms = cfg.multisample
    user_root = Path(args.user_root).expanduser().resolve() if args.user_root else ms.user_root
    multi_dir = Path(args.multi_dir).expanduser().resolve() if args.multi_dir else ms.multi_dir
    _rep, res = organize_multisamples(
        user_root,
        multi_dir,
        manifest_path=ms.migration_manifest_file,
        dry_run=args.dry_run,
        clean_sd=not args.no_dot_clean,
    )
    print("=" * 72)
    print("Multi Player Phase 2 方案 A 分類整理" + (" (Dry-Run)" if res.dry_run else " 完成！"))
    print("=" * 72)
    print(f"搬移分類組數         : {res.moved_count} 組")
    print(f"Ref-Lock 原位保留    : {len(res.ref_locked_kept)} 組")
    print("目標分類樹分佈:")
    for folder, cnt in res.folder_counts.items():
        print(f"  - {folder:<32}: {cnt:>3} 組")
    if res.manifest_path:
        print(f"遷移清單檔案         : {res.manifest_path}")
    print(f"macOS 幽靈檔         : {res.clean_message}")
    return 0


def _cmd_multi_rollback(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    cnt = rollback_multisample_moves(cfg.multisample.migration_manifest_file, dry_run=args.dry_run)
    print(f"{'[Dry-Run] 預計還原' if args.dry_run else '已還原'} {cnt} 組 Multi-sampled Instruments 至原頂層路徑。")
    return 0


def _cmd_grainer_curate(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    gr = cfg.grainer
    plan, res = curate_grainer_library(
        user_root=gr.user_root,
        source_library_root=gr.source_library_root,
        single_samples_dir=gr.single_samples_dir,
        manifest_path=gr.manifest_file,
        dry_run=args.dry_run,
        clean_sd=not args.no_dot_clean,
    )
    print("=" * 72)
    print("Grainer Curation (48kHz / 24-bit / -1.0 dBFS)" + (" (Dry-Run)" if res.dry_run else " Complete!"))
    print("=" * 72)
    for b, cnt in plan.bucket_selected.items():
        sc = plan.bucket_scanned.get(b, 0)
        print(f"  - {b:<30}: scanned {sc:>4} -> selected {cnt:>3}")
    print(f"Total selected       : {len(plan.selected)} (duplicates skipped: {plan.duplicates_skipped})")
    if not res.dry_run:
        mb = res.total_dst_bytes / (1024 * 1024)
        print(f"Written / Failed     : {res.written_count} / {res.failed_count} ({mb:.1f} MB)")
        print(f"Manifest             : {res.manifest_path}")
        print(f"SD Hygiene           : {res.clean_message}")
    return 0


def _cmd_single_curate(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    sg = cfg.singles
    plan, res = curate_single_player_library(
        source_library_root=sg.source_library_root,
        single_samples_dir=sg.single_samples_dir,
        backup_root=sg.backup_root,
        manifest_path=sg.manifest_file,
        dry_run=args.dry_run,
        clean_sd=not args.no_dot_clean,
    )
    print("=" * 72)
    print("Single Player & Stretcher Curation" + (" (Dry-Run)" if res.dry_run else " Complete!"))
    print("=" * 72)
    for folder, cnt in sorted(plan.bucket_counts.items()):
        print(f"  - {folder:<32}: {cnt:>3}")
    print(f"Total planned        : {len(plan.items)} (duplicates skipped: {plan.duplicates_skipped})")
    if not res.dry_run:
        mb = res.total_dst_bytes / (1024 * 1024)
        print(f"Written / Failed     : {res.written_count} / {res.failed_count} ({mb:.1f} MB)")
        print(f"Relocated Bass Loops : {res.relocated_basses_loops} -> 5-Loops/3-Bass-Acid")
        if res.backup_dir:
            print(f"Cold Backup          : {res.backup_dir}")
        print(f"Manifest             : {res.manifest_path}")
        print(f"SD Hygiene           : {res.clean_message}")
    return 0


def _cmd_init(args: argparse.Namespace) -> int:
    cfg_path = Path(args.config).expanduser().resolve()
    example_path = cfg_path.parent / "config.example.toml"
    if not example_path.is_file():
        example_path = Path(__file__).resolve().parents[2] / "config.example.toml"
    return run_init(cfg_path, example_path, force=args.force)


def _cmd_doctor(args: argparse.Namespace) -> int:
    return run_doctor(Path(args.config).expanduser().resolve())


def _cmd_demo(args: argparse.Namespace) -> int:
    sandbox_dir = Path(args.dir).expanduser().resolve()
    cfg_path = create_demo_sandbox(sandbox_dir)
    print(f"[demo] Created synthetic Tonverk sandbox at: {sandbox_dir}")
    print(f"[demo] Sandbox config: {cfg_path}\n")

    cfg = load_config(cfg_path)
    entries, classifier, report = _run_pipeline(cfg)
    _print_preview_report(cfg, entries, classifier, report)

    wt_rep = audit_wavetables(cfg.wavetables.user_root, cfg.wavetables.wavetables_dir)
    print()
    _print_wt_audit_report(wt_rep)

    ms_rep = audit_multisamples(cfg.multisample.user_root, cfg.multisample.multi_dir)
    print("\n" + "=" * 72)
    print(f"Multi Player Sandbox Audit — {ms_rep.multi_dir}")
    print("=" * 72)
    print(f"  Instruments scanned : {len(ms_rep.instruments)}")
    print(f"  NFC/NFD mismatches  : {len(ms_rep.nfc_nfd_broken)} (macOS NFD vs Linux NFC caught!)")
    print(f"\n[demo] Safe to inspect or delete `{sandbox_dir}` anytime.")
    return 0


def _add_common_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "-c",
        "--config",
        type=Path,
        default=_default_config_path(),
        help="設定檔路徑（預設：./config.toml）",
    )
    parser.add_argument("--source", help="覆蓋 Sample 庫來源根目錄")
    parser.add_argument("--output", help="覆蓋 .eldrum 輸出目錄")
    parser.add_argument(
        "--genre",
        action="append",
        help="只處理指定樂風（可重複使用，例如 --genre 'Dub Techno' --genre 'Techno'）",
    )
    parser.add_argument(
        "--remainder",
        choices=["include", "skip"],
        help="不足 8 個音色時的處理策略：include（產出）或 skip（略過）",
    )
    parser.add_argument(
        "--min-partial",
        type=int,
        help="當 remainder=include 時，最少需要幾個音色才產出 Kit（1~8）",
    )
    parser.add_argument(
        "--path-mode",
        choices=["relative_to_output", "prefix_override"],
        help="sample 路徑計算模式",
    )
    parser.add_argument(
        "--prefix",
        help="當 path-mode=prefix_override 時套用的路徑前綴（例如 '../../Samples'）",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--group-by-genre",
        action="store_true",
        help="將輸出的 .eldrum 依樂風分資料夾存放",
    )
    group.add_argument(
        "--flat",
        action="store_true",
        help="將所有 .eldrum 直接扁平輸出至輸出目錄",
    )
    parser.add_argument(
        "--no-loop-filter",
        action="store_true",
        help="停用四重訊號 One-Shot vs Loop 過濾器",
    )
    parser.add_argument(
        "--no-dedup",
        action="store_true",
        help="停用音檔內容雜湊去重",
    )
    parser.add_argument(
        "--overwrite",
        choices=["backup", "overwrite", "skip"],
        help="同名 .eldrum 覆寫策略：backup / overwrite / skip",
    )
    parser.add_argument(
        "--no-dot-clean",
        action="store_true",
        help="匯出後不執行 macOS dot_clean 清理 ._* 檔案",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tonverk-mgr",
        description=(
            "Tonverk Sample Manager — All-in-one CLI for Elektron Tonverk\n"
            "  Getting Started : init | doctor | demo\n"
            "  Subtracks Drums : inspect-genres | preview | build | validate | scan\n"
            "  Wavefinder WT   : wt-audit | wt-organize | wt-rollback\n"
            "  Multi Player    : multi-audit | multi-fix | multi-organize | multi-rollback\n"
            "  Grainer & Single: grainer-curate | single-curate | clean-sd"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # init / doctor / demo
    p_init = sub.add_parser("init", help="Create config.toml from config.example.toml (auto-detects Tonverk SD card)")
    p_init.add_argument("-c", "--config", type=Path, default=_default_config_path())
    p_init.add_argument("--force", action="store_true", help="Overwrite existing config.toml")
    p_init.set_defaults(func=_cmd_init)

    p_doc = sub.add_parser("doctor", help="Check Python, config.toml, SD card mount, ffmpeg, and PySide6")
    p_doc.add_argument("-c", "--config", type=Path, default=_default_config_path())
    p_doc.set_defaults(func=_cmd_doctor)

    p_demo = sub.add_parser("demo", help="Create a safe synthetic sandbox SD card and run read-only previews")
    p_demo.add_argument("--dir", default="./sandbox_tonverk", help="Sandbox output directory (default: ./sandbox_tonverk)")
    p_demo.set_defaults(func=_cmd_demo)

    # preview (dry-run)
    p_preview = sub.add_parser(
        "preview",
        help="Dry-run 預覽分類結果、Kit 數量與範例 .eldrum 內容（不寫入檔案）",
    )
    _add_common_args(p_preview)
    p_preview.add_argument(
        "--show-files",
        action="store_true",
        help="展開顯示每個 Kit 的 8 個 slot 對應檔名",
    )
    p_preview.add_argument(
        "--show-unclassified",
        action="store_true",
        help="顯示未能歸類為鼓音色的檔案抽樣（用於調整關鍵字）",
    )
    p_preview.add_argument(
        "--show-sample-toml",
        action="store_true",
        help="印出第一個 Kit 的 .eldrum 完整內容預覽",
    )
    p_preview.set_defaults(func=_cmd_preview)

    # inspect-genres
    p_genres = sub.add_parser(
        "inspect-genres",
        help="檢視各頂層資料夾被萃取與合併後的樂風對應表",
    )
    p_genres.add_argument(
        "-c", "--config", type=Path, default=_default_config_path(), help="設定檔路徑"
    )
    p_genres.add_argument("--source", help="覆蓋 Sample 庫來源根目錄")
    p_genres.set_defaults(func=_cmd_inspect_genres)

    # scan
    p_scan = sub.add_parser(
        "scan",
        help="掃描 Sample 庫並匯出 JSON 索引檔（供第二階段擴充使用）",
    )
    p_scan.add_argument(
        "-c", "--config", type=Path, default=_default_config_path(), help="設定檔路徑"
    )
    p_scan.add_argument("--source", help="覆蓋 Sample 庫來源根目錄")
    p_scan.add_argument("--catalog", help="指定輸出 JSON 索引檔路徑")
    p_scan.set_defaults(func=_cmd_scan)

    # build
    p_build = sub.add_parser(
        "build",
        help="正式產生 Tonverk .eldrum 映射檔",
    )
    _add_common_args(p_build)
    p_build.add_argument(
        "--dry-run",
        action="store_true",
        help="僅預覽而不實際寫入檔案",
    )
    p_build.add_argument(
        "--show-files",
        action="store_true",
        help="搭配 --dry-run 時展開顯示各 Kit 內的檔案清單",
    )
    p_build.add_argument(
        "--save-catalog",
        action="store_true",
        help="匯出時一併儲存 catalog.json 索引檔",
    )
    p_build.set_defaults(func=_cmd_build)

    # validate
    p_val = sub.add_parser(
        "validate",
        help="檢查輸出目錄（或 SD 卡）既有 .eldrum 檔案是否有斷鏈、格式錯誤或 ._* 幽靈檔",
    )
    p_val.add_argument("-c", "--config", type=Path, default=_default_config_path())
    p_val.add_argument("--output", help="指定要檢查的 Drum Sets 目錄")
    p_val.set_defaults(func=_cmd_validate)

    # clean-sd
    p_clean = sub.add_parser(
        "clean-sd",
        help="檢查並清理 SD 卡上的 macOS 幽靈檔（._*、.DS_Store、__MACOSX），支援 --all 全卡清理與 --eject 安全退出",
    )
    p_clean.add_argument("-c", "--config", type=Path, default=_default_config_path())
    p_clean.add_argument("--output", help="指定要清理的單一目錄（未指定 --all/--root 時生效）")
    p_clean.add_argument(
        "--all",
        action="store_true",
        help="清理整張 Tonverk SD 卡根目錄下的所有 ._*、.DS_Store 與 __MACOSX（保留 .system/）",
    )
    p_clean.add_argument(
        "--root",
        help="手動指定 SD 卡根目錄路徑（自動啟用全卡清理模式，例如 /Volumes/TONVERK）",
    )
    p_clean.add_argument(
        "--dry-run",
        action="store_true",
        help="僅掃描並回報幽靈檔清單與實際磁碟佔用空間，不刪除任何檔案",
    )
    p_clean.add_argument(
        "--keep-ds-store",
        action="store_true",
        help="僅清理 ._*（保留 .DS_Store）",
    )
    p_clean.add_argument(
        "--eject",
        action="store_true",
        help="清理並複驗歸零後，自動 sync 並安全退出 SD 卡（macOS diskutil eject）",
    )
    p_clean.set_defaults(func=_cmd_clean_sd)

    # wt-audit
    p_wta = sub.add_parser(
        "wt-audit",
        help="掃描 User 目錄、驗證 Wavefinder 波表規格、檢查專案引用並預覽分類樹",
    )
    p_wta.add_argument("-c", "--config", type=Path, default=_default_config_path())
    p_wta.add_argument("--user-root", help="覆蓋 Tonverk User 根目錄")
    p_wta.add_argument("--wavetables-dir", help="覆蓋 Wavetables 目標目錄")
    p_wta.add_argument("--max-frames", type=int, help="正規化最大幀數（預設 64）")
    p_wta.add_argument("--no-normalize", action="store_true", help="預覽不正規化模式")
    p_wta.add_argument("--no-raw-512", action="store_true", help="不包含 Shapeshifter Raw 512")
    p_wta.add_argument("--show-files", action="store_true", help="顯示檔案映射抽樣")
    p_wta.set_defaults(func=_cmd_wt_audit)

    # wt-organize
    p_wto = sub.add_parser(
        "wt-organize",
        help="Backup, DSP-normalize (<=64f / 48kHz header / 32f) and organize Wavefinder wavetables",
    )
    p_wto.add_argument("-c", "--config", type=Path, default=_default_config_path())
    p_wto.add_argument("--user-root", help="覆蓋 Tonverk User 根目錄")
    p_wto.add_argument("--wavetables-dir", help="覆蓋 Wavetables 目標目錄")
    p_wto.add_argument("--backup-root", help="覆蓋本機冷備份目錄")
    p_wto.add_argument("--manifest", help="覆蓋遷移清單 JSON 路徑")
    p_wto.add_argument("--max-frames", type=int, help="正規化最大幀數（預設 64）")
    p_wto.add_argument("--dry-run", action="store_true", help="僅預覽而不實際寫入任何檔案")
    p_wto.add_argument("--no-normalize", action="store_true", help="不進行 64-frame/48kHz 正規化")
    p_wto.add_argument("--no-raw-512", action="store_true", help="不輸出 10-Raw-512")
    p_wto.add_argument("--no-cleanup-legacy", action="store_true", help="保留所有舊資料夾不清理")
    p_wto.add_argument("--no-dot-clean", action="store_true", help="不執行 dot_clean")
    p_wto.add_argument("--show-files", action="store_true", help="顯示檔案映射抽樣")
    p_wto.set_defaults(func=_cmd_wt_organize)

    # wt-rollback
    p_wtr = sub.add_parser(
        "wt-rollback",
        help="依據 migration manifest 從本機冷備份一鍵還原 Wavetables 目錄",
    )
    p_wtr.add_argument("-c", "--config", type=Path, default=_default_config_path())
    p_wtr.add_argument("--manifest", help="遷移清單 JSON 路徑")
    p_wtr.add_argument("--dry-run", action="store_true", help="僅預覽回滾動作")
    p_wtr.set_defaults(func=_cmd_wt_rollback)

    # multi-audit
    p_ma = sub.add_parser("multi-audit", help="Audit Multi Player (.elmulti) Unicode links, clipping, size, and project Ref-Locks")
    p_ma.add_argument("-c", "--config", type=Path, default=_default_config_path())
    p_ma.add_argument("--user-root", help="Override Tonverk User root directory")
    p_ma.add_argument("--multi-dir", help="Override Multi-sampled Instruments directory")
    p_ma.add_argument("--show-issues", action="store_true", help="Print all flagged instruments and their issues")
    p_ma.set_defaults(func=_cmd_multi_audit)

    # multi-fix
    p_mf = sub.add_parser("multi-fix", help="Backup and repair Multi Player NFC/NFD names, symbols, and lossless -1.0 dBFS peaks")
    p_mf.add_argument("-c", "--config", type=Path, default=_default_config_path())
    p_mf.add_argument("--user-root", help="Override Tonverk User root directory")
    p_mf.add_argument("--multi-dir", help="Override Multi-sampled Instruments directory")
    p_mf.add_argument("--dry-run", action="store_true")
    p_mf.add_argument("--no-ascii", action="store_true")
    p_mf.add_argument("--no-clip", action="store_true")
    p_mf.add_argument("--include-ref-locked-clip", action="store_true")
    p_mf.add_argument("--no-dot-clean", action="store_true")
    p_mf.set_defaults(func=_cmd_multi_fix)

    # multi-organize
    p_mo = sub.add_parser("multi-organize", help="Organize unreferenced Multi Player instruments while Ref-Locking project dependencies")
    p_mo.add_argument("-c", "--config", type=Path, default=_default_config_path())
    p_mo.add_argument("--user-root", help="Override Tonverk User root directory")
    p_mo.add_argument("--multi-dir", help="Override Multi-sampled Instruments directory")
    p_mo.add_argument("--dry-run", action="store_true")
    p_mo.add_argument("--no-dot-clean", action="store_true")
    p_mo.set_defaults(func=_cmd_multi_organize)

    # multi-rollback
    p_mr = sub.add_parser("multi-rollback", help="Roll back Multi Player folder moves using the migration manifest")
    p_mr.add_argument("-c", "--config", type=Path, default=_default_config_path())
    p_mr.add_argument("--dry-run", action="store_true")
    p_mr.set_defaults(func=_cmd_multi_rollback)

    # grainer-curate
    p_gc = sub.add_parser("grainer-curate", help="Curate & normalize (48kHz/24-bit) Grainer samples from a read-only library")
    p_gc.add_argument("-c", "--config", type=Path, default=_default_config_path())
    p_gc.add_argument("--dry-run", action="store_true")
    p_gc.add_argument("--no-dot-clean", action="store_true")
    p_gc.set_defaults(func=_cmd_grainer_curate)

    # single-curate
    p_sc = sub.add_parser("single-curate", help="Curate 1-Drum hits / 2-Tonal/Leads / 5-Loops and normalize existing Basses to 48kHz")
    p_sc.add_argument("-c", "--config", type=Path, default=_default_config_path())
    p_sc.add_argument("--dry-run", action="store_true")
    p_sc.add_argument("--no-dot-clean", action="store_true")
    p_sc.set_defaults(func=_cmd_single_curate)

    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except FileNotFoundError as exc:
        msg = str(exc)
        print(f"[Error] {msg}", file=sys.stderr)
        if "config.toml" in msg:
            print(
                "  Hint: Run `python3 run.py init` (auto-detects Tonverk SD card) "
                "or `cp config.example.toml config.toml`.",
                file=sys.stderr,
            )
        return 1
    except (ValueError, RuntimeError) as exc:
        print(f"[Error] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
