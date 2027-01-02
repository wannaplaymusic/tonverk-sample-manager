"""Core domain models for Tonverk Sample Manager.

Designed to stay decoupled from specific hardware exporters so Phase 2
(tagging, audio analysis, search, UI, multi-device export) can extend
SampleEntry and DrumKit cleanly.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class SlotSpec:
    """Tonverk (or target hardware) key-zone slot specification."""

    pitch: int
    key_center: float


@dataclass
class SampleEntry:
    """Represents a single audio sample discovered in the library."""

    abs_path: Path
    rel_path: str  # POSIX path relative to source_root
    top_folder: str  # Immediate subfolder under source_root
    subfolders: list[str]  # Nested folders inside top_folder (if any)
    filename: str
    stem: str
    extension: str
    size_bytes: int
    # Classification fields (populated by Classifier)
    genre: str | None = None
    drum_type: str | None = None
    excluded: bool = False
    exclude_reason: str | None = None
    # Audio analysis & One-Shot/Loop fields (Phase 1.5)
    duration_sec: float | None = None
    sample_rate: int | None = None
    bit_depth: int | None = None
    channels: int | None = None
    content_hash: str = ""
    is_loop: bool = False
    loop_reason: str = ""
    # Acoustic gradient descriptors (Gradient Sets)
    effective_decay_sec: float | None = None
    brightness_hz: float | None = None
    hat_openness_hint: int = 0
    # Phase 2 extensibility fields
    tags: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "abs_path": str(self.abs_path),
            "rel_path": self.rel_path,
            "top_folder": self.top_folder,
            "subfolders": self.subfolders,
            "filename": self.filename,
            "stem": self.stem,
            "extension": self.extension,
            "size_bytes": self.size_bytes,
            "genre": self.genre,
            "drum_type": self.drum_type,
            "excluded": self.excluded,
            "exclude_reason": self.exclude_reason,
            "duration_sec": self.duration_sec,
            "sample_rate": self.sample_rate,
            "bit_depth": self.bit_depth,
            "channels": self.channels,
            "content_hash": self.content_hash,
            "is_loop": self.is_loop,
            "loop_reason": self.loop_reason,
            "effective_decay_sec": self.effective_decay_sec,
            "brightness_hz": self.brightness_hz,
            "hat_openness_hint": self.hat_openness_hint,
            "tags": self.tags,
            "metadata": self.metadata,
        }


@dataclass(frozen=True)
class KitSlot:
    """A single assigned slot inside a DrumKit."""

    slot_index: int  # 0-based
    pitch: int
    key_center: float
    sample: SampleEntry


@dataclass
class DrumKit:
    """A packed drum kit containing up to N (default 8) sample slots."""

    name: str
    genre: str
    drum_type: str
    kit_index: int  # 1-based within (genre, drum_type)
    slots: list[KitSlot]
    is_partial: bool = False

    @property
    def sample_count(self) -> int:
        return len(self.slots)


@dataclass
class PackingReport:
    """Summary of packing results, including skipped/partial, loop, and duplicate details."""

    kits: list[DrumKit] = field(default_factory=list)
    skipped_remainders: list[tuple[str, str, list[SampleEntry]]] = field(
        default_factory=list
    )
    loop_samples: list[SampleEntry] = field(default_factory=list)
    duplicate_samples: list[SampleEntry] = field(default_factory=list)
    unclassified_samples: list[SampleEntry] = field(default_factory=list)
    excluded_samples: list[SampleEntry] = field(default_factory=list)
