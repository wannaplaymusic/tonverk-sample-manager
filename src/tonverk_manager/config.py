"""Configuration loader for config.toml (stdlib tomllib, zero external deps)."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .models import SlotSpec

DEFAULT_SLOTS: tuple[SlotSpec, ...] = (
    SlotSpec(60, 60.0),
    SlotSpec(62, 62.0),
    SlotSpec(64, 64.0),
    SlotSpec(65, 65.0),
    SlotSpec(67, 67.0),
    SlotSpec(69, 69.0),
    SlotSpec(71, 71.0),
    SlotSpec(72, 72.0),
)


@dataclass
class PathsConfig:
    source_root: Path
    output_dir: Path
    catalog_file: Path
    gradient_output_dir: Path | None = None

    def resolved_gradient_output_dir(self) -> Path:
        return self.gradient_output_dir or (self.output_dir / "Gradient Sets")


@dataclass
class ScanConfig:
    extensions: tuple[str, ...] = (".wav",)
    recursive: bool = True
    ignore_hidden: bool = True
    ignore_dirs: tuple[str, ...] = ("__MACOSX", ".git", ".Trash")


@dataclass
class GenreConfig:
    exclude_folders: set[str] = field(default_factory=set)
    container_folders: set[str] = field(default_factory=set)
    strip_suffix_words: tuple[str, ...] = (
        "Pack",
        "Kit",
        "Vol",
        "Volume",
        "Collection",
        "Bundle",
        "Series",
        "Edition",
        "Samples",
        "Sample",
    )
    overrides: dict[str, str] = field(default_factory=dict)
    aliases: dict[str, str] = field(default_factory=dict)
    reroute_generic_genres: set[str] = field(
        default_factory=lambda: {"kits", "individual hits", "shaker", "drum"}
    )
    subpath_genre_rules: dict[str, tuple[str, ...]] = field(default_factory=dict)


@dataclass
class AudioAnalysisConfig:
    filter_loops: bool = True
    deduplicate: bool = True
    enable_envelope_analysis: bool = True
    default_max_oneshot_sec: float = 2.5
    cymbal_max_oneshot_sec: float = 6.5


@dataclass
class DrumRule:
    category: str
    keywords: tuple[str, ...]


@dataclass
class DrumClassificationConfig:
    check_subfolders: bool = True
    word_boundary: bool = True
    rules: tuple[DrumRule, ...] = ()


@dataclass
class PackingConfig:
    mode: str = "by_type"  # "by_type" | "gradient"
    slots_per_kit: int = 8
    remainder_policy: str = "include"  # "include" | "skip"
    min_samples_for_partial: int = 1
    kit_name_template: str = "{genre} {drum_type}-{index:02d}"
    gradient_axes: tuple[str, ...] = ("decay", "bright")
    gradient_drum_axes: dict[str, tuple[str, ...]] = field(default_factory=dict)
    gradient_kit_name_template: str = "{genre} {drum_type}-{axis}-{index:02d}"


@dataclass
class TonverkConfig:
    file_extension: str = ".eldrum"
    version: int = 0
    velocity: float = 1.0
    strategy: str = "Forward"
    group_output_by_genre: bool = True
    path_mode: str = "relative_to_output"  # "relative_to_output" | "prefix_override"
    sample_path_prefix: str = "../../Samples"
    overwrite_policy: str = "backup"  # "backup" | "overwrite" | "skip"
    clean_appledouble: bool = True
    slots: tuple[SlotSpec, ...] = DEFAULT_SLOTS


@dataclass
class WavetablesConfig:
    user_root: Path = Path("/Volumes/TONVERK/User")
    wavetables_dir: Path = Path("/Volumes/TONVERK/User/Wavetables")
    backup_root: Path = Path("./backups")
    manifest_file: Path = Path("./output/wavetables_migration_manifest.json")
    normalize: bool = True
    max_frames: int = 64
    target_sample_rate: int = 48000
    include_raw_512: bool = True
    cleanup_legacy: bool = True
    extra_protected_dirs: tuple[str, ...] = ()


@dataclass
class MultisampleConfig:
    user_root: Path = Path("/Volumes/TONVERK/User")
    multi_dir: Path = Path("/Volumes/TONVERK/User/Multi-sampled Instruments")
    backup_root: Path = Path("./backups")
    fix_manifest_file: Path = Path("./output/multisample_fix_manifest.json")
    migration_manifest_file: Path = Path("./output/multisample_migration_manifest.json")
    clip_threshold: float = 1.05
    large_mb_threshold: float = 128.0
    skip_ref_locked_clip: bool = True


@dataclass
class GrainerConfig:
    user_root: Path = Path("/Volumes/TONVERK/User")
    source_library_root: Path = Path("/Volumes/TONVERK/Samples")
    single_samples_dir: Path = Path("/Volumes/TONVERK/User/Single Samples")
    manifest_file: Path = Path("./output/grainer_curation_manifest.json")

    @property
    def uncler_m_root(self) -> Path:
        """Deprecated alias kept for backward compatibility."""
        return self.source_library_root


@dataclass
class SinglesConfig:
    source_library_root: Path = Path("/Volumes/TONVERK/Samples")
    single_samples_dir: Path = Path("/Volumes/TONVERK/User/Single Samples")
    backup_root: Path = Path("./backups")
    manifest_file: Path = Path("./output/single_player_curation_manifest.json")

    @property
    def uncler_m_root(self) -> Path:
        """Deprecated alias kept for backward compatibility."""
        return self.source_library_root


@dataclass
class AppConfig:
    paths: PathsConfig
    scan: ScanConfig
    genre: GenreConfig
    audio: AudioAnalysisConfig
    drum_classification: DrumClassificationConfig
    packing: PackingConfig
    tonverk: TonverkConfig
    wavetables: WavetablesConfig = field(default_factory=WavetablesConfig)
    multisample: MultisampleConfig = field(default_factory=MultisampleConfig)
    grainer: GrainerConfig = field(default_factory=GrainerConfig)
    singles: SinglesConfig = field(default_factory=SinglesConfig)
    config_path: Path | None = None


def load_config(config_path: str | Path) -> AppConfig:
    """Load and validate configuration from a TOML file."""
    path = Path(config_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Config file not found: {path}")

    with path.open("rb") as f:
        raw = tomllib.load(f)

    base_dir = path.parent

    def _resolve_path(value: str) -> Path:
        p = Path(value).expanduser()
        # Keep POSIX-style rooted paths (e.g. "/Volumes/...") as-is even on Windows so they don't join base_dir
        if p.is_absolute() or value.startswith("/"):
            return p
        return (base_dir / p).resolve()

    paths_raw = raw.get("paths", {})
    output_dir = _resolve_path(paths_raw.get("output_dir", "./output/Drum Sets"))
    gradient_output_dir = (
        _resolve_path(paths_raw["gradient_output_dir"])
        if paths_raw.get("gradient_output_dir")
        else output_dir / "Gradient Sets"
    )
    paths = PathsConfig(
        source_root=_resolve_path(paths_raw.get("source_root", ".")),
        output_dir=output_dir,
        catalog_file=_resolve_path(paths_raw.get("catalog_file", "./output/catalog.json")),
        gradient_output_dir=gradient_output_dir,
    )

    scan_raw = raw.get("scan", {})
    scan = ScanConfig(
        extensions=tuple(ext.lower() for ext in scan_raw.get("extensions", [".wav"])),
        recursive=bool(scan_raw.get("recursive", True)),
        ignore_hidden=bool(scan_raw.get("ignore_hidden", True)),
        ignore_dirs=tuple(scan_raw.get("ignore_dirs", ["__MACOSX", ".git", ".Trash"])),
    )

    genre_raw = raw.get("genre", {})
    genre = GenreConfig(
        exclude_folders={name.lower() for name in genre_raw.get("exclude_folders", [])},
        container_folders={
            name.lower() for name in genre_raw.get("container_folders", [])
        },
        strip_suffix_words=tuple(
            genre_raw.get(
                "strip_suffix_words",
                ["Pack", "Kit", "Vol", "Volume", "Collection", "Bundle", "Series"],
            )
        ),
        overrides={k: v for k, v in genre_raw.get("overrides", {}).items()},
        aliases={k.lower(): v for k, v in genre_raw.get("aliases", {}).items()},
        reroute_generic_genres={
            str(name).lower()
            for name in genre_raw.get(
                "reroute_generic_genres",
                ["Kits", "Individual Hits", "Shaker", "Drum"],
            )
        },
        subpath_genre_rules={
            str(target_genre): tuple(str(kw).lower() for kw in kws)
            for target_genre, kws in genre_raw.get("subpath_genre_rules", {}).items()
        },
    )

    audio_raw = raw.get("audio", {})
    audio = AudioAnalysisConfig(
        filter_loops=bool(audio_raw.get("filter_loops", True)),
        deduplicate=bool(audio_raw.get("deduplicate", True)),
        enable_envelope_analysis=bool(audio_raw.get("enable_envelope_analysis", True)),
        default_max_oneshot_sec=float(audio_raw.get("default_max_oneshot_sec", 2.5)),
        cymbal_max_oneshot_sec=float(audio_raw.get("cymbal_max_oneshot_sec", 6.5)),
    )

    drum_raw = raw.get("drum_classification", {})
    rules = tuple(
        DrumRule(
            category=str(r["category"]),
            keywords=tuple(str(kw).lower() for kw in r.get("keywords", [])),
        )
        for r in drum_raw.get("rules", [])
    )
    drum_classification = DrumClassificationConfig(
        check_subfolders=bool(drum_raw.get("check_subfolders", True)),
        word_boundary=bool(drum_raw.get("word_boundary", True)),
        rules=rules,
    )

    packing_raw = raw.get("packing", {})
    packing_mode = str(packing_raw.get("mode", "by_type")).lower()
    if packing_mode not in {"by_type", "gradient", "velocity_multikit"}:
        raise ValueError(
            f"Invalid packing.mode: {packing_mode!r} (expected 'by_type' or 'gradient')"
        )
    remainder_policy = str(packing_raw.get("remainder_policy", "include")).lower()
    if remainder_policy not in {"include", "skip"}:
        raise ValueError(
            f"Invalid packing.remainder_policy: {remainder_policy!r} (expected 'include' or 'skip')"
        )
    raw_axes = packing_raw.get("gradient_axes", ["decay", "bright"])
    gradient_axes = tuple(str(a).lower() for a in raw_axes)
    for ax in gradient_axes:
        if ax not in {"decay", "bright"}:
            raise ValueError(
                f"Invalid packing.gradient_axes entry: {ax!r} (expected 'decay' or 'bright')"
            )
    gradient_drum_axes: dict[str, tuple[str, ...]] = {}
    for dt_name, dt_axes in packing_raw.get("gradient_drum_axes", {}).items():
        parsed = tuple(str(a).lower() for a in dt_axes)
        for ax in parsed:
            if ax not in {"decay", "bright"}:
                raise ValueError(
                    f"Invalid packing.gradient_drum_axes[{dt_name!r}] entry: {ax!r}"
                )
        gradient_drum_axes[str(dt_name).lower()] = parsed
    packing = PackingConfig(
        mode=packing_mode,
        slots_per_kit=int(packing_raw.get("slots_per_kit", 8)),
        remainder_policy=remainder_policy,
        min_samples_for_partial=int(packing_raw.get("min_samples_for_partial", 1)),
        kit_name_template=str(
            packing_raw.get("kit_name_template", "{genre} {drum_type}-{index:02d}")
        ),
        gradient_axes=gradient_axes,
        gradient_drum_axes=gradient_drum_axes,
        gradient_kit_name_template=str(
            packing_raw.get(
                "gradient_kit_name_template",
                "{genre} {drum_type}-{axis}-{index:02d}",
            )
        ),
    )

    tv_raw = raw.get("tonverk", {})
    raw_slots = tv_raw.get("slots", [])
    slots = (
        tuple(
            SlotSpec(pitch=int(s["pitch"]), key_center=float(s["key_center"]))
            for s in raw_slots
        )
        if raw_slots
        else DEFAULT_SLOTS
    )
    path_mode = str(tv_raw.get("path_mode", "relative_to_output")).lower()
    if path_mode not in {"relative_to_output", "prefix_override"}:
        raise ValueError(
            f"Invalid tonverk.path_mode: {path_mode!r} "
            "(expected 'relative_to_output' or 'prefix_override')"
        )
    overwrite_policy = str(tv_raw.get("overwrite_policy", "backup")).lower()
    if overwrite_policy not in {"backup", "overwrite", "skip"}:
        raise ValueError(
            f"Invalid tonverk.overwrite_policy: {overwrite_policy!r} "
            "(expected 'backup', 'overwrite', or 'skip')"
        )
    tonverk = TonverkConfig(
        file_extension=str(tv_raw.get("file_extension", ".eldrum")),
        version=int(tv_raw.get("version", 0)),
        velocity=float(tv_raw.get("velocity", 1.0)),
        strategy=str(tv_raw.get("strategy", "Forward")),
        group_output_by_genre=bool(tv_raw.get("group_output_by_genre", True)),
        path_mode=path_mode,
        sample_path_prefix=str(tv_raw.get("sample_path_prefix", "../../Samples")),
        overwrite_policy=overwrite_policy,
        clean_appledouble=bool(tv_raw.get("clean_appledouble", True)),
        slots=slots,
    )

    if packing.slots_per_kit > len(tonverk.slots):
        raise ValueError(
            f"packing.slots_per_kit ({packing.slots_per_kit}) exceeds "
            f"tonverk.slots length ({len(tonverk.slots)})"
        )

    wt_raw = raw.get("wavetables", {})
    wavetables = WavetablesConfig(
        user_root=_resolve_path(wt_raw.get("user_root", "/Volumes/TONVERK/User")),
        wavetables_dir=_resolve_path(
            wt_raw.get("wavetables_dir", "/Volumes/TONVERK/User/Wavetables")
        ),
        backup_root=_resolve_path(wt_raw.get("backup_root", "./backups")),
        manifest_file=_resolve_path(
            wt_raw.get("manifest_file", "./output/wavetables_migration_manifest.json")
        ),
        normalize=bool(wt_raw.get("normalize", True)),
        max_frames=int(wt_raw.get("max_frames", 64)),
        target_sample_rate=int(wt_raw.get("target_sample_rate", 48000)),
        include_raw_512=bool(wt_raw.get("include_raw_512", True)),
        cleanup_legacy=bool(wt_raw.get("cleanup_legacy", True)),
        extra_protected_dirs=tuple(
            str(p) for p in wt_raw.get("extra_protected_dirs", [])
        ),
    )

    ms_raw = raw.get("multisample", {})
    multisample = MultisampleConfig(
        user_root=_resolve_path(ms_raw.get("user_root", "/Volumes/TONVERK/User")),
        multi_dir=_resolve_path(
            ms_raw.get("multi_dir", "/Volumes/TONVERK/User/Multi-sampled Instruments")
        ),
        backup_root=_resolve_path(ms_raw.get("backup_root", "./backups")),
        fix_manifest_file=_resolve_path(
            ms_raw.get("fix_manifest_file", "./output/multisample_fix_manifest.json")
        ),
        migration_manifest_file=_resolve_path(
            ms_raw.get(
                "migration_manifest_file", "./output/multisample_migration_manifest.json"
            )
        ),
        clip_threshold=float(ms_raw.get("clip_threshold", 1.05)),
        large_mb_threshold=float(ms_raw.get("large_mb_threshold", 128.0)),
        skip_ref_locked_clip=bool(ms_raw.get("skip_ref_locked_clip", True)),
    )

    gr_raw = raw.get("grainer", {})
    grainer = GrainerConfig(
        user_root=_resolve_path(gr_raw.get("user_root", "/Volumes/TONVERK/User")),
        source_library_root=_resolve_path(
            gr_raw.get("source_library_root")
            or gr_raw.get("uncler_m_root")
            or "/Volumes/TONVERK/Samples"
        ),
        single_samples_dir=_resolve_path(
            gr_raw.get("single_samples_dir", "/Volumes/TONVERK/User/Single Samples")
        ),
        manifest_file=_resolve_path(
            gr_raw.get("manifest_file", "./output/grainer_curation_manifest.json")
        ),
    )

    sg_raw = raw.get("singles", {})
    singles = SinglesConfig(
        source_library_root=_resolve_path(
            sg_raw.get("source_library_root")
            or sg_raw.get("uncler_m_root")
            or "/Volumes/TONVERK/Samples"
        ),
        single_samples_dir=_resolve_path(
            sg_raw.get("single_samples_dir", "/Volumes/TONVERK/User/Single Samples")
        ),
        backup_root=_resolve_path(sg_raw.get("backup_root", "./backups")),
        manifest_file=_resolve_path(
            sg_raw.get("manifest_file", "./output/single_player_curation_manifest.json")
        ),
    )

    return AppConfig(
        paths=paths,
        scan=scan,
        genre=genre,
        audio=audio,
        drum_classification=drum_classification,
        packing=packing,
        tonverk=tonverk,
        wavetables=wavetables,
        multisample=multisample,
        grainer=grainer,
        singles=singles,
        config_path=path,
    )
