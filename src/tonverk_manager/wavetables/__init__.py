"""Elektron Tonverk Wavefinder / Waveswarmer wavetable auditing, normalization & organization."""

from .classifier import ClassificationDecision, classify_wavetable, sanitize_wavetable_name
from .organizer import (
    AuditReport,
    OrganizeResult,
    PlannedItem,
    audit_wavetables,
    organize_wavetables,
    rollback_wavetables,
)
from .ref_auditor import ProjectReferenceHit, RefAuditResult, audit_wavetable_references
from .spec import (
    DEFAULT_FRAME_SIZE,
    MAX_NATIVE_FRAMES,
    MIN_FRAMES,
    TARGET_SAMPLE_RATE,
    VALID_FRAME_SIZES,
    NormalizeResult,
    WavHeader,
    WavetableInfo,
    inspect_wavetable,
    normalize_wavetable,
    parse_wav_header,
    select_decimated_frame_indices,
)

__all__ = [
    "AuditReport",
    "ClassificationDecision",
    "DEFAULT_FRAME_SIZE",
    "MAX_NATIVE_FRAMES",
    "MIN_FRAMES",
    "NormalizeResult",
    "OrganizeResult",
    "PlannedItem",
    "ProjectReferenceHit",
    "RefAuditResult",
    "TARGET_SAMPLE_RATE",
    "VALID_FRAME_SIZES",
    "WavHeader",
    "WavetableInfo",
    "audit_wavetable_references",
    "audit_wavetables",
    "classify_wavetable",
    "inspect_wavetable",
    "normalize_wavetable",
    "organize_wavetables",
    "parse_wav_header",
    "rollback_wavetables",
    "sanitize_wavetable_name",
    "select_decimated_frame_indices",
]
