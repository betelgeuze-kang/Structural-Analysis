"""Synthetic regression tests for canonical load syntax, not design validation."""

from collections import UserDict
from copy import deepcopy
from types import MappingProxyType

import pytest

from structural_analysis import AnalysisConfig, analyze
from structural_analysis.assembly.linear_static import (
    assemble_linear_static,
    assemble_linear_static_sparse,
)
from structural_analysis.model.linear_static_loads import linear_static_load_components
from structural_analysis.model.schema import CANONICAL_MODEL_SCHEMA_VERSION, CanonicalModel
from structural_analysis.units.schema import CoordinateSystem, UnitSystem


DENSE = "numpy_linalg_solve_dense"
SPARSE = "scipy_sparse_spsolve_cpu"
INVALID = "linear_static_load_components_invalid"


def _model(*loads):
    return CanonicalModel(
        schema_version=CANONICAL_MODEL_SCHEMA_VERSION,
        source_path="memory://synthetic.json",
        source_format="neutral_json",
        input_checksum="sha256:" + "0" * 64,
        units=UnitSystem(length="m", force="kN"),
        coordinate_system=CoordinateSystem(axis_order=("X", "Y", "Z"), up_axis="Z"),
        nodes=[
            {"id": "A", "coordinates": [0, 0, 0]},
            {"id": "B", "coordinates": [1, 0, 0]},
        ],
        materials=[{"id": "M", "elastic_modulus": 1.0}],
        sections=[{"id": "S", "area": 1.0}],
        elements=[{
            "id": "E", "type": "truss", "nodes": ["A", "B"],
            "material": "M", "section": "S",
        }],
        loads=[{"node": "B", **load} for load in loads],
        supports=[{"node": "A", "dofs": "all"}],
    )


@pytest.mark.parametrize("backend", [DENSE, SPARSE])
@pytest.mark.parametrize("row", [
    {"components": {"FXX": 1}},
    {"components": {"FX": 1, "FZZ": 0}},
    {"components": {"Fx": 1}},
    {"components": {"FX": 1, "fx": 0}},
    {"components": {"FX": 0, "fx": False}},
    {"components": {"FX": True}},
    {"components": [True, 0, 0]},
    {"components": [1, 0]},
    {"components": "1"},
    {"components": {"FX": "inf"}},
    {"components": {"FX": 10**400}},
    {"Fx": 1},
    {" FX ": 1},
    {"FX": 1, "fx": 2},
    {"fx": False},
    {"components": {"FX": 1}, "fx": 2},
])
def test_public_and_assembly_reject_the_same_invalid_row(backend, row):
    model = _model({"components": {"FX": 1}}, row)
    result = analyze(model, AnalysisConfig(analysis_type="linear_static", matrix_backend=backend))
    assert result.status == "blocked"
    assert result.unsupported_features[0]["kind"] == INVALID
    assert result.unsupported_features[0]["load_index"] == 1
    assert "displacements" not in result.metrics

    assemble = assemble_linear_static if backend == DENSE else assemble_linear_static_sparse
    assembly, issues = assemble(model)
    assert assembly is None
    assert issues[0]["kind"] == INVALID


@pytest.mark.parametrize("row, expected", [
    ({"components": {}}, 0),
    ({}, 0),
    ({"components": [0, 0, 0]}, 0),
    ({"components": {"FX": 0, "fx": "0.0"}}, 0),
    ({"FX": 1, "fx": "1"}, 1),
    ({"components": None, "fx": "2"}, 2),
    ({"components": {"fx": "-3.5"}}, -3.5),
    ({"components": {"FX": 2}, "fx": "2"}, 2),
    # Unknown flat fields are importer metadata, not a closed component map.
    ({"FXX": 1}, 0),
])
def test_load_metadata_and_zero_defaults_are_preserved(row, expected):
    model = _model({
        "kind": "nodal_load", "source": "synthetic", "raw": "unchanged",
        "load_case": "L", "metadata": {"opaque": True}, "custom_tag": 1, **row,
    })
    before = deepcopy(model.loads)
    result = analyze(model, AnalysisConfig(analysis_type="linear_static", load_case="L"))
    assert result.status == "ready"
    assert result.metrics["displacements"]["B"]["UX"] == expected
    assert model.loads == before


def test_named_components_follow_canonical_order_not_input_order():
    components = {"MZ": 6, "mx": 4, "FX": 1, "MY": 5, "FZ": 3, "fy": 2}
    assert linear_static_load_components({"components": components}) == (1, 2, 3, 4, 5, 6)


@pytest.mark.parametrize("assemble", [assemble_linear_static, assemble_linear_static_sparse])
@pytest.mark.parametrize("components", [
    (3, 0, 0), (3, 0, 0, 0, 0, 0), UserDict({"fx": "3"}), MappingProxyType({"FX": 3}),
])
def test_assembly_does_not_drop_non_list_or_non_dict_components(assemble, components):
    assembly, issues = assemble(_model({"components": components}))
    assert not issues
    assert assembly is not None
    assert assembly.loads[6:].tolist() == [3, 0, 0, 0, 0, 0]


@pytest.mark.parametrize("assemble", [assemble_linear_static, assemble_linear_static_sparse])
def test_sum_of_finite_values_cannot_overflow_the_load_vector(assemble):
    assembly, issues = assemble(_model({"FY": 1e308}, {"FX": 2, "fy": 1e308}))
    assert assembly is None
    assert issues[0]["kind"] == INVALID
