"""Zero-dependency stdlib HTTP server (`127.0.0.1` loopback-only) for the Local Web Workbench."""

from __future__ import annotations

import json
import secrets
import sys
import threading
import urllib.parse
import webbrowser
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from typing import Any

from .. import __version__
from ..classifier import SampleClassifier
from ..cli_reports import (
    clean_sd_to_dict,
    multi_audit_to_dict,
    validate_to_dict,
    wt_audit_to_dict,
)
from ..config import AppConfig, load_config
from ..exporters import TonverkExporter
from ..ffmpeg_bin import describe_ffmpeg_source, find_ffmpeg
from ..grainer import curate_grainer_library
from ..i18n import SUPPORTED_LANGS, load_locale, normalize_lang, resolve_lang
from ..multisample import (
    audit_multisamples,
    fix_multisamples,
    organize_multisamples,
    rollback_multisample_moves,
)
from ..onboarding import (
    create_demo_sandbox,
    detect_tonverk_sd_card,
    ensure_config_file,
    write_config_for_sd_root,
)
from ..packer import DrumKitPacker, GradientKitPacker
from ..safety import check_directory_writable, format_friendly_os_error
from ..scanner import SampleScanner, save_catalog
from ..singles import curate_single_player_library, rollback_single_player_curation
from ..validator import clean_sd_ghost_files, eject_volume, validate_eldrum_directory
from ..wav_io import ffmpeg_supports_soxr
from ..wavetables import audit_wavetables, organize_wavetables, rollback_wavetables


def _load_static_html() -> str:
    try:
        res = resources.files("tonverk_manager.web").joinpath("static", "index.html")
        return res.read_text(encoding="utf-8")
    except Exception:
        fallback = Path(__file__).resolve().parent / "static" / "index.html"
        return fallback.read_text(encoding="utf-8")


@dataclass
class WebWorkbenchState:
    """Thread-safe shared state for a single local Web Workbench session."""

    config_path: Path
    example_path: Path | None = None
    lang: str = field(default_factory=lambda: resolve_lang(detect_system=True))
    csrf_token: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    lock: threading.Lock = field(default_factory=threading.Lock)

    def load_cfg(self) -> AppConfig:
        return load_config(self.config_path)

    def allowed_audio_roots(self) -> list[Path]:
        if not self.config_path.is_file():
            return []
        try:
            cfg = self.load_cfg()
        except Exception:
            return []
        roots = [
            cfg.paths.source_root,
            cfg.paths.output_dir,
            cfg.wavetables.user_root,
            cfg.wavetables.wavetables_dir,
            cfg.multisample.multi_dir,
            cfg.grainer.source_library_root,
            cfg.grainer.single_samples_dir,
            cfg.singles.source_library_root,
            cfg.singles.single_samples_dir,
        ]
        resolved: list[Path] = []
        for r in roots:
            try:
                rp = r.expanduser().resolve()
                if rp not in resolved:
                    resolved.append(rp)
            except OSError:
                continue
        return resolved

    def is_allowed_wav(self, candidate: Path) -> bool:
        try:
            rp = candidate.expanduser().resolve()
        except OSError:
            return False
        if rp.suffix.lower() != ".wav" or not rp.is_file():
            return False
        for root in self.allowed_audio_roots():
            try:
                rp.relative_to(root)
                return True
            except ValueError:
                continue
        return False


def _run_drum_pipeline(cfg: AppConfig, mode: str | None = None, axes: str | list[str] | None = None):
    if mode in {"by_type", "gradient"}:
        cfg.packing.mode = mode
        if mode == "gradient":
            cfg.paths.output_dir = cfg.paths.resolved_gradient_output_dir()
    if axes:
        raw_list = axes if isinstance(axes, list) else str(axes).split(",")
        parsed_axes = tuple(str(a).strip().lower() for a in raw_list if str(a).strip())
        for ax in parsed_axes:
            if ax not in {"decay", "bright"}:
                raise ValueError(f"Invalid gradient axis: {ax!r} (expected 'decay' or 'bright')")
        if parsed_axes:
            cfg.packing.gradient_axes = parsed_axes
    is_gradient = cfg.packing.mode == "gradient"
    scanner = SampleScanner(cfg.scan)
    entries = scanner.scan(
        cfg.paths.source_root,
        exclude_top_folders=cfg.genre.exclude_folders,
        include_size=False,
    )
    classifier = SampleClassifier(cfg.genre, cfg.drum_classification, cfg.audio)
    classifier.classify_all(entries, analyze_audio=True, analyze_features=is_gradient)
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
    report = packer.pack(entries)
    return entries, classifier, report


def _infer_sd_root(cfg: AppConfig) -> Path:
    candidates = [
        cfg.wavetables.user_root.parent,
        cfg.paths.output_dir.parent.parent,
        cfg.paths.source_root.parent,
    ]
    for cand in candidates:
        if cand.is_dir() and (cand / "User").is_dir():
            return cand
    detected = detect_tonverk_sd_card()
    if detected is not None:
        return detected
    return candidates[0]


def _make_handler(state: WebWorkbenchState):
    class WorkbenchHandler(BaseHTTPRequestHandler):
        server_version = f"TonverkWebWorkbench/{__version__}"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            # Keep terminal quiet during normal operation.
            return

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0:
                return {}
            raw = self.rfile.read(min(length, 2_000_000))
            if not raw.strip():
                return {}
            parsed = json.loads(raw.decode("utf-8"))
            return parsed if isinstance(parsed, dict) else {}

        def _verify_csrf(self) -> bool:
            token = self.headers.get("X-Tonverk-Token", "")
            return bool(token) and secrets.compare_digest(token, state.csrf_token)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlsplit(self.path)
            route = parsed.path

            if route in {"/", "/index.html"}:
                html = (
                    _load_static_html()
                    .replace("__TONVERK_TOKEN__", state.csrf_token)
                    .replace("__TONVERK_VERSION__", __version__)
                )
                raw = html.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw)
                return

            if route == "/api/status":
                self._handle_status()
                return

            if route == "/api/audio":
                qs = urllib.parse.parse_qs(parsed.query)
                raw_path = (qs.get("path") or [""])[0]
                if not raw_path:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Missing path parameter"})
                    return
                wav_path = Path(raw_path)
                if not state.is_allowed_wav(wav_path):
                    self._send_json(
                        HTTPStatus.FORBIDDEN,
                        {"ok": False, "error": "Audio path is outside active library roots or not a WAV file."},
                    )
                    return
                try:
                    data = wav_path.read_bytes()
                except OSError as exc:
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"ok": False, "error": format_friendly_os_error(exc, wav_path, lang=state.lang)},
                    )
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": f"Unknown route: {route}"})

        def do_POST(self) -> None:  # noqa: N802
            if not self._verify_csrf():
                self._send_json(
                    HTTPStatus.FORBIDDEN,
                    {"ok": False, "error": "Missing or invalid X-Tonverk-Token header."},
                )
                return

            route = urllib.parse.urlsplit(self.path).path
            try:
                body = self._read_json_body()
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": f"Invalid JSON body: {exc}"})
                return

            req_lang = normalize_lang(body.get("lang")) if body.get("lang") else state.lang
            try:
                with state.lock:
                    result = self._dispatch_post(route, body, req_lang)
                self._send_json(HTTPStatus.OK, {"ok": True, **result})
            except FileNotFoundError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"ok": False, "error": format_friendly_os_error(exc, lang=req_lang)},
                )
            except OSError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"ok": False, "error": format_friendly_os_error(exc, lang=req_lang)},
                )
            except (ValueError, RuntimeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})

        def _handle_status(self) -> None:
            detected_sd = detect_tonverk_sd_card()
            ffmpeg_path = find_ffmpeg()
            ff_source = describe_ffmpeg_source(ffmpeg_path)
            soxr = ffmpeg_supports_soxr(ffmpeg_path) if ffmpeg_path else False

            cfg_exists = state.config_path.is_file()
            paths_info: dict[str, Any] = {}
            if cfg_exists:
                try:
                    cfg = state.load_cfg()
                    paths_info = {
                        "source_root": str(cfg.paths.source_root),
                        "source_exists": cfg.paths.source_root.is_dir(),
                        "output_dir": str(cfg.paths.output_dir),
                        "output_exists": cfg.paths.output_dir.is_dir(),
                        "user_root": str(cfg.wavetables.user_root),
                        "user_exists": cfg.wavetables.user_root.is_dir(),
                        "wavetables_dir": str(cfg.wavetables.wavetables_dir),
                        "wavetables_exists": cfg.wavetables.wavetables_dir.is_dir(),
                        "multi_dir": str(cfg.multisample.multi_dir),
                        "multi_exists": cfg.multisample.multi_dir.is_dir(),
                        "single_samples_dir": str(cfg.grainer.single_samples_dir),
                        "single_exists": cfg.grainer.single_samples_dir.is_dir(),
                        "sd_root": str(_infer_sd_root(cfg)),
                    }
                except Exception as exc:
                    paths_info = {"error": str(exc)}

            self._send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "version": __version__,
                    "platform": sys.platform,
                    "python": sys.version.split()[0],
                    "lang": state.lang,
                    "supported_langs": list(SUPPORTED_LANGS),
                    "locales": {lg: load_locale(lg) for lg in SUPPORTED_LANGS},
                    "config_path": str(state.config_path),
                    "config_exists": cfg_exists,
                    "detected_sd": str(detected_sd) if detected_sd else None,
                    "ffmpeg": {
                        "available": bool(ffmpeg_path),
                        "path": ffmpeg_path,
                        "source": ff_source,
                        "soxr": soxr,
                    },
                    "paths": paths_info,
                },
            )

        def _dispatch_post(self, route: str, body: dict[str, Any], lang: str) -> dict[str, Any]:
            if route == "/api/lang":
                state.lang = normalize_lang(body.get("lang"))
                return {"lang": state.lang}

            if route == "/api/onboarding/set-sd":
                raw_sd = str(body.get("sd_root", "")).strip()
                if not raw_sd:
                    raise ValueError("sd_root is required.")
                sd_path = Path(raw_sd).expanduser().resolve()
                if not sd_path.is_dir():
                    raise FileNotFoundError(f"SD card folder not found: {sd_path}")
                write_config_for_sd_root(state.config_path, sd_path, example_path=state.example_path)
                return {"config_path": str(state.config_path), "sd_root": str(sd_path)}

            if route == "/api/onboarding/demo":
                sandbox_dir = state.config_path.parent / "sandbox_tonverk"
                cfg_path = create_demo_sandbox(sandbox_dir)
                state.config_path = cfg_path
                return {"config_path": str(cfg_path), "sandbox_dir": str(sandbox_dir)}

            if route == "/api/drums/preview":
                cfg = state.load_cfg()
                entries, classifier, report = _run_drum_pipeline(
                    cfg, mode=body.get("mode"), axes=body.get("axes")
                )
                exporter = TonverkExporter(cfg.tonverk)
                kits_json = []
                for kit in report.kits:
                    target_path = exporter.target_path(kit, cfg.paths.output_dir)
                    toml_text = exporter.render(kit, target_path)
                    kits_json.append(
                        {
                            "genre": kit.genre,
                            "drum_type": kit.drum_type,
                            "kit_name": kit.name,
                            "sample_count": kit.sample_count,
                            "is_partial": kit.is_partial,
                            "target_path": str(target_path),
                            "toml_preview": toml_text,
                            "slots": [
                                {
                                    "slot": idx + 1,
                                    "pitch": slot.pitch,
                                    "filename": slot.sample.filename,
                                    "abs_path": str(slot.sample.abs_path),
                                    "duration_sec": round(slot.sample.duration_sec or 0.0, 3),
                                    "effective_decay_sec": (
                                        round(slot.sample.effective_decay_sec, 3)
                                        if slot.sample.effective_decay_sec is not None
                                        else None
                                    ),
                                    "brightness_hz": (
                                        round(slot.sample.brightness_hz, 1)
                                        if slot.sample.brightness_hz is not None
                                        else None
                                    ),
                                }
                                for idx, slot in enumerate(kit.slots)
                            ],
                        }
                    )
                return {
                    "mode": cfg.packing.mode,
                    "axes": list(cfg.packing.gradient_axes),
                    "output_dir": str(cfg.paths.output_dir),
                    "total_scanned": len(entries),
                    "kits_count": len(report.kits),
                    "loops_isolated": len(report.loop_samples),
                    "duplicates_removed": len(report.duplicate_samples),
                    "unclassified": len(report.unclassified_samples),
                    "genres": classifier.summarize_folder_genres(entries),
                    "kits": kits_json,
                }

            if route == "/api/drums/build":
                dry_run = bool(body.get("dry_run", True))
                save_cat = bool(body.get("save_catalog", False))
                cfg = state.load_cfg()
                entries, _classifier, report = _run_drum_pipeline(
                    cfg, mode=body.get("mode"), axes=body.get("axes")
                )
                if not dry_run:
                    ok, msg = check_directory_writable(cfg.paths.output_dir, lang=lang)
                    if not ok:
                        raise RuntimeError(msg)
                exporter = TonverkExporter(cfg.tonverk)
                results = exporter.export_all(
                    report.kits,
                    cfg.paths.output_dir,
                    dry_run=dry_run,
                    overwrite_policy=cfg.tonverk.overwrite_policy,
                )
                if save_cat and not dry_run:
                    save_catalog(entries, cfg.paths.catalog_file, cfg.paths.source_root)
                return {
                    "mode": cfg.packing.mode,
                    "axes": list(cfg.packing.gradient_axes),
                    "dry_run": dry_run,
                    "kits_total": len(report.kits),
                    "written": sum(1 for r in results if r.written),
                    "skipped": sum(1 for r in results if r.status == "skipped_exists"),
                    "output_dir": str(cfg.paths.output_dir),
                }

            if route == "/api/drums/validate":
                cfg = state.load_cfg()
                target_dir = (
                    cfg.paths.resolved_gradient_output_dir()
                    if body.get("mode") == "gradient"
                    else cfg.paths.output_dir
                )
                rep = validate_eldrum_directory(target_dir)
                return validate_to_dict(str(target_dir), rep)

            if route == "/api/wavetables/audit":
                cfg = state.load_cfg()
                wt = cfg.wavetables
                rep = audit_wavetables(
                    wt.user_root,
                    wt.wavetables_dir,
                    normalize=wt.normalize,
                    max_frames=wt.max_frames,
                    include_raw_512=wt.include_raw_512,
                    extra_protected_dirs=wt.extra_protected_dirs,
                )
                return wt_audit_to_dict(rep)

            if route == "/api/wavetables/organize":
                dry_run = bool(body.get("dry_run", True))
                cfg = state.load_cfg()
                wt = cfg.wavetables
                if not dry_run:
                    ok, msg = check_directory_writable(wt.wavetables_dir, lang=lang)
                    if not ok:
                        raise RuntimeError(msg)
                rep, res = organize_wavetables(
                    wt.user_root,
                    wt.wavetables_dir,
                    backup_root=wt.backup_root,
                    manifest_path=wt.manifest_file,
                    dry_run=dry_run,
                    normalize=wt.normalize,
                    max_frames=wt.max_frames,
                    target_sample_rate=wt.target_sample_rate,
                    include_raw_512=wt.include_raw_512,
                    cleanup_legacy=wt.cleanup_legacy,
                    clean_sd=cfg.tonverk.clean_appledouble,
                    extra_protected_dirs=wt.extra_protected_dirs,
                )
                return {
                    "dry_run": res.dry_run,
                    "written_count": res.written_count,
                    "normalized_count": res.normalized_count,
                    "skipped_duplicates": res.skipped_duplicates,
                    "removed_legacy_files": res.removed_legacy_files,
                    "protected_rel_dirs": list(res.protected_rel_dirs),
                    "backup_dir": str(res.backup_dir) if res.backup_dir else None,
                    "clean_message": res.clean_message,
                    "audit": wt_audit_to_dict(rep),
                }

            if route == "/api/wavetables/rollback":
                dry_run = bool(body.get("dry_run", True))
                cfg = state.load_cfg()
                removed, restored = rollback_wavetables(cfg.wavetables.manifest_file, dry_run=dry_run)
                return {"dry_run": dry_run, "removed": removed, "restored": restored}

            if route == "/api/multisample/audit":
                cfg = state.load_cfg()
                ms = cfg.multisample
                rep = audit_multisamples(
                    ms.user_root,
                    ms.multi_dir,
                    clip_threshold=ms.clip_threshold,
                    large_mb_threshold=ms.large_mb_threshold,
                )
                return multi_audit_to_dict(
                    rep,
                    clip_threshold=ms.clip_threshold,
                    large_mb_threshold=ms.large_mb_threshold,
                )

            if route == "/api/multisample/fix":
                dry_run = bool(body.get("dry_run", True))
                cfg = state.load_cfg()
                ms = cfg.multisample
                if not dry_run:
                    ok, msg = check_directory_writable(ms.multi_dir, lang=lang)
                    if not ok:
                        raise RuntimeError(msg)
                _rep, res = fix_multisamples(
                    ms.user_root,
                    ms.multi_dir,
                    backup_root=ms.backup_root,
                    manifest_path=ms.fix_manifest_file,
                    dry_run=dry_run,
                    clip_threshold=ms.clip_threshold,
                    skip_ref_locked_clip=ms.skip_ref_locked_clip,
                )
                return {
                    "dry_run": res.dry_run,
                    "renamed_count": res.renamed_count,
                    "peak_fixed_count": res.peak_fixed_count,
                    "skipped_ref_locked_clip": list(res.skipped_ref_locked_clip),
                    "backup_dir": str(res.backup_dir) if res.backup_dir else None,
                    "clean_message": res.clean_message,
                }

            if route == "/api/multisample/organize":
                dry_run = bool(body.get("dry_run", True))
                cfg = state.load_cfg()
                ms = cfg.multisample
                if not dry_run:
                    ok, msg = check_directory_writable(ms.multi_dir, lang=lang)
                    if not ok:
                        raise RuntimeError(msg)
                _rep, res = organize_multisamples(
                    ms.user_root,
                    ms.multi_dir,
                    manifest_path=ms.migration_manifest_file,
                    dry_run=dry_run,
                )
                return {
                    "dry_run": res.dry_run,
                    "moved_count": res.moved_count,
                    "ref_locked_kept": list(res.ref_locked_kept),
                    "folder_counts": dict(res.folder_counts),
                    "clean_message": res.clean_message,
                }

            if route == "/api/multisample/rollback":
                dry_run = bool(body.get("dry_run", True))
                cfg = state.load_cfg()
                cnt = rollback_multisample_moves(cfg.multisample.migration_manifest_file, dry_run=dry_run)
                return {"dry_run": dry_run, "restored": cnt}

            if route == "/api/grainer/curate":
                dry_run = bool(body.get("dry_run", True))
                cfg = state.load_cfg()
                gr = cfg.grainer
                if not dry_run:
                    ok, msg = check_directory_writable(gr.single_samples_dir, lang=lang)
                    if not ok:
                        raise RuntimeError(msg)
                plan, res = curate_grainer_library(
                    user_root=gr.user_root,
                    source_library_root=gr.source_library_root,
                    single_samples_dir=gr.single_samples_dir,
                    manifest_path=gr.manifest_file,
                    dry_run=dry_run,
                )
                return {
                    "dry_run": res.dry_run,
                    "selected_total": len(plan.selected),
                    "duplicates_skipped": plan.duplicates_skipped,
                    "bucket_selected": dict(plan.bucket_selected),
                    "written_count": res.written_count,
                    "failed_count": res.failed_count,
                    "clean_message": res.clean_message,
                }

            if route == "/api/singles/curate":
                dry_run = bool(body.get("dry_run", True))
                cfg = state.load_cfg()
                sg = cfg.singles
                if not dry_run:
                    ok, msg = check_directory_writable(sg.single_samples_dir, lang=lang)
                    if not ok:
                        raise RuntimeError(msg)
                plan, res = curate_single_player_library(
                    source_library_root=sg.source_library_root,
                    single_samples_dir=sg.single_samples_dir,
                    backup_root=sg.backup_root,
                    manifest_path=sg.manifest_file,
                    dry_run=dry_run,
                )
                return {
                    "dry_run": res.dry_run,
                    "planned_total": len(plan.items),
                    "duplicates_skipped": plan.duplicates_skipped,
                    "bucket_counts": dict(plan.bucket_counts),
                    "written_count": res.written_count,
                    "failed_count": res.failed_count,
                    "relocated_basses_loops": res.relocated_basses_loops,
                    "clean_message": res.clean_message,
                }

            if route == "/api/singles/rollback":
                dry_run = bool(body.get("dry_run", True))
                cfg = state.load_cfg()
                removed, restored = rollback_single_player_curation(
                    cfg.singles.manifest_file, dry_run=dry_run
                )
                return {"dry_run": dry_run, "removed": removed, "restored": restored}

            if route == "/api/clean-sd":
                dry_run = bool(body.get("dry_run", True))
                full_card = bool(body.get("all", True))
                do_eject = bool(body.get("eject", False)) and not dry_run
                cfg = state.load_cfg()
                target = _infer_sd_root(cfg) if full_card else cfg.paths.output_dir
                res = clean_sd_ghost_files(target, dry_run=dry_run, include_ds_store=True)
                out = clean_sd_to_dict(res, include_ds=True, scope=("full_sd" if full_card else "output_dir"))
                if do_eject:
                    e_ok, e_msg = eject_volume(target)
                    out["eject"] = {"ok": e_ok, "message": e_msg}
                return out

            raise ValueError(f"Unknown API endpoint: {route}")

    return WorkbenchHandler


def create_web_server(
    config_path: Path,
    *,
    port: int = 0,
    lang: str | None = None,
) -> tuple[ThreadingHTTPServer, WebWorkbenchState, str]:
    """Create a loopback-only (`127.0.0.1`) ThreadingHTTPServer without starting its loop."""
    cfg_path = config_path.expanduser().resolve()
    example_path = cfg_path.parent / "config.example.toml"
    if not example_path.is_file():
        repo_ex = Path(__file__).resolve().parents[3] / "config.example.toml"
        example_path = repo_ex if repo_ex.is_file() else None

    # Auto-create config.toml silently if a Tonverk SD card is already mounted.
    if not cfg_path.is_file():
        ensure_config_file(cfg_path, example_path=example_path)

    state = WebWorkbenchState(
        config_path=cfg_path,
        example_path=example_path,
        lang=resolve_lang(lang, detect_system=True),
    )
    server = ThreadingHTTPServer(("127.0.0.1", port), _make_handler(state))
    actual_port = server.server_address[1]
    url = f"http://127.0.0.1:{actual_port}/"
    return server, state, url


def launch_web_workbench(
    config_path: Path,
    *,
    port: int = 0,
    open_browser: bool = True,
    lang: str | None = None,
) -> int:
    """Start the Local Web Workbench and optionally open the system default browser."""
    server, _state, url = create_web_server(config_path, port=port, lang=lang)
    print("=" * 72)
    print(f"Tonverk Sample Manager v{__version__} — Local Web Workbench (100% Offline)")
    print(f"  URL  : {url}")
    print("  Bind : 127.0.0.1 (loopback only — zero network exposure)")
    print("  Stop : Press Ctrl+C in this window to quit")
    print("=" * 72)

    if open_browser:
        threading.Timer(0.35, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[Web Workbench] Stopped cleanly.")
    finally:
        server.server_close()
    return 0
