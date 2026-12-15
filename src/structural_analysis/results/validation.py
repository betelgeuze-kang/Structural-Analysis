"""Tolerance-aware validation for public structural-analysis results."""

from __future__ import annotations

import json
from math import isclose, isfinite
from numbers import Real
from pathlib import Path
from typing import Any

from structural_analysis.results.schema import AnalysisResult, ValidationReport


class ReferenceInputError(ValueError):
    """A validation reference file cannot be read as finite-number JSON."""


_FINITE_REFERENCE_ERROR = "Reference numbers must be finite and within binary64 range."


def validate(
    result: AnalysisResult,
    reference: dict[str, Any] | str | Path | None = None,
) -> ValidationReport:
    """Check execution and compare only metrics requested by the caller.

    contract_pass retains the CLI rule: execution passed and no comparison
    failed. Neither a contract pass nor a matching reference grants approval.
    """

    reference_payload = load_validation_reference(reference)
    passed_fields = [
        "engine_version",
        "input_checksum",
        "tolerance",
        "convergence_history",
        "claim_boundary_version",
    ]
    if result.canonical_model_checksum is not None:
        passed_fields.insert(2, "canonical_model_checksum")
    unsupported_fields = [
        item.get("kind", "unsupported_feature") for item in result.unsupported_features
    ]
    warnings = list(result.warnings)
    comparisons: list[dict[str, Any]] = []
    tolerance = _finite_float(result.tolerance)
    if tolerance is not None and tolerance < 0.0:
        tolerance = None
    comparison_tolerance = 0.0 if tolerance is None else tolerance
    if tolerance is None:
        warnings.append("Result tolerance must be finite and non-negative.")

    if reference_payload:
        for field_name, expected in reference_payload.items():
            if field_name in result.metrics:
                actual = result.metrics[field_name]
                matches = _values_match(
                    actual,
                    expected,
                    relative_tolerance=comparison_tolerance,
                    absolute_tolerance=comparison_tolerance,
                )
            else:
                # Retain the four-key comparison row, but distinguish absent
                # from an explicitly supplied JSON null.
                actual = None
                matches = False
                warnings.append(f"Missing result metric: {field_name}")
            comparisons.append(
                {
                    "field": field_name,
                    "expected": (
                        expected if matches else _comparison_json_value(expected)
                    ),
                    "actual": actual if matches else _comparison_json_value(actual),
                    "status": "pass" if matches else "review",
                }
            )
    elif result.analysis_type != "model_health":
        warnings.append("No reference payload supplied for non-model-health analysis.")

    reference_mismatches = [
        str(row["field"]) for row in comparisons if row.get("status") != "pass"
    ]
    execution_contract_pass = (
        result.status == "ready" and not unsupported_fields and tolerance is not None
    )
    contract_pass = execution_contract_pass and not reference_mismatches
    report_status = "pass" if contract_pass else "blocked"
    blocked_fields = unsupported_fields.copy()
    if tolerance is None:
        blocked_fields.append("invalid_result_tolerance")
    blocked_fields.extend(
        f"reference_mismatch:{field_name}" for field_name in reference_mismatches
    )
    if result.status != "ready" and not blocked_fields:
        blocked_fields.append(result.analysis_type)

    return ValidationReport(
        status=report_status,
        contract_pass=contract_pass,
        execution_contract_pass=execution_contract_pass,
        reference_comparison_status=(
            ("mismatch" if reference_mismatches else "pass")
            if comparisons
            else "not_run"
        ),
        engine_version=result.engine_version,
        input_checksum=result.input_checksum,
        tolerance=0.0 if tolerance is None else result.tolerance,
        convergence_history=result.convergence_history,
        passed_fields=passed_fields if contract_pass else [],
        unsupported_fields=unsupported_fields,
        developer_preview_blocked_fields=blocked_fields,
        comparisons=comparisons,
        warnings=warnings,
        developer_preview=result.developer_preview,
        claim_boundary_version=result.claim_boundary_version,
        canonical_model_checksum=result.canonical_model_checksum,
    )


def _values_match(
    actual: Any,
    expected: Any,
    *,
    relative_tolerance: float,
    absolute_tolerance: float,
) -> bool:
    if isinstance(actual, bool) or isinstance(expected, bool):
        return type(actual) is type(expected) and actual == expected
    if isinstance(actual, Real) or isinstance(expected, Real):
        actual_value = _finite_float(actual)
        expected_value = _finite_float(expected)
        if actual_value is None or expected_value is None:
            return False
        return isclose(
            actual_value,
            expected_value,
            rel_tol=relative_tolerance,
            abs_tol=absolute_tolerance,
        )
    if isinstance(actual, dict) and isinstance(expected, dict):
        if set(actual) != set(expected):
            return False
        return all(
            _values_match(
                actual[key],
                expected[key],
                relative_tolerance=relative_tolerance,
                absolute_tolerance=absolute_tolerance,
            )
            for key in expected
        )
    if isinstance(actual, (list, tuple)) and isinstance(expected, (list, tuple)):
        if len(actual) != len(expected):
            return False
        return all(
            _values_match(
                actual_value,
                expected_value,
                relative_tolerance=relative_tolerance,
                absolute_tolerance=absolute_tolerance,
            )
            for actual_value, expected_value in zip(actual, expected, strict=True)
        )
    return actual == expected


def _finite_float(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, Real):
        return None
    try:
        numeric = float(value)
    except (OverflowError, TypeError, ValueError):
        return None
    return numeric if isfinite(numeric) else None


def _comparison_json_value(value: Any) -> Any:
    # Preserve the four-key comparison row and distinguish malformed numbers
    # from explicit JSON nulls and missing fields in the review diagnostics.
    if (
        isinstance(value, Real)
        and not isinstance(value, bool)
        and _finite_float(value) is None
    ):
        return {"numeric_error": "nonfinite_or_out_of_range"}
    if isinstance(value, dict):
        return {key: _comparison_json_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_comparison_json_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_comparison_json_value(item) for item in value)
    return value


def _parse_reference_float(token: str) -> float:
    value = float(token)
    if not isfinite(value):
        raise ReferenceInputError(_FINITE_REFERENCE_ERROR)
    return value


def _parse_reference_int(token: str) -> int:
    try:
        value = int(token)
    except ValueError as exc:
        raise ReferenceInputError(_FINITE_REFERENCE_ERROR) from exc
    if _finite_float(value) is None:
        raise ReferenceInputError(_FINITE_REFERENCE_ERROR)
    return value


def load_validation_reference(
    reference: dict[str, Any] | str | Path | None,
) -> dict[str, Any]:
    """Read reference JSON without permitting non-finite or overflowing numbers."""
    if reference is None:
        return {}
    if isinstance(reference, dict):
        return reference
    try:
        with Path(reference).open(encoding="utf-8") as handle:
            payload = json.load(
                handle,
                parse_constant=_parse_reference_float,
                parse_float=_parse_reference_float,
                parse_int=_parse_reference_int,
            )
    except ReferenceInputError:
        raise
    except (OSError, ValueError, RecursionError) as exc:
        raise ReferenceInputError(f"Could not read validation reference: {exc}") from exc
    if not isinstance(payload, dict):
        raise ReferenceInputError("Reference payload must be a JSON object.")
    return payload
