"""Command-line interface for Tonverk Sample Manager."""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

from . import __version__
from .classifier import SampleClassifier
from .cli_reports import (
    clean_sd_to_dict,
    multi_audit_to_dict,
    print_clean_sd_report,
    print_multi_audit_report,
    print_preview_report,
    print_validate_report,
    print_wt_audit_report,
    validate_to_dict,
    wt_audit_to_dict,
)
from .config import AppConfig, load_config
from .exporters import TonverkExporter
from .grainer import curate_grainer_library
from .i18n import resolve_lang, t, tr
from .models import PackingReport, SampleEntry
from .safety import check_directory_writable, format_friendly_os_error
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
from .packer import DrumKitPacker, GradientKitPacker
from .scanner import SampleScanner, save_catalog
from .singles import curate_single_player_library, rollback_single_player_curation
from .validator import (
    clean_appledouble_files,
    clean_sd_ghost_files,
    eject_volume,
    validate_eldrum_directory,
)
from .wavetables import (
    audit_wavetables,
    organize_wavetables,
    rollback_wavetables,
)
from .web import launch_web_workbench


def _preflight_write_dir(target_dir: Path, lang: str) -> None:
    """Verify destination directory is writable before mutating SD card or local backups."""
    ok, msg = check_directory_writable(target_dir, lang=lang)
    if not ok:
        raise RuntimeError(msg)


def _default_config_path() -> Path:
    cwd_cfg = Path.cwd() / "config.toml"
    if cwd_cfg.is_file():
        return cwd_cfg
    repo_cfg = Path(__file__).resolve().parents[2] / "config.toml"
    return repo_cfg


def _apply_cli_overrides(cfg: AppConfig, args: argparse.Namespace) -> AppConfig:
    if getattr(args, "source", None):
        cfg.paths.source_root = Path(args.source).expanduser().resolve()
    if getattr(args, "mode", None):
        cfg.packing.mode = args.mode
    if getattr(args, "axes", None):
        parsed_axes = tuple(
            a.strip().lower() for a in str(args.axes).split(",") if a.strip()
        )
        for ax in parsed_axes:
            if ax not in {"decay", "bright"}:
                raise ValueError(f"Invalid --axes value: {ax!r} (expected 'decay' or 'bright')")
        if parsed_axes:
            cfg.packing.gradient_axes = parsed_axes
    if getattr(args, "output", None):
        explicit_out = Path(args.output).expanduser().resolve()
        cfg.paths.output_dir = explicit_out
        cfg.paths.gradient_output_dir = explicit_out
    elif cfg.packing.mode == "gradient":
        cfg.paths.output_dir = cfg.paths.resolved_gradient_output_dir()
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
    is_gradient = cfg.packing.mode == "gradient"
    if genre_filter:
        wanted = {g.lower() for g in genre_filter}
        filtered: list[SampleEntry] = []
        for e in entries:
            if not classifier.genre_classifier.is_excluded(e.top_folder):
                g = classifier.genre_classifier.extract_genre_for_entry(e)
                if g.lower() in wanted:
                    filtered.append(e)
        classifier.classify_all(filtered, analyze_audio=True, analyze_features=is_gradient)
    else:
        classifier.classify_all(entries, analyze_audio=True, analyze_features=is_gradient)
        filtered = entries

    if is_gradient:
        packer: DrumKitPacker | GradientKitPacker = GradientKitPacker(
            cfg.packing,
            cfg.tonverk.slots,
            deduplicate=cfg.audio.deduplicate,
        )
    else:
        packer = DrumKitPacker(
            cfg.packing,
            cfg.tonverk.slots,
            deduplicate=cfg.audio.deduplicate,
        )
    report = packer.pack(filtered)
    return entries, classifier, report


def _cmd_preview(args: argparse.Namespace) -> int:
    lang = resolve_lang(args.lang)
    cfg = _apply_cli_overrides(load_config(args.config), args)
    entries, classifier, report = _run_pipeline(cfg, genre_filter=args.genre)
    print_preview_report(
        cfg,
        entries,
        classifier,
        report,
        show_files=args.show_files,
        show_unclassified=args.show_unclassified,
        show_sample_toml=args.show_sample_toml,
        lang=lang,
    )
    return 0


def _cmd_inspect_genres(args: argparse.Namespace) -> int:
    lang = resolve_lang(args.lang)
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
        elif classifier.genre_classifier.is_container(child.name):
            subs = [s for s in sorted(child.iterdir(), key=lambda p: p.name.lower()) if s.is_dir() and not s.name.startswith(".")]
            if subs:
                for sub in subs:
                    genre = classifier.genre_classifier.extract_genre(sub.name)
                    genre_to_folders[genre].append(f"{child.name}/{sub.name}")
            else:
                genre = classifier.genre_classifier.extract_genre(child.name)
                genre_to_folders[genre].append(child.name)
        else:
            genre = classifier.genre_classifier.extract_genre(child.name)
            genre_to_folders[genre].append(child.name)

    print("=" * 72)
    print(f"{tr(lang, 'Genre Folder Mapping', '樂風分類檢視 (Genre Folder Mapping)')} — {root}")
    print("=" * 72)
    for genre in sorted(genre_to_folders.keys(), key=str.lower):
        folders = genre_to_folders[genre]
        print(f"  [{genre}]")
        print(f"      <- {', '.join(folders)}")

    if excluded_folders:
        print(f"\n{tr(lang, 'Excluded Folders:', '已排除資料夾 (Excluded Folders):')}")
        for f in excluded_folders:
            print(f"  - {f}")
    return 0


def _cmd_scan(args: argparse.Namespace) -> int:
    lang = resolve_lang(args.lang)
    cfg = _apply_cli_overrides(load_config(args.config), args)
    scanner = SampleScanner(cfg.scan)
    entries = scanner.scan(cfg.paths.source_root, include_size=True)
    classifier = SampleClassifier(cfg.genre, cfg.drum_classification, cfg.audio)
    classifier.classify_all(entries)

    out_path = Path(args.catalog).expanduser().resolve() if args.catalog else cfg.paths.catalog_file
    saved = save_catalog(entries, out_path, cfg.paths.source_root)
    print(
        tr(
            lang,
            f"Scanned {len(entries)} samples and wrote catalog: {saved}",
            f"已掃描 {len(entries)} 個音檔並寫入索引檔: {saved}",
        )
    )
    return 0


def _cmd_build(args: argparse.Namespace) -> int:
    lang = resolve_lang(args.lang)
    cfg = _apply_cli_overrides(load_config(args.config), args)
    entries, classifier, report = _run_pipeline(cfg, genre_filter=args.genre)

    if args.dry_run:
        print_preview_report(
            cfg,
            entries,
            classifier,
            report,
            show_files=args.show_files,
            show_sample_toml=True,
            lang=lang,
        )
        print(
            tr(
                lang,
                "\n[Dry-Run] No files written. Remove --dry-run to generate .eldrum files.",
                "\n[Dry-Run] 未寫入任何檔案。移除 --dry-run 以正式產生 .eldrum 檔案。",
            )
        )
        return 0

    _preflight_write_dir(cfg.paths.output_dir, lang)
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
        tr(
            lang,
            f"Export complete: wrote {written_count} .eldrum files to {cfg.paths.output_dir} "
            f"(backed up: {backed_up_count}, skipped: {skipped_count})",
            f"已完成匯出：寫入 {written_count} 個 .eldrum 檔案至 {cfg.paths.output_dir} "
            f"(備份覆寫: {backed_up_count}, 略過既有: {skipped_count})",
        )
    )
    for r in results[:10]:
        print(f"  + [{r.status}] {r.output_path}")
    if len(results) > 10:
        print(f"  ... and {len(results) - 10} more files")

    if cfg.tonverk.clean_appledouble:
        ok, clean_msg = clean_appledouble_files(cfg.paths.output_dir)
        print(f"[macOS cleanup] {clean_msg}" if ok else f"[macOS cleanup warning] {clean_msg}")

    if args.save_catalog:
        saved = save_catalog(entries, cfg.paths.catalog_file, cfg.paths.source_root)
        print(f"Updated sample catalog: {saved}")

    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    lang = resolve_lang(args.lang)
    cfg = _apply_cli_overrides(load_config(args.config), args)
    target = cfg.paths.output_dir
    report = validate_eldrum_directory(target)
    if args.json:
        print(json.dumps(validate_to_dict(str(target), report), ensure_ascii=False, indent=2))
    else:
        print_validate_report(str(target), report, lang=lang)
    return 0 if report.is_healthy else 2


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
    lang = resolve_lang(args.lang)
    full_card = bool(args.all or args.root)
    if full_card:
        target = _resolve_sd_root(Path(args.config).expanduser().resolve(), args.root)
        scope_label = tr(lang, "Full SD Card", "全卡清理 (Full SD Card)")
        scope_key = "full_card"
    elif args.output:
        target = Path(args.output).expanduser().resolve()
        scope_label = tr(lang, "Target Directory", "指定目錄 (Target Dir)")
        scope_key = "target_dir"
    else:
        cfg = _apply_cli_overrides(load_config(args.config), args)
        target = cfg.paths.output_dir
        scope_label = tr(lang, "Drum Sets Directory", "輸出目錄 (Drum Sets Dir)")
        scope_key = "drum_sets_dir"

    if not target.is_dir():
        print(f"Target directory not found (is SD card mounted?): {target}", file=sys.stderr)
        return 1

    include_ds = not args.keep_ds_store
    result = clean_sd_ghost_files(
        target,
        dry_run=args.dry_run,
        include_ds_store=include_ds,
        include_macosx_dirs=True,
        verify=True,
    )

    if args.json:
        payload = clean_sd_to_dict(result, include_ds=include_ds, scope=scope_key)
        if not result.dry_run and args.eject and result.verified_clean:
            ejected, eject_msg = eject_volume(result.root)
            payload["eject"] = {"ok": ejected, "message": eject_msg}
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0 if ejected else 1
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        if result.dry_run:
            return 0
        return 0 if result.verified_clean and not result.errors else 2

    print_clean_sd_report(result, scope_label=scope_label, include_ds=include_ds, lang=lang)
    if result.dry_run:
        return 0

    if args.eject:
        if not result.verified_clean:
            print("⚠️  Skipping auto-eject because ghost files remain.", file=sys.stderr)
            return 2
        ejected, eject_msg = eject_volume(result.root)
        print(f"{'✅ Safe Eject' if ejected else '⚠️  Eject status'}     : {eject_msg}")
        if not ejected:
            return 1

    return 0 if result.verified_clean and not result.errors else 2


def _cmd_wt_audit(args: argparse.Namespace) -> int:
    lang = resolve_lang(args.lang)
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
        scan_entire_user=args.scan_entire_user,
    )
    if args.json:
        print(json.dumps(wt_audit_to_dict(report), ensure_ascii=False, indent=2))
    else:
        print_wt_audit_report(report, show_files=args.show_files, lang=lang)
    return 0


def _cmd_wt_organize(args: argparse.Namespace) -> int:
    lang = resolve_lang(args.lang)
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
        scan_entire_user=args.scan_entire_user,
    )
    print_wt_audit_report(report, show_files=args.show_files, lang=lang)
    print("\n" + "=" * 72)
    if result.dry_run:
        print(
            tr(
                lang,
                "[Dry-Run] No files modified. Remove --dry-run to backup, normalize, and organize.",
                "[Dry-Run] 未修改任何檔案。移除 --dry-run 以正式執行備份、正規化與整理。",
            )
        )
    else:
        src_mb = result.total_src_bytes / (1024 * 1024)
        dst_mb = result.total_dst_bytes / (1024 * 1024)
        print(tr(lang, "Wavefinder wavetable organization complete!", "Tonverk Wavefinder 波表整理完成！"))
        print(f"  Cold backup dir : {result.backup_dir}")
        print(f"  Manifest file   : {result.manifest_path}")
        print(f"  Written files   : {result.written_count} (normalized: {result.normalized_count})")
        print(f"  Duplicates skip : {result.skipped_duplicates}")
        print(f"  Audio size      : {src_mb:.1f} MB -> {dst_mb:.1f} MB")
        print(f"  Legacy cleaned  : {result.removed_legacy_files} (Ref-Locked: {result.protected_rel_dirs})")
        print(f"  .DS_Store clean : {result.removed_ds_store}")
        print(f"  SD Hygiene      : {result.clean_message}")
    print("=" * 72)
    return 0


def _cmd_wt_rollback(args: argparse.Namespace) -> int:
    lang = resolve_lang(args.lang)
    cfg = load_config(args.config)
    manifest = Path(args.manifest).expanduser().resolve() if args.manifest else cfg.wavetables.manifest_file
    removed, restored = rollback_wavetables(manifest, dry_run=args.dry_run)
    if args.dry_run:
        print(
            tr(
                lang,
                f"[Dry-Run] Would remove {removed} organized files and restore {restored} original files from backup.",
                f"[Dry-Run] 回滾預計移除 {removed} 個新整理檔案，並自備份還原 {restored} 個原檔。",
            )
        )
    else:
        print(
            tr(
                lang,
                f"Rollback complete: removed {removed} organized files and restored {restored} original files.",
                f"回滾完成：已移除 {removed} 個新整理檔案，並自備份還原 {restored} 個原檔。",
            )
        )
    return 0


def _cmd_multi_audit(args: argparse.Namespace) -> int:
    lang = resolve_lang(args.lang)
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
    if args.json:
        print(
            json.dumps(
                multi_audit_to_dict(
                    report,
                    clip_threshold=ms.clip_threshold,
                    large_mb_threshold=ms.large_mb_threshold,
                ),
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print_multi_audit_report(
            report,
            clip_threshold=ms.clip_threshold,
            large_mb_threshold=ms.large_mb_threshold,
            show_issues=args.show_issues,
            lang=lang,
        )
    return 0


def _cmd_multi_fix(args: argparse.Namespace) -> int:
    lang = resolve_lang(args.lang)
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
    print(
        tr(lang, "Multi Player Phase 1 Repair", "Multi Player Phase 1 急救修復")
        + (" (Dry-Run)" if res.dry_run else " — Complete!")
    )
    print("=" * 72)
    print(f"ASCII / symbol fixes : {res.renamed_count}")
    print(f"Peak -1.0 dBFS fixes : {res.peak_fixed_count}")
    print(f"Ref-Locked skipped   : {len(res.skipped_ref_locked_clip)} {res.skipped_ref_locked_clip}")
    if res.backup_dir:
        print(f"Cold backup dir      : {res.backup_dir}")
    if res.manifest_path:
        print(f"Fix manifest         : {res.manifest_path}")
    print(f"SD Hygiene           : {res.clean_message}")
    return 0


def _cmd_multi_organize(args: argparse.Namespace) -> int:
    lang = resolve_lang(args.lang)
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
    print(
        tr(lang, "Multi Player Organization", "Multi Player Phase 2 方案 A 分類整理")
        + (" (Dry-Run)" if res.dry_run else " — Complete!")
    )
    print("=" * 72)
    print(f"Moved instruments    : {res.moved_count}")
    print(f"Ref-Locked in place  : {len(res.ref_locked_kept)}")
    print("Target folder distribution:")
    for folder, cnt in res.folder_counts.items():
        print(f"  - {folder:<32}: {cnt:>3}")
    if res.manifest_path:
        print(f"Migration manifest   : {res.manifest_path}")
    print(f"SD Hygiene           : {res.clean_message}")
    return 0


def _cmd_multi_rollback(args: argparse.Namespace) -> int:
    lang = resolve_lang(args.lang)
    cfg = load_config(args.config)
    cnt = rollback_multisample_moves(cfg.multisample.migration_manifest_file, dry_run=args.dry_run)
    if args.dry_run:
        print(tr(lang, f"[Dry-Run] Would restore {cnt} Multi-sampled Instruments.", f"[Dry-Run] 預計還原 {cnt} 組 Multi-sampled Instruments。"))
    else:
        print(tr(lang, f"Restored {cnt} Multi-sampled Instruments to original top-level paths.", f"已還原 {cnt} 組 Multi-sampled Instruments 至原頂層路徑。"))
    return 0


def _cmd_grainer_curate(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    gr = cfg.grainer
    user_root = Path(args.user_root).expanduser().resolve() if args.user_root else gr.user_root
    src_root = Path(args.source).expanduser().resolve() if args.source else gr.source_library_root
    ss_dir = Path(args.single_samples_dir).expanduser().resolve() if args.single_samples_dir else gr.single_samples_dir
    plan, res = curate_grainer_library(
        user_root=user_root,
        source_library_root=src_root,
        single_samples_dir=ss_dir,
        manifest_path=gr.manifest_file,
        dry_run=args.dry_run,
        clean_sd=not args.no_dot_clean,
    )
    print("=" * 72)
    print("Grainer Curation (48kHz / 24-bit / -1.0 dBFS)" + (" (Dry-Run)" if res.dry_run else " — Complete!"))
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
    src_root = Path(args.source).expanduser().resolve() if args.source else sg.source_library_root
    ss_dir = Path(args.single_samples_dir).expanduser().resolve() if args.single_samples_dir else sg.single_samples_dir
    plan, res = curate_single_player_library(
        source_library_root=src_root,
        single_samples_dir=ss_dir,
        backup_root=sg.backup_root,
        manifest_path=sg.manifest_file,
        dry_run=args.dry_run,
        clean_sd=not args.no_dot_clean,
    )
    print("=" * 72)
    print("Single Player & Stretcher Curation" + (" (Dry-Run)" if res.dry_run else " — Complete!"))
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


def _cmd_single_rollback(args: argparse.Namespace) -> int:
    lang = resolve_lang(args.lang)
    cfg = load_config(args.config)
    manifest = Path(args.manifest).expanduser().resolve() if args.manifest else cfg.singles.manifest_file
    removed, restored = rollback_single_player_curation(manifest, dry_run=args.dry_run)
    if args.dry_run:
        print(
            tr(
                lang,
                f"[Dry-Run] Would remove {removed} curated Single Player files and restore {restored} Basses backup files.",
                f"[Dry-Run] 預計移除 {removed} 個 Single Player 新增檔，並還原 {restored} 個 Basses 備份檔。",
            )
        )
    else:
        print(
            tr(
                lang,
                f"Rollback complete: removed {removed} curated files and restored {restored} Basses backup files.",
                f"回滾完成：已移除 {removed} 個新增檔，並還原 {restored} 個 Basses 備份檔。",
            )
        )
    return 0


def _cmd_init(args: argparse.Namespace) -> int:
    cfg_path = Path(args.config).expanduser().resolve()
    example_path = cfg_path.parent / "config.example.toml"
    if not example_path.is_file():
        example_path = Path(__file__).resolve().parents[2] / "config.example.toml"
    sd_root = Path(args.sd_root) if getattr(args, "sd_root", None) else None
    return run_init(cfg_path, example_path, force=args.force, sd_root=sd_root)


def _cmd_doctor(args: argparse.Namespace) -> int:
    return run_doctor(Path(args.config).expanduser().resolve())


def _cmd_web(args: argparse.Namespace) -> int:
    return launch_web_workbench(
        Path(args.config),
        port=args.port,
        open_browser=not args.no_browser,
        lang=args.lang,
    )


def _cmd_demo(args: argparse.Namespace) -> int:
    lang = resolve_lang(args.lang)
    sandbox_dir = Path(args.dir).expanduser().resolve()
    cfg_path = create_demo_sandbox(sandbox_dir)
    print(f"[demo] Created synthetic Tonverk sandbox at: {sandbox_dir}")
    print(f"[demo] Sandbox config: {cfg_path}\n")

    cfg = load_config(cfg_path)
    entries, classifier, report = _run_pipeline(cfg)
    print_preview_report(cfg, entries, classifier, report, lang=lang)

    wt_rep = audit_wavetables(cfg.wavetables.user_root, cfg.wavetables.wavetables_dir)
    print()
    print_wt_audit_report(wt_rep, lang=lang)

    ms_rep = audit_multisamples(cfg.multisample.user_root, cfg.multisample.multi_dir)
    print()
    print_multi_audit_report(
        ms_rep,
        clip_threshold=cfg.multisample.clip_threshold,
        large_mb_threshold=cfg.multisample.large_mb_threshold,
        show_issues=True,
        lang=lang,
    )
    print(f"\n[demo] Safe to inspect or delete `{sandbox_dir}` anytime.")
    print("-" * 72)
    print("Works alongside Overlook & elmconv as your read-only SD card auditor,")
    print("macOS ._* ghost cleaner, and non-destructive normalizer (MIT, unofficial).")
    print("  • Source & Releases : https://github.com/wannaplaymusic/tonverk-sample-manager")
    print("  • Full User Manual  : docs/USER_MANUAL.md (EN) | docs/USER_MANUAL.zh-TW.md (繁中) | docs/USER_MANUAL.ja.md (日本語)")
    print("-" * 72)
    return 0


def _add_common_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("-c", "--config", type=Path, default=_default_config_path(), help="Path to config.toml")
    parser.add_argument("--source", help="Override raw sample library root directory")
    parser.add_argument("--output", help="Override .eldrum Drum Sets output directory")
    parser.add_argument(
        "--mode",
        choices=["by_type", "gradient"],
        help="Packing mode: 'by_type' (classic) or 'gradient' (acoustic left->right sets)",
    )
    parser.add_argument(
        "--axes",
        help="Comma-separated gradient axes for --mode gradient (e.g. 'decay,bright' or 'decay')",
    )
    parser.add_argument("--genre", action="append", help="Filter to specific genre(s), repeatable")
    parser.add_argument("--remainder", choices=["include", "skip"], help="Policy for partial (<8) kits")
    parser.add_argument("--min-partial", type=int, help="Minimum samples required for partial kit (1..8)")
    parser.add_argument("--path-mode", choices=["relative_to_output", "prefix_override"], help="Sample path mode")
    parser.add_argument("--prefix", help="Custom sample path prefix for prefix_override mode")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--group-by-genre", action="store_true", help="Group output .eldrum files by genre subfolder")
    group.add_argument("--flat", action="store_true", help="Write all .eldrum files flat into output directory")
    parser.add_argument("--no-loop-filter", action="store_true", help="Disable 4-signal One-Shot vs Loop filter")
    parser.add_argument("--no-dedup", action="store_true", help="Disable SHA-256 duplicate removal")
    parser.add_argument("--overwrite", choices=["backup", "overwrite", "skip"], help="Overwrite policy")
    parser.add_argument("--no-dot-clean", action="store_true", help="Skip macOS ._* ghost cleanup after export")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tonverk-mgr",
        description=(
            "Tonverk Sample Manager — Zero-dependency CLI for Elektron Tonverk SD Cards\n"
            "  Getting Started : web | init | doctor | demo\n"
            "  Subtracks Drums : inspect-genres | preview | build | validate | scan\n"
            "  Wavefinder WT   : wt-audit | wt-organize | wt-rollback\n"
            "  Multi Player    : multi-audit | multi-fix | multi-organize | multi-rollback\n"
            "  Grainer & Single: grainer-curate | single-curate | single-rollback | clean-sd"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("-V", "--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--lang",
        choices=["en", "zh-TW", "ja"],
        default=None,
        help="CLI output language: en, zh-TW, or ja (default: en, or TONVERK_LANG env var)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # web / init / doctor / demo
    p_web = sub.add_parser(
        "web",
        help="Launch the zero-dependency Local Web Workbench in your browser (127.0.0.1)",
    )
    p_web.add_argument("-c", "--config", type=Path, default=_default_config_path())
    p_web.add_argument("--port", type=int, default=0, help="Local port (default: 0 = auto free port)")
    p_web.add_argument("--no-browser", action="store_true", help="Do not auto-open the system browser")
    p_web.set_defaults(func=_cmd_web)

    p_init = sub.add_parser("init", help="Create config.toml from config.example.toml (auto-detects Tonverk SD card)")
    p_init.add_argument("-c", "--config", type=Path, default=_default_config_path())
    p_init.add_argument("--sd-root", type=Path, default=None, help="Explicit Tonverk SD card root path (e.g. E:/ or /Volumes/TONVERK)")
    p_init.add_argument("--force", action="store_true", help="Overwrite existing config.toml")
    p_init.set_defaults(func=_cmd_init)

    p_doc = sub.add_parser("doctor", help="Check Python, config.toml, SD card mount, ffmpeg, and PySide6")
    p_doc.add_argument("-c", "--config", type=Path, default=_default_config_path())
    p_doc.set_defaults(func=_cmd_doctor)

    p_demo = sub.add_parser("demo", help="Create a safe synthetic sandbox SD card and run read-only previews")
    p_demo.add_argument("--dir", default="./sandbox_tonverk", help="Sandbox output directory")
    p_demo.set_defaults(func=_cmd_demo)

    # preview / inspect-genres / scan / build / validate
    p_preview = sub.add_parser("preview", help="Dry-run preview of drum kits, loop isolation, and sample .eldrum output")
    _add_common_args(p_preview)
    p_preview.add_argument("--show-files", action="store_true", help="Show all 8 slots per kit")
    p_preview.add_argument("--show-unclassified", action="store_true", help="Show sample of unclassified files")
    p_preview.add_argument("--show-sample-toml", action="store_true", help="Print first kit .eldrum TOML preview")
    p_preview.set_defaults(func=_cmd_preview)

    p_genres = sub.add_parser("inspect-genres", help="Inspect top-level and container folder genre mappings")
    p_genres.add_argument("-c", "--config", type=Path, default=_default_config_path())
    p_genres.add_argument("--source", help="Override sample library root directory")
    p_genres.set_defaults(func=_cmd_inspect_genres)

    p_scan = sub.add_parser("scan", help="Scan sample library and export catalog JSON")
    p_scan.add_argument("-c", "--config", type=Path, default=_default_config_path())
    p_scan.add_argument("--source", help="Override sample library root directory")
    p_scan.add_argument("--catalog", help="Output catalog JSON path")
    p_scan.set_defaults(func=_cmd_scan)

    p_build = sub.add_parser("build", help="Generate Tonverk .eldrum drum kit files")
    _add_common_args(p_build)
    p_build.add_argument("--dry-run", action="store_true", help="Preview without writing files")
    p_build.add_argument("--show-files", action="store_true", help="Show slot files with --dry-run")
    p_build.add_argument("--save-catalog", action="store_true", help="Also write catalog.json")
    p_build.set_defaults(func=_cmd_build)

    p_val = sub.add_parser("validate", help="Validate .eldrum sample links, TOML syntax, and macOS ._* ghost files")
    p_val.add_argument("-c", "--config", type=Path, default=_default_config_path())
    p_val.add_argument("--output", help="Override Drum Sets directory to validate")
    p_val.add_argument("--json", action="store_true", help="Emit machine-readable JSON report")
    p_val.set_defaults(func=_cmd_validate)

    # clean-sd
    p_clean = sub.add_parser("clean-sd", help="Audit & clean macOS ghost files (._*, .DS_Store, __MACOSX) with optional --all & --eject")
    p_clean.add_argument("-c", "--config", type=Path, default=_default_config_path())
    p_clean.add_argument("--output", help="Clean a single target directory")
    p_clean.add_argument("--all", action="store_true", help="Clean the entire Tonverk SD card (preserves .system/)")
    p_clean.add_argument("--root", help="Explicit SD card root path (enables full-card mode)")
    p_clean.add_argument("--dry-run", action="store_true", help="Read-only audit without deleting files")
    p_clean.add_argument("--keep-ds-store", action="store_true", help="Clean ._* and __MACOSX only (keep .DS_Store)")
    p_clean.add_argument("--eject", action="store_true", help="Flush buffers and safely eject volume after verified clean")
    p_clean.add_argument("--json", action="store_true", help="Emit machine-readable JSON report")
    p_clean.set_defaults(func=_cmd_clean_sd)

    # Wavefinder wavetables
    p_wta = sub.add_parser("wt-audit", help="Read-only audit of Wavefinder wavetables, missing _wt512r suffixes, and Ref-Locks")
    p_wta.add_argument("-c", "--config", type=Path, default=_default_config_path())
    p_wta.add_argument("--user-root", help="Override Tonverk User root directory")
    p_wta.add_argument("--wavetables-dir", help="Override Wavetables directory")
    p_wta.add_argument("--max-frames", type=int, help="Max normalized frames (default: 64)")
    p_wta.add_argument("--no-normalize", action="store_true")
    p_wta.add_argument("--no-raw-512", action="store_true")
    p_wta.add_argument("--scan-entire-user", action="store_true", help="Also scan non-Wavetables User folders (excludes Projects/Multi-sampled)")
    p_wta.add_argument("--show-files", action="store_true")
    p_wta.add_argument("--json", action="store_true", help="Emit machine-readable JSON report")
    p_wta.set_defaults(func=_cmd_wt_audit)

    p_wto = sub.add_parser("wt-organize", help="Backup, zero-SRC normalize (<=64f / 48kHz / 32f), and organize Wavefinder wavetables")
    p_wto.add_argument("-c", "--config", type=Path, default=_default_config_path())
    p_wto.add_argument("--user-root", help="Override Tonverk User root directory")
    p_wto.add_argument("--wavetables-dir", help="Override Wavetables directory")
    p_wto.add_argument("--backup-root", help="Override local cold backup root")
    p_wto.add_argument("--manifest", help="Override migration manifest JSON path")
    p_wto.add_argument("--max-frames", type=int, help="Max normalized frames (default: 64)")
    p_wto.add_argument("--dry-run", action="store_true")
    p_wto.add_argument("--no-normalize", action="store_true")
    p_wto.add_argument("--no-raw-512", action="store_true")
    p_wto.add_argument("--no-cleanup-legacy", action="store_true")
    p_wto.add_argument("--no-dot-clean", action="store_true")
    p_wto.add_argument("--scan-entire-user", action="store_true")
    p_wto.add_argument("--show-files", action="store_true")
    p_wto.set_defaults(func=_cmd_wt_organize)

    p_wtr = sub.add_parser("wt-rollback", help="Restore Wavetables directory from local cold backup using manifest")
    p_wtr.add_argument("-c", "--config", type=Path, default=_default_config_path())
    p_wtr.add_argument("--manifest", help="Migration manifest JSON path")
    p_wtr.add_argument("--dry-run", action="store_true")
    p_wtr.set_defaults(func=_cmd_wt_rollback)

    # Multi Player
    p_ma = sub.add_parser("multi-audit", help="Audit Multi Player (.elmulti) Unicode links, clipping, OS 1.5.2 RAM footprint, and Ref-Locks")
    p_ma.add_argument("-c", "--config", type=Path, default=_default_config_path())
    p_ma.add_argument("--user-root", help="Override Tonverk User root directory")
    p_ma.add_argument("--multi-dir", help="Override Multi-sampled Instruments directory")
    p_ma.add_argument("--show-issues", action="store_true", help="Print all flagged instruments")
    p_ma.add_argument("--json", action="store_true", help="Emit machine-readable JSON report")
    p_ma.set_defaults(func=_cmd_multi_audit)

    p_mf = sub.add_parser("multi-fix", help="Backup and repair Multi Player NFC/NFD names (single & multi-WAV), symbols, and -1.0 dBFS peaks")
    p_mf.add_argument("-c", "--config", type=Path, default=_default_config_path())
    p_mf.add_argument("--user-root", help="Override Tonverk User root directory")
    p_mf.add_argument("--multi-dir", help="Override Multi-sampled Instruments directory")
    p_mf.add_argument("--dry-run", action="store_true")
    p_mf.add_argument("--no-ascii", action="store_true")
    p_mf.add_argument("--no-clip", action="store_true")
    p_mf.add_argument("--include-ref-locked-clip", action="store_true")
    p_mf.add_argument("--no-dot-clean", action="store_true")
    p_mf.set_defaults(func=_cmd_multi_fix)

    p_mo = sub.add_parser("multi-organize", help="Organize unreferenced Multi Player instruments while Ref-Locking project dependencies")
    p_mo.add_argument("-c", "--config", type=Path, default=_default_config_path())
    p_mo.add_argument("--user-root", help="Override Tonverk User root directory")
    p_mo.add_argument("--multi-dir", help="Override Multi-sampled Instruments directory")
    p_mo.add_argument("--dry-run", action="store_true")
    p_mo.add_argument("--no-dot-clean", action="store_true")
    p_mo.set_defaults(func=_cmd_multi_organize)

    p_mr = sub.add_parser("multi-rollback", help="Roll back Multi Player folder moves using the migration manifest")
    p_mr.add_argument("-c", "--config", type=Path, default=_default_config_path())
    p_mr.add_argument("--dry-run", action="store_true")
    p_mr.set_defaults(func=_cmd_multi_rollback)

    # Grainer & Single Player
    p_gc = sub.add_parser("grainer-curate", help="Curate & normalize (48kHz/24-bit) Grainer samples from a read-only library")
    p_gc.add_argument("-c", "--config", type=Path, default=_default_config_path())
    p_gc.add_argument("--user-root", help="Override Tonverk User root directory")
    p_gc.add_argument("--source", help="Override read-only sample library root")
    p_gc.add_argument("--single-samples-dir", help="Override User/Single Samples target directory")
    p_gc.add_argument("--dry-run", action="store_true")
    p_gc.add_argument("--no-dot-clean", action="store_true")
    p_gc.set_defaults(func=_cmd_grainer_curate)

    p_sc = sub.add_parser("single-curate", help="Curate 1-Drum hits / 2-Tonal/Leads / 5-Loops and normalize Basses to 48kHz")
    p_sc.add_argument("-c", "--config", type=Path, default=_default_config_path())
    p_sc.add_argument("--source", help="Override read-only sample library root")
    p_sc.add_argument("--single-samples-dir", help="Override User/Single Samples target directory")
    p_sc.add_argument("--dry-run", action="store_true")
    p_sc.add_argument("--no-dot-clean", action="store_true")
    p_sc.set_defaults(func=_cmd_single_curate)

    p_sr = sub.add_parser("single-rollback", help="Undo Single Player curation and restore 2-Tonal/Basses from local backup")
    p_sr.add_argument("-c", "--config", type=Path, default=_default_config_path())
    p_sr.add_argument("--manifest", help="Single Player curation manifest JSON path")
    p_sr.add_argument("--dry-run", action="store_true")
    p_sr.set_defaults(func=_cmd_single_rollback)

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
    lang = resolve_lang(getattr(args, "lang", None))
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print(
            f"\n{tr(lang, '[Cancelled by user]', '[使用者已取消操作]', '[ユーザーによりキャンセルされました]')}",
            file=sys.stderr,
        )
        return 130
    except FileNotFoundError as exc:
        msg = str(exc)
        print(f"[Error] {msg}", file=sys.stderr)
        if "config.toml" in msg:
            print(f"  {t(lang, 'cli_missing_config_hint')}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"[Error] {format_friendly_os_error(exc, lang=lang)}", file=sys.stderr)
        return 1
    except (ValueError, RuntimeError) as exc:
        print(f"[Error] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
