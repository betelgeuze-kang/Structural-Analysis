"""Stable result envelopes shared by every public entry point."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal


RESULT_SCHEMA_VERSION = "structural-analysis-result.v2"
CLAIM_BOUNDARY_VERSION = "developer-preview-core-api-v1"


@dataclass(frozen=True)
class AnalysisResult:
    status: str
    analysis_type: str
    solver: str
    engine_version: str
    input_checksum: str
    tolerance: float
    convergence_history: list[dict[str, Any]]
    unsupported_features: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    result_schema_version: str = RESULT_SCHEMA_VERSION
    developer_preview: bool = True
    claim_boundary_version: str = CLAIM_BOUNDARY_VERSION
    canonical_model_checksum: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ValidationReport:
    """Preview contract and caller-supplied comparisons, not independent approval.

    The two optional observations are unknown on legacy serialized reports.
    New reports from validate() always populate both, even without a reference.
    """

    status: str
    contract_pass: bool
    engine_version: str
    input_checksum: str
    tolerance: float
    convergence_history: list[dict[str, Any]]
    passed_fields: list[str] = field(default_factory=list)
    unsupported_fields: list[str] = field(default_factory=list)
    developer_preview_blocked_fields: list[str] = field(default_factory=list)
    comparisons: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    developer_preview: bool = True
    claim_boundary_version: str = CLAIM_BOUNDARY_VERSION
    canonical_model_checksum: str | None = None
    execution_contract_pass: bool | None = None
    reference_comparison_status: Literal["not_run", "pass", "mismatch"] | None = None
    independent_approval_status: Literal["not_established"] = "not_established"

    def __post_init__(self) -> None:
        if self.independent_approval_status != "not_established":
            raise ValueError("independent_approval_status must be not_established")

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        # Do not invent new observations or alter a legacy report on round-trip.
        if self.execution_contract_pass is None:
            del payload["execution_contract_pass"]
        if self.reference_comparison_status is None:
            del payload["reference_comparison_status"]
        if (
            self.execution_contract_pass is None
            and self.reference_comparison_status is None
        ):
            del payload["independent_approval_status"]
        return payload
