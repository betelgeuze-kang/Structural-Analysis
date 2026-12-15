"""Synthetic material-only quantities and prices for bounded RC screening.

This is not a full takeoff, a quote, or structural approval. In particular the
estimator uses gross concrete and authored straight longitudinal reinforcement,
not stirrups, anchorage, or procurement counts. It never runs a solver. The
screening runner must hide prices for cases that did not converge.
"""

from __future__ import annotations

from collections.abc import Mapping
import json
import math
from typing import Any

from structural_analysis.execution.rc_fiber_quantities import (
    QUANTITY_SCOPE,
    FiberFrameMaterialPrices,
    calculate_fiber_frame_member_quantities,
)
from structural_analysis.io.neutral.loader import load_neutral_json_bytes

_CALIBRATION = "synthetic_not_market"
_CURRENCY = "XTS"
SYNTHETIC_PRICE_BASIS = {
    "currency": _CURRENCY,
    "as_of": "2026-12-15",
    "calibration": _CALIBRATION,
    "source": "sprint1_synthetic_fixture_v1",
    "concrete_per_m3": 100.0,
    "rebar_per_kg": 2.0,
}
_PRICE_FIELDS = frozenset(SYNTHETIC_PRICE_BASIS)


def _unknown_quantities() -> dict[str, Any]:
    return {
        "scope": QUANTITY_SCOPE,
        "concrete_m3": None,
        "rebar_kg": None,
        "structural_steel_kg": None,
        "concrete_basis": None,
        "reinforcement_basis": None,
        "rebar_density_kg_per_m3": None,
        "excluded_items": [],
        "quantity_hash": None,
    }


def _scoped_quantities(model_payload: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(model_payload, dict):
        return None
    try:
        raw = json.dumps(
            model_payload, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
        model = load_neutral_json_bytes(raw)
    except (TypeError, ValueError, OverflowError, RecursionError):
        return None
    try:
        measured = calculate_fiber_frame_member_quantities(model)
    except (ValueError, OverflowError):
        return None

    concrete = measured["totals"]["gross_concrete_volume_m3"]
    rebar = measured["totals"]["longitudinal_rebar_mass_kg"]
    if not measured["members"] or not all(
        math.isfinite(value) and value > 0 for value in (concrete, rebar)
    ):
        return None
    return {
        "scope": measured["scope"],
        "concrete_m3": concrete,
        "rebar_kg": rebar,
        "structural_steel_kg": None,
        "concrete_basis": measured["concrete_basis"],
        "reinforcement_basis": measured["reinforcement_basis"],
        "rebar_density_kg_per_m3": measured["rebar_density_kg_per_m3"],
        "excluded_items": [*measured["excluded_items"], "structural_steel"],
        "quantity_hash": measured["quantity_hash"],
    }


def _synthetic_prices(basis: Mapping[str, Any]) -> FiberFrameMaterialPrices | None:
    if (
        not isinstance(basis, Mapping)
        or set(basis) != _PRICE_FIELDS
        or basis["calibration"] != _CALIBRATION
        or basis["currency"] != _CURRENCY
    ):
        return None
    try:
        prices = FiberFrameMaterialPrices(
            concrete_per_m3=basis["concrete_per_m3"],
            rebar_per_kg=basis["rebar_per_kg"],
            currency=basis["currency"],
            as_of=basis["as_of"],
            source=basis["source"],
        )
    except ValueError:
        return None
    if prices.concrete_per_m3 <= 0 or prices.rebar_per_kg <= 0:
        return None
    return prices


def price_case(
    model_payload: dict[str, Any], price_basis: Mapping[str, Any] | None
) -> dict[str, Any]:
    """Price only fully supported quantities, without guessing omitted components."""
    quantity = _scoped_quantities(model_payload)
    if quantity is None:
        return {
            "quantity": _unknown_quantities(),
            "material_cost": None,
            "reason": "quantity_unavailable",
        }
    result = {
        "quantity": quantity,
        "material_cost": None,
        "reason": "price_basis_missing",
    }
    if price_basis is None:
        return result

    prices = _synthetic_prices(price_basis)
    if prices is None:
        return {**result, "reason": "price_basis_invalid"}

    try:
        amount = math.fsum(
            (
                quantity["concrete_m3"] * prices.concrete_per_m3,
                quantity["rebar_kg"] * prices.rebar_per_kg,
            )
        )
    except OverflowError:
        return {**result, "reason": "material_cost_nonfinite"}
    if not math.isfinite(amount):
        return {**result, "reason": "material_cost_nonfinite"}
    return {
        "quantity": quantity,
        "material_cost": {"amount": amount, "currency": prices.currency},
        "reason": "priced_synthetic_material_components",
    }
