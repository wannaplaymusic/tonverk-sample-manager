"""Audit Elektron Tonverk Projects & Presets for active references into User/Wavetables."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

_ASCII_RUN_RE = re.compile(rb"[\x20-\x7e]{6,}")


@dataclass(frozen=True)
class ProjectReferenceHit:
    source_file: str  # relative to User root, e.g. "Projects/DUB 01/009484.sst"
    matched_token: str
    protected_rel_dir: str  # relative to Wavetables root, e.g. "Echo Sound Works Core Tables/Analog"


@dataclass
class RefAuditResult:
    scanned_files: int = 0
    hits: list[ProjectReferenceHit] = field(default_factory=list)
    protected_rel_dirs: set[str] = field(default_factory=set)


def audit_wavetable_references(
    user_root: Path,
    wavetables_dir: Path,
    *,
    extra_protected_dirs: tuple[str, ...] = (),
) -> RefAuditResult:
    """Scan User/Projects and User/Presets to identify wavetable folders referenced by active projects.

    Note: Tonverk `.sst` project DB files use compressed blocks, so partial path substrings
    (e.g. `Echo Sound Works Core` + `/Analog/`) may appear even when compressed.
    """
    result = RefAuditResult()
    for p in extra_protected_dirs:
        norm = p.strip("/").replace("\\", "/")
        if norm:
            result.protected_rel_dirs.add(norm)

    if not user_root.is_dir():
        return result

    # Discover existing legacy top-level and level-2 directories inside wavetables_dir
    legacy_dirs: list[str] = []
    if wavetables_dir.is_dir():
        for child in sorted(wavetables_dir.iterdir()):
            if not child.is_dir() or child.name.startswith("."):
                continue
            # Ignore already-organized numbered taxonomy directories (00-..19-)
            if re.match(r"^\d{2}-", child.name):
                continue
            legacy_dirs.append(child.name)
            for sub in sorted(child.iterdir()):
                if sub.is_dir() and not sub.name.startswith("."):
                    legacy_dirs.append(f"{child.name}/{sub.name}")

    # Build byte signature matchers (including truncated compressed prefixes for .sst)
    top_folders = sorted({d.split("/")[0] for d in legacy_dirs})
    sub_by_top: dict[str, list[str]] = {}
    for d in legacy_dirs:
        if "/" in d:
            top, sub = d.split("/", 1)
            sub_by_top.setdefault(top, []).append(sub)

    scan_roots = [user_root / "Projects", user_root / "Presets"]
    for sroot in scan_roots:
        if not sroot.is_dir():
            continue
        for p in sorted(sroot.rglob("*")):
            if not p.is_file() or p.name.startswith("._") or p.name == ".DS_Store":
                continue
            result.scanned_files += 1
            try:
                data = p.read_bytes()
            except OSError:
                continue

            rel_src = str(p.relative_to(user_root))
            for top in top_folders:
                # Match either full folder name or first 16 chars (handles LZ4/Snappy partial match)
                probe_short = top[: min(16, len(top))].encode("utf-8", errors="ignore")
                if probe_short not in data:
                    continue

                matched_sub = False
                for sub in sub_by_top.get(top, []):
                    sub_token = f"/{sub}/".encode("utf-8", errors="ignore")
                    if sub_token in data:
                        prot = f"{top}/{sub}"
                        result.protected_rel_dirs.add(prot)
                        result.hits.append(
                            ProjectReferenceHit(
                                source_file=rel_src,
                                matched_token=f"{top} ... /{sub}/",
                                protected_rel_dir=prot,
                            )
                        )
                        matched_sub = True

                if not matched_sub:
                    # Conservative fallback: protect the entire top folder if no subfolder token matched
                    result.protected_rel_dirs.add(top)
                    result.hits.append(
                        ProjectReferenceHit(
                            source_file=rel_src,
                            matched_token=top,
                            protected_rel_dir=top,
                        )
                    )

    return result
