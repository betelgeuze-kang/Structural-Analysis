from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path

import pytest

from scripts import rc_screening_candidates as candidates


def _registry_bytes(payload: dict) -> bytes:
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def test_ordered_registry_has_one_baseline_and_one_admission_control() -> None:
    registry = candidates.make_registry()
    assert set(registry) == {"schema_version", "scope", "baseline_id", "cases"}
    assert registry["schema_version"] == "structural-analysis-rc-screening-candidates.v1"
    assert registry["scope"] == "synthetic_bounded_rc_cantilever"
    assert registry["baseline_id"] == "rc-w400-d600"
    cases = registry["cases"]
    assert [row["case_id"] for row in cases] == [
        "rc-w400-d600",
        "rc-w380-d570",
        "rc-w380-d600",
        "rc-w380-d630",
        "rc-w400-d570",
        "rc-w400-d630",
        "rc-w420-d570",
        "rc-w420-d600",
        "rc-w420-d630",
        "rc-admission-unsupported-element",
    ]
    assert all(set(row) == {"case_id", "design", "model_payload"} for row in cases)
    assert [row["design"]["input_control"] for row in cases] == (
        ["none"] * 9 + ["unsupported_element_type"]
    )
    assert len({_registry_bytes(row["model_payload"]) for row in cases}) == 10


def test_normal_cases_preserve_public_fixture_except_two_section_dimensions() -> None:
    reference = json.loads(candidates._REFERENCE_PATH.read_bytes())
    registry = candidates.make_registry()
    cases = registry["cases"]
    assert cases[0]["case_id"] == registry["baseline_id"]
    assert cases[0]["model_payload"] == reference
    assert reference["units"] == {"length": "m", "force": "kN"}

    for row in cases[:-1]:
        expected = deepcopy(reference)
        design = row["design"]
        section = expected["sections"][0]
        assert design["section_id"] == section["id"]
        assert design["steel_material_id"] == section["steel_material"]
        assert design["concrete_material_id"] == section["concrete_material"]
        assert design["width_m"] > 2 * section["cover_m"]
        assert design["depth_m"] > 2 * section["cover_m"]
        section.update(width_m=design["width_m"], depth_m=design["depth_m"])
        # This includes nodes, endpoint order, supports, loads, coordinate
        # and unit conventions, materials, reinforcement, and metadata.
        assert row["model_payload"] == expected


def test_negative_is_an_unsupported_element_only_not_a_solver_knob() -> None:
    registry = candidates.make_registry()
    baseline, negative = registry["cases"][0], registry["cases"][-1]
    expected = deepcopy(baseline["model_payload"])
    expected["elements"][0]["type"] = "unsupported_fixture_element"
    assert negative["model_payload"] == expected
    assert negative["design"] == {
        **baseline["design"], "input_control": "unsupported_element_type"
    }


def test_registry_is_json_deterministic_and_cases_do_not_alias() -> None:
    first = candidates.make_registry()
    second = candidates.make_registry()
    frozen = _registry_bytes(second)
    assert _registry_bytes(first) == frozen

    first["cases"][0]["model_payload"]["loads"][0]["components"]["FY"] = 0
    first["cases"][0]["model_payload"]["nodes"][0]["coordinates"][0] = 100
    first["cases"][0]["design"]["width_m"] = 100
    assert first["cases"][1:] == second["cases"][1:]
    assert _registry_bytes(candidates.make_registry()) == frozen


def test_reference_byte_drift_stops_registry_creation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    modified = tmp_path / "different-source.json"
    modified.write_bytes(candidates._REFERENCE_PATH.read_bytes() + b"\n")
    monkeypatch.setattr(candidates, "_REFERENCE_PATH", modified)
    with pytest.raises(ValueError, match="pinned public RC screening fixture"):
        candidates.make_registry()
