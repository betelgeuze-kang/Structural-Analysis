"""Frozen synthetic inputs for the bounded RC screening experiment.

This registry is not a catalogue of usable designs. All normal candidates
share the public toy fixture, materials, restraints, and loading. Solver
options and the load-step history are owned by the common solver runner.
"""

from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from typing import Any

_SCHEMA_VERSION = "structural-analysis-rc-screening-candidates.v1"
_SCOPE = "synthetic_bounded_rc_cantilever"
_REFERENCE_PATH = (
    Path(__file__).resolve().parents[1] / "examples" / "public_rc_fiber_frame_cantilever.json"
)
_REFERENCE_SHA256 = "b642e14a56ca88b74dfbbb6749f7b4b87199ef1aafb94c5265ec35b89eab7968"
_WIDTHS_MM = (380, 400, 420)
_DEPTHS_MM = (570, 600, 630)
_BASELINE_SIZE_MM = (400, 600)
_NEGATIVE_ID = "rc-admission-unsupported-element"


def _load_reference() -> dict[str, Any]:
    source = _REFERENCE_PATH.read_bytes()
    if sha256(source).hexdigest() != _REFERENCE_SHA256:
        raise ValueError("The pinned public RC screening fixture has changed.")
    return json.loads(source)


def _normal_case(
    reference: dict[str, Any], width_mm: int, depth_mm: int
) -> dict[str, Any]:
    model = deepcopy(reference)
    section = model["sections"][0]
    section["width_m"] = width_mm / 1000
    section["depth_m"] = depth_mm / 1000
    return {
        "case_id": f"rc-w{width_mm}-d{depth_mm}",
        "design": {
            "section_id": section["id"],
            "width_m": section["width_m"],
            "depth_m": section["depth_m"],
            "steel_material_id": section["steel_material"],
            "concrete_material_id": section["concrete_material"],
            "input_control": "none",
        },
        "model_payload": model,
    }


def make_registry() -> dict[str, Any]:
    """Return fresh ordered synthetic cases, without solving or pricing them."""
    reference = _load_reference()
    baseline = _normal_case(reference, *_BASELINE_SIZE_MM)
    cases = [baseline]
    for width_mm in _WIDTHS_MM:
        for depth_mm in _DEPTHS_MM:
            if (width_mm, depth_mm) != _BASELINE_SIZE_MM:
                cases.append(_normal_case(reference, width_mm, depth_mm))

    # Deliberately fail element admission, not convergence. Keep the baseline
    # connectivity, supports, units, and load untouched.
    negative = _normal_case(reference, *_BASELINE_SIZE_MM)
    negative["case_id"] = _NEGATIVE_ID
    negative["design"]["input_control"] = "unsupported_element_type"
    negative["model_payload"]["elements"][0]["type"] = "unsupported_fixture_element"
    cases.append(negative)
    return {
        "schema_version": _SCHEMA_VERSION,
        "scope": _SCOPE,
        "baseline_id": baseline["case_id"],
        "cases": cases,
    }
