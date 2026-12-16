"""One parser for authoritative linear-static preflight and assembly."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from math import isfinite
from numbers import Real
from typing import Any

from structural_analysis.model.entities import LOAD_COMPONENT_LABELS


def _number(value: Any) -> float:
    # Numeric strings are part of the legacy input contract; booleans are not.
    if isinstance(value, bool) or not isinstance(value, (Real, Decimal, str)):
        raise ValueError("load components must be numeric, not boolean or structured.")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("load components must be numeric and finite.") from exc
    if not isfinite(number):
        raise ValueError("load components must be finite.")
    return number


def _named(values: Mapping[str, Any], *, allow_metadata: bool) -> dict[str, float]:
    result: dict[str, float] = {}
    for key, value in values.items():
        # Only the nested mapping is a closed namespace. Load rows also carry
        # importer provenance and arbitrary extras; do not guess at those keys.
        label = key.strip().upper() if isinstance(key, str) else None
        if label is None or label not in LOAD_COMPONENT_LABELS:
            if allow_metadata:
                continue
            raise ValueError("unknown load component; expected FX, FY, FZ, MX, MY or MZ.")
        if key not in (label, label.lower()):
            raise ValueError(f"use {label} or {label.lower()} for the load component.")
        number = _number(value)
        if label in result and result[label] != number:
            raise ValueError(f"conflicting aliases for load component {label}.")
        result[label] = number
    return result


def linear_static_load_components(load: Mapping[str, Any]) -> tuple[float, ...]:
    """Return six finite components, padding omitted components with zero."""
    raw = load.get("components")
    flat = _named(load, allow_metadata=True)
    if raw is None:
        return tuple(flat.get(label, 0.0) for label in LOAD_COMPONENT_LABELS)
    if isinstance(raw, Mapping):
        named = _named(raw, allow_metadata=False)
        values = tuple(named.get(label, 0.0) for label in LOAD_COMPONENT_LABELS)
    elif isinstance(raw, (list, tuple)) and len(raw) in (3, 6):
        values = tuple(_number(value) for value in raw)
        if len(values) == 3:
            values += (0.0, 0.0, 0.0)
    else:
        raise ValueError("components must be a mapping or a three/six-value sequence.")

    # Do not silently discard a conflicting value in the legacy flat encoding.
    for label, number in zip(LOAD_COMPONENT_LABELS, values, strict=True):
        if label in flat and flat[label] != number:
            raise ValueError(f"conflicting flat and nested load component {label}.")
    return values
