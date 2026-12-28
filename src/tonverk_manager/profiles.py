"""Optional zero-dependency TOML rule profiles (`profiles/*.toml`) for community pack rules.

Files whose name starts with `example_` or `_` are ignored so sample templates do not
affect default classification.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


@dataclass(frozen=True)
class WavetableProfileRule:
    target_folder: str
    keywords: tuple[str, ...]
    reason: str
    source_tag: str = "PROFILE"


@dataclass(frozen=True)
class MultisampleProfileRule:
    target_parent: str
    source_synth: str
    keywords: tuple[str, ...]
    reason: str


@dataclass(frozen=True)
class LoadedProfiles:
    wavetable_rules: tuple[WavetableProfileRule, ...] = ()
    multisample_rules: tuple[MultisampleProfileRule, ...] = ()
    source_files: tuple[Path, ...] = ()


def load_profiles_from_dir(profiles_dir: Path) -> LoadedProfiles:
    """Load all active `.toml` profile files from `profiles_dir`."""
    if not profiles_dir.is_dir():
        return LoadedProfiles()

    wt_rules: list[WavetableProfileRule] = []
    ms_rules: list[MultisampleProfileRule] = []
    files: list[Path] = []

    for path in sorted(profiles_dir.rglob("*.toml")):
        if not path.is_file() or path.name.startswith((".", "_", "example_")):
            continue
        try:
            raw = tomllib.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        files.append(path)
        profile_name = str(raw.get("profile", {}).get("name", path.stem))

        for rule in raw.get("wavetables", {}).get("rules", []):
            target = str(rule.get("target_folder", "")).strip()
            kws = tuple(str(k).lower().strip() for k in rule.get("keywords", []) if str(k).strip())
            if target and kws:
                wt_rules.append(
                    WavetableProfileRule(
                        target_folder=target,
                        keywords=kws,
                        reason=str(rule.get("reason", f"Profile ({profile_name})")),
                        source_tag=str(rule.get("source_tag", "PROFILE")),
                    )
                )

        for rule in raw.get("multisamples", {}).get("rules", []):
            target = str(rule.get("target_parent", "")).strip()
            kws = tuple(str(k).lower().strip() for k in rule.get("keywords", []) if str(k).strip())
            if target and kws:
                ms_rules.append(
                    MultisampleProfileRule(
                        target_parent=target,
                        source_synth=str(rule.get("source_synth", profile_name)),
                        keywords=kws,
                        reason=str(rule.get("reason", f"Profile ({profile_name})")),
                    )
                )

    return LoadedProfiles(
        wavetable_rules=tuple(wt_rules),
        multisample_rules=tuple(ms_rules),
        source_files=tuple(files),
    )


@lru_cache(maxsize=4)
def get_default_profiles(cwd_str: str | None = None) -> LoadedProfiles:
    """Discover and cache active TOML profiles from `./profiles` and repository `profiles/`."""
    search_dirs: list[Path] = []
    if cwd_str:
        search_dirs.append(Path(cwd_str) / "profiles")
    else:
        search_dirs.append(Path.cwd() / "profiles")
    repo_profiles = Path(__file__).resolve().parents[2] / "profiles"
    if repo_profiles not in search_dirs:
        search_dirs.append(repo_profiles)

    wt_rules: list[WavetableProfileRule] = []
    ms_rules: list[MultisampleProfileRule] = []
    files: list[Path] = []
    seen: set[Path] = set()

    for d in search_dirs:
        loaded = load_profiles_from_dir(d)
        for f in loaded.source_files:
            rf = f.resolve()
            if rf in seen:
                continue
            seen.add(rf)
            files.append(rf)
        wt_rules.extend(loaded.wavetable_rules)
        ms_rules.extend(loaded.multisample_rules)

    return LoadedProfiles(
        wavetable_rules=tuple(wt_rules),
        multisample_rules=tuple(ms_rules),
        source_files=tuple(files),
    )
