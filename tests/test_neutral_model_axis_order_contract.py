from __future__ import annotations

from importlib.resources import files
from itertools import permutations
import json

import pytest
from jsonschema import Draft202012Validator

from structural_analysis import load_model
from structural_analysis.io.neutral.loader import load_neutral_json_bytes


_MISSING = object()


def _payload(axis_order=_MISSING):
    coordinates = {"up_axis": "Z"}
    if axis_order is not _MISSING:
        coordinates["axis_order"] = axis_order
    return {
        "schema_version": "structural-analysis-canonical-model.v1",
        "units": {"length": "m", "force": "kN"},
        "coordinate_system": coordinates,
        "nodes": [{"id": "N1", "coordinates": [0, 0, 0]}],
        "elements": [],
    }


@pytest.fixture(scope="module")
def model_schema():
    schema_file = files("structural_analysis").joinpath("schemas").joinpath(
        "model.schema.json"
    )
    return Draft202012Validator(json.loads(schema_file.read_text(encoding="utf-8")))


@pytest.fixture(params=("bytes", "path"))
def load_neutral(request, tmp_path):
    def read(payload):
        encoded = json.dumps(payload).encode("utf-8")
        if request.param == "bytes":
            return load_neutral_json_bytes(encoded)
        path = tmp_path / "neutral.json"
        path.write_bytes(encoded)
        return load_model(path)

    return read


@pytest.mark.parametrize("axes", list(permutations(("X", "Y", "Z"))))
def test_neutral_valid_axis_order_permutations_preserved(load_neutral, model_schema, axes):
    payload = _payload(list(axes))
    assert model_schema.is_valid(payload)

    model = load_neutral(payload)
    assert model.coordinate_system.axis_order == axes
    assert model.coordinate_system.up_axis == "Z"
    assert model.canonical_payload()["coordinate_system"]["axis_order"] == list(axes)


@pytest.mark.parametrize(
    "axis_order",
    [
        pytest.param(_MISSING, id="missing"),
        pytest.param(None, id="null"),
        pytest.param(True, id="boolean"),
        pytest.param(0, id="number"),
        pytest.param("XYZ", id="string-converts-to-valid-tuple"),
        pytest.param({"X": 0, "Y": 0, "Z": 0}, id="object-keys-are-valid-axes"),
        pytest.param(["X", "Y", 0], id="non-text-array-item"),
        pytest.param(["X", "Y", ["Z"]], id="nested-array-item"),
    ],
)
def test_neutral_invalid_axis_order_types_fail_before_coercion(
    load_neutral, model_schema, axis_order
):
    payload = _payload(axis_order)
    assert not model_schema.is_valid(payload)

    with pytest.raises(
        ValueError, match=r"coordinate_system\.axis_order must be a JSON array of strings"
    ):
        load_neutral(payload)


@pytest.mark.parametrize(
    ("axes", "message"),
    [
        ([], "exactly three axes"),
        (["X", "Y"], "exactly three axes"),
        (["X", "Y", "Z", "X"], "exactly three axes"),
        (["X", "X", "Z"], "permutation of X, Y, Z"),
        (["X", "Y", "Q"], "permutation of X, Y, Z"),
    ],
)
def test_neutral_axis_order_keeps_coordinate_system_semantics(load_neutral, axes, message):
    with pytest.raises(ValueError, match=message):
        load_neutral(_payload(axes))
