"""Elektron Tonverk Multi Player (.elmulti) auditing, repair & Scheme A organization."""

from .auditor import (
    InstrumentAudit,
    MultiAuditReport,
    MultiWavInfo,
    audit_multisamples,
    compute_true_float32_peak,
    parse_multi_wav_info,
)
from .classifier import MultiCategoryDecision, classify_multisample, sanitize_ascii_instrument_name
from .fixer import (
    FixSummary,
    OrganizeSummary,
    fix_multisamples,
    organize_multisamples,
    rollback_multisample_moves,
)

__all__ = [
    "FixSummary",
    "InstrumentAudit",
    "MultiAuditReport",
    "MultiCategoryDecision",
    "MultiWavInfo",
    "OrganizeSummary",
    "audit_multisamples",
    "classify_multisample",
    "compute_true_float32_peak",
    "fix_multisamples",
    "organize_multisamples",
    "parse_multi_wav_info",
    "rollback_multisample_moves",
    "sanitize_ascii_instrument_name",
]
