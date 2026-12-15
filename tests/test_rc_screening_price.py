"""Synthetic material bookkeeping; these tests must never solve the frame."""

from copy import deepcopy
from itertools import product
import json
from pathlib import Path

import pytest

from scripts.rc_screening_price import SYNTHETIC_PRICE_BASIS, price_case
from structural_analysis.api import nonlinear_fiber_frame

FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "examples"
    / "public_rc_fiber_frame_cantilever.json"
)


@pytest.fixture
def model():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def no_structural_solve(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("material bookkeeping must not execute structural analysis")

    monkeypatch.setattr(nonlinear_fiber_frame, "analyze_public_rc_fiber_frame", forbidden)
    monkeypatch.setattr(
        nonlinear_fiber_frame, "run_stateful_fiber_frame2d_load_path", forbidden
    )


def test_authored_si_quantities_and_fixed_synthetic_price(model):
    basis = dict(SYNTHETIC_PRICE_BASIS)
    model_before, basis_before = deepcopy(model), dict(basis)
    priced = price_case(model, basis)
    qty = priced["quantity"]
    assert qty["concrete_m3"] == pytest.approx(0.72)
    assert qty["rebar_kg"] == pytest.approx(72.9108)
    assert qty["rebar_density_kg_per_m3"] == 7850.0
    assert qty["structural_steel_kg"] is None
    assert qty["concrete_basis"] == (
        "gross_section_volume_without_rebar_displacement_deduction"
    )
    assert "labor" in qty["excluded_items"] and "structural_steel" in qty["excluded_items"]
    assert qty["scope"] == "gross_concrete_and_straight_authored_longitudinal_rebar.v1"
    assert qty["quantity_hash"].startswith("sha256:")
    assert priced["material_cost"] == {
        "amount": pytest.approx(217.8216),
        "currency": "XTS",
    }
    assert priced["reason"] == "priced_synthetic_material_components"
    assert basis["as_of"] == "2026-12-15"
    assert basis["calibration"] == "synthetic_not_market"
    assert model == model_before and basis == basis_before
    assert price_case(model, basis) == priced
    json.dumps(priced, allow_nan=False)


def test_missing_basis_preserves_quantities_but_not_price(model):
    priced = price_case(model, None)
    assert priced["quantity"]["concrete_m3"] == pytest.approx(0.72)
    assert priced["quantity"]["rebar_kg"] == pytest.approx(72.9108)
    assert priced["material_cost"] is None
    assert priced["reason"] == "price_basis_missing"


def test_missing_component_price_is_not_replaced_with_zero(model):
    basis = dict(SYNTHETIC_PRICE_BASIS)
    del basis["rebar_per_kg"]
    priced = price_case(model, basis)
    assert priced["quantity"]["rebar_kg"] == pytest.approx(72.9108)
    assert priced["material_cost"] is None
    assert priced["reason"] == "price_basis_invalid"


@pytest.mark.parametrize(
    "overrides",
    [
        {"currency": "USD"},
        {"calibration": "market_quote"},
        {"as_of": "2026-02-31"},
        {"source": ""},
        {"rebar_per_kg": True},
        {"rebar_per_kg": -1},
        {"rebar_per_kg": 0},
        {"concrete_per_m3": float("nan")},
        {"rebar_per_kg": float("inf")},
    ],
)
def test_invalid_non_synthetic_or_nonfinite_basis_is_unpriced(model, overrides):
    priced = price_case(model, {**SYNTHETIC_PRICE_BASIS, **overrides})
    assert priced["material_cost"] is None
    assert priced["reason"] == "price_basis_invalid"


def test_unpriced_when_finite_rate_overflows_the_amount(model):
    priced = price_case(model, {**SYNTHETIC_PRICE_BASIS, "rebar_per_kg": 1e308})
    assert priced["material_cost"] is None
    assert priced["reason"] == "material_cost_nonfinite"


@pytest.mark.parametrize(
    "invalid_input",
    [
        "no_members",
        "zero_member_length",
        "missing_rebar_geometry",
        "unsupported_material",
        "unsupported_element",
        "non_si_coordinates",
        "nonfinite_dimensions",
    ],
)
def test_void_or_unsupported_quantity_is_unknown_not_zero(model, invalid_input):
    if invalid_input == "no_members":
        model["elements"] = []
    elif invalid_input == "zero_member_length":
        model["nodes"][1]["coordinates"] = [0.0, 0.0, 0.0]
    elif invalid_input == "missing_rebar_geometry":
        del model["sections"][0]["bar_area_m2"]
    elif invalid_input == "unsupported_material":
        model["materials"][0]["type"] = "unsupported_fixture_material"
    elif invalid_input == "unsupported_element":
        model["elements"][0]["type"] = "unsupported_fixture_element"
    elif invalid_input == "non_si_coordinates":
        model["units"]["length"] = "mm"
        model["nodes"][1]["coordinates"] = [3000.0, 0.0, 0.0]
    else:
        model["sections"][0]["width_m"] = float("nan")

    priced = price_case(model, SYNTHETIC_PRICE_BASIS)
    qty = priced["quantity"]
    assert qty["concrete_m3"] is qty["rebar_kg"] is qty["structural_steel_kg"] is None
    assert qty["quantity_hash"] is None
    assert priced["material_cost"] is None
    assert priced["reason"] == "quantity_unavailable"
    json.dumps(priced, allow_nan=False)


def test_screening_grid_preserves_signed_cost_deltas(model):
    costs = {}
    for width, depth in product((0.38, 0.40, 0.42), (0.57, 0.60, 0.63)):
        candidate = deepcopy(model)
        candidate["sections"][0].update(width_m=width, depth_m=depth)
        priced = price_case(candidate, SYNTHETIC_PRICE_BASIS)
        assert priced["quantity"]["concrete_m3"] == pytest.approx(width * depth * 3)
        assert priced["quantity"]["rebar_kg"] == pytest.approx(72.9108)
        costs[width, depth] = priced["material_cost"]["amount"]

    baseline = costs[0.4, 0.6]
    assert len(costs) == 9
    # Equal area and identical longitudinal bars yield real price ties.
    assert costs[0.38, 0.60] == pytest.approx(costs[0.40, 0.57])
    assert costs[0.38, 0.63] == pytest.approx(costs[0.42, 0.57])
    assert costs[0.40, 0.63] == pytest.approx(costs[0.42, 0.60])
    assert baseline - costs[0.38, 0.57] > 0
    assert baseline - costs[0.42, 0.63] < 0
