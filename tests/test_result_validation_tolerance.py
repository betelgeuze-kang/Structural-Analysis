from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path

from jsonschema import Draft202012Validator
import pytest

from structural_analysis import AnalysisResult, ValidationReport, validate
from structural_analysis.api.cli import main


def _result(*, tolerance: float, metrics: dict[str, object]) -> AnalysisResult:
    return AnalysisResult(
        status="ready",
        analysis_type="linear_static",
        solver="authoritative_cpu_linear_fea_3d_v1",
        engine_version="test-engine",
        input_checksum="sha256:test",
        tolerance=tolerance,
        convergence_history=[
            {
                "step": "linear_static",
                "iteration": 1,
                "residual_norm": 0.0,
                "status": "ready",
            }
        ],
        metrics=metrics,
    )


def test_numeric_reference_values_pass_within_configured_tolerance() -> None:
    result = _result(
        tolerance=1.0e-6,
        metrics={
            "tip_displacement": 1.0,
            "reactions": {"N1": [10.0, 20.0]},
        },
    )

    report = validate(
        result,
        {
            "tip_displacement": 1.0 + 5.0e-7,
            "reactions": {"N1": [10.0 - 5.0e-7, 20.0 + 5.0e-7]},
        },
    )

    assert report.status == "pass"
    assert report.contract_pass is True
    assert all(row["status"] == "pass" for row in report.comparisons)


def test_numeric_reference_values_block_outside_configured_tolerance() -> None:
    result = _result(tolerance=1.0e-8, metrics={"tip_displacement": 1.0})

    report = validate(result, {"tip_displacement": 1.0 + 1.0e-5})

    assert report.status == "blocked"
    assert report.contract_pass is False
    assert report.developer_preview_blocked_fields == [
        "reference_mismatch:tip_displacement"
    ]
    assert report.comparisons == [
        {
            "field": "tip_displacement",
            "expected": 1.0 + 1.0e-5,
            "actual": 1.0,
            "status": "review",
        }
    ]


def test_boolean_and_structural_shapes_remain_exact() -> None:
    result = _result(
        tolerance=1.0,
        metrics={
            "sparse_backend_used": True,
            "vector": [1.0, 2.0],
        },
    )

    report = validate(
        result,
        {
            "sparse_backend_used": 1,
            "vector": [1.0, 2.0, 3.0],
        },
    )

    assert report.status == "blocked"
    assert {row["field"] for row in report.comparisons if row["status"] == "review"} == {
        "sparse_backend_used",
        "vector",
    }


def test_non_finite_reference_values_never_pass() -> None:
    result = _result(tolerance=1.0, metrics={"value": float("nan")})

    report = validate(result, {"value": float("nan")})

    assert report.status == "blocked"
    assert report.comparisons[0]["status"] == "review"


@pytest.mark.parametrize("reference", [None, {}])
def test_empty_reference_does_not_claim_a_comparison(reference) -> None:
    report = validate(_result(tolerance=1e-6, metrics={"x": 1}), reference)
    assert report.execution_contract_pass is report.contract_pass is True
    assert report.reference_comparison_status == "not_run"
    assert report.independent_approval_status == "not_established"
    assert report.comparisons == []
    assert report.warnings == [
        "No reference payload supplied for non-model-health analysis."
    ]


def test_json_null_reference_file_is_not_an_empty_object(tmp_path: Path) -> None:
    reference = tmp_path / "reference.json"
    reference.write_text("null")
    with pytest.raises(ValueError, match="JSON object"):
        validate(_result(tolerance=0, metrics={}), reference)


def test_missing_metric_is_not_explicit_null() -> None:
    result = _result(tolerance=1e-6, metrics={"x": None})
    explicit = validate(result, {"x": None})
    assert explicit.contract_pass is True
    assert explicit.reference_comparison_status == "pass"
    assert explicit.warnings == []

    missing = validate(result, {"x": None, "y": None})
    assert missing.execution_contract_pass is True
    assert missing.contract_pass is False
    assert missing.reference_comparison_status == "mismatch"
    assert missing.passed_fields == []
    assert missing.developer_preview_blocked_fields == ["reference_mismatch:y"]
    assert missing.comparisons == [
        {"field": "x", "expected": None, "actual": None, "status": "pass"},
        {"field": "y", "expected": None, "actual": None, "status": "review"},
    ]
    assert missing.warnings == ["Missing result metric: y"]


@pytest.mark.parametrize(
    ("actual", "expected", "matches"),
    [
        ({"value": None}, {"value": None}, True),
        ({}, {"value": None}, False),
        ({"value": None}, {}, False),
        ({"value": 0}, {"value": None}, False),
        ({"value": False}, {"value": 0}, False),
        ({"value": 1.0}, {"value": 1.0000001}, True),
    ],
)
def test_nested_reference_shape_and_value_identity(actual, expected, matches) -> None:
    result = _result(tolerance=1e-6, metrics={"series": [actual], "extra": 2})
    report = validate(result, {"series": [expected]})
    assert report.execution_contract_pass is True
    assert report.contract_pass is matches
    assert report.reference_comparison_status == ("pass" if matches else "mismatch")
    assert report.independent_approval_status == "not_established"


@pytest.mark.parametrize(
    "blocked",
    [{"status": "blocked"}, {"unsupported_features": [{"kind": "unsupported"}]}],
)
def test_reference_match_cannot_unblock_execution(blocked) -> None:
    result = replace(_result(tolerance=0, metrics={"x": 1}), **blocked)
    report = validate(result, {"x": 1})
    assert report.execution_contract_pass is report.contract_pass is False
    assert report.reference_comparison_status == "pass"
    assert report.independent_approval_status == "not_established"
    assert report.status == "blocked"


def test_validation_schema_is_additive_and_rejects_self_approval() -> None:
    root = Path(__file__).resolve().parents[1]
    schema = json.loads(
        (
            root / "src/structural_analysis/schemas/validation_report.schema.json"
        ).read_text()
    )
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    claimed = {"independent_approval_status": "approved"}
    report = validate(_result(tolerance=0, metrics=claimed), claimed)
    current = report.to_dict()
    assert current["reference_comparison_status"] == "pass"
    assert current["independent_approval_status"] == "not_established"
    validator.validate(current)
    assert ValidationReport(**current).to_dict() == current
    assert not validator.is_valid({**current, **claimed})
    with pytest.raises(ValueError, match="independent_approval_status"):
        ValidationReport(**{**current, **claimed})
    legacy = current.copy()
    for name in (
        "execution_contract_pass",
        "reference_comparison_status",
        "independent_approval_status",
    ):
        del legacy[name]
        assert name in schema["properties"] and name not in schema["required"]
    validator.validate(legacy)
    assert ValidationReport(**legacy).to_dict() == legacy


@pytest.mark.parametrize(
    ("reference", "status", "exit_code"),
    [
        (None, "not_run", 0),
        ({}, "not_run", 0),
        ({"node_count": 1}, "pass", 0),
        ({"node_count": 2}, "mismatch", 2),
        ({"absent": None}, "mismatch", 2),
    ],
)
def test_cli_reports_reference_status_without_promoting_execution(
    tmp_path: Path, reference, status: str, exit_code: int
) -> None:
    model = tmp_path / "model.json"
    model.write_text(
        json.dumps(
            {
                "schema_version": "structural-analysis-canonical-model.v1",
                "units": {"length": "m", "force": "kN"},
                "coordinate_system": {"axis_order": ["X", "Y", "Z"], "up_axis": "Z"},
                "nodes": [{"id": "N1", "coordinates": [0.0, 0.0, 0.0]}],
                "elements": [],
                "materials": [],
                "sections": [],
                "loads": [],
                "supports": [],
            }
        )
    )
    out = tmp_path / "report.json"
    args = [
        str(model),
        "--out",
        str(tmp_path / "result.json"),
        "--report-out",
        str(out),
    ]
    if reference is not None:
        ref = tmp_path / "reference.json"
        ref.write_text(json.dumps(reference))
        args.extend(["--reference", str(ref)])
    assert main(args) == exit_code
    report = json.loads(out.read_text())
    assert report["contract_pass"] is (exit_code == 0)
    assert report["execution_contract_pass"] is True
    assert report["reference_comparison_status"] == status
    assert report["independent_approval_status"] == "not_established"
