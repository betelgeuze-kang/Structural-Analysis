#!/usr/bin/env python3
"""Fixed, synthetic 2D RC candidate comparison. Not a design acceptance tool."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_VERSION = "rc_screening_report_v1"
SCOPE = "synthetic_2d_rc_research_only"
STATUSES = ("converged", "blocked", "failed")


def json_bytes(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _file_sha(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def _validate_registry(registry: dict[str, Any]) -> list[dict[str, Any]]:
    cases = registry["cases"]
    if not isinstance(cases, list) or not 8 <= len(cases) <= 12:
        raise ValueError("The preregistered cohort must contain 8–12 cases.")
    ids = [case["case_id"] for case in cases]
    if any(not isinstance(key, str) or not key.strip() for key in ids) or len(set(ids)) != len(ids):
        raise ValueError("Candidate IDs must be unique, non-empty strings.")
    if ids.count(registry["baseline_id"]) != 1:
        raise ValueError("Exactly one baseline is required.")
    template = next(case["model_payload"] for case in cases if case["case_id"] == registry["baseline_id"])
    for case in cases:
        model = case["model_payload"]
        if not isinstance(model, dict) or not isinstance(case["design"], dict):
            raise ValueError("Each case must declare a model and design object.")
        for key in ("nodes", "loads", "supports", "units", "coordinate_system"):
            if key not in template or key not in model or json_bytes(model[key]) != json_bytes(template[key]):
                raise ValueError(f"Candidate changed fixed input: {key}")
        expected_elements = template["elements"]
        if case["case_id"] == "rc-admission-unsupported-element":
            # The single declared rejection exercise changes only the element type.
            expected_elements = json.loads(json_bytes(expected_elements))
            expected_elements[0]["type"] = "unsupported_fixture_element"
        if json_bytes(model["elements"]) != json_bytes(expected_elements):
            raise ValueError("Candidate changed fixed element topology.")
    return cases


def _amount(price: Any, expected_currency: object) -> float | None:
    if not isinstance(price, dict) or price.get("currency") != expected_currency:
        return None
    value = price.get("amount")
    if type(value) not in (int, float):
        return None
    try:
        value = float(value)
    except OverflowError:
        return None
    return value if math.isfinite(value) and value >= 0 else None


def _fingerprint(report: dict[str, Any]) -> str:
    stable = {key: value for key, value in report.items() if key != "replay_sha256"}
    stable["cases"] = [
        {key: value for key, value in row.items() if key != "elapsed_seconds"}
        for row in report["cases"]
    ]
    return sha256_bytes(json_bytes(stable))


def compare(
    registry: dict[str, Any],
    *,
    price_basis: dict[str, Any] | None,
    source: dict[str, Any],
    solve: Callable[[dict[str, Any]], dict[str, Any]],
    price: Callable[[dict[str, Any], dict[str, Any] | None], dict[str, Any]],
    save_result: Callable[[str, bytes], None] | None = None,
) -> dict[str, Any]:
    if price_basis is not None and (
        price_basis.get("calibration") != "synthetic_not_market"
        or price_basis.get("currency") != "XTS"
    ):
        raise ValueError("Only the declared synthetic non-market price basis is supported.")
    rows = []
    for number, case in enumerate(_validate_registry(registry), 1):
        # Round-trip a canonical copy to prevent adapters mutating the registered input.
        model_bytes = json_bytes(case["model_payload"])
        start = time.perf_counter()
        outcome = solve(json.loads(model_bytes))
        duration = time.perf_counter() - start
        status = outcome["solver_status"]
        attempted = outcome["solver_attempted"]
        if status not in STATUSES or type(attempted) is not bool or (status == "converged" and not attempted):
            raise ValueError("Solver adapter returned an inconsistent receipt.")
        result = outcome.get("result_payload")
        result_digest = outcome.get("result_sha256")
        result_file = None
        if result is not None:
            result_bytes = json_bytes(result)
            if result_digest != sha256_bytes(result_bytes):
                raise ValueError("Solver receipt does not match its reported SHA-256.")
            if save_result is not None:
                result_file = f"solver-result-{number:02d}.json"
                save_result(result_file, result_bytes)
        elif result_digest is not None:
            raise ValueError("Solver returned a result digest without a result receipt.")
        quantity = material_cost = None
        cost_reason = "no_price_for_unverified_case"
        if status == "converged":
            prices = price(json.loads(model_bytes), price_basis)
            quantity = prices.get("quantity")
            cost_reason = prices.get("reason")
            if price_basis is not None:
                currency = price_basis.get("currency")
                value = _amount(prices.get("material_cost"), currency)
                if isinstance(currency, str) and currency and value is not None:
                    material_cost = {"amount": value, "currency": currency}
        rows.append({
            "case_id": case["case_id"],
            "design": case["design"],
            "solver_status": status,
            "solver_attempted": attempted,
            "reason": outcome["reason"],
            "metrics": outcome.get("metrics", {}),
            "solver_provenance": outcome.get("solver_provenance", {}),
            "quantity": quantity,
            "material_cost": material_cost,
            "cost_reason": cost_reason,
            "cost_delta": None,
            "hashes": {
                "model_sha256": sha256_bytes(model_bytes),
                "result_sha256": result_digest,
                "result_file": result_file,
            },
            "elapsed_seconds": round(duration, 9),
        })
    base = next(row for row in rows if row["case_id"] == registry["baseline_id"])
    if base["material_cost"] is not None:
        for row in rows:
            if row["material_cost"] is not None:
                row["cost_delta"] = {
                    "amount": round(row["material_cost"]["amount"] - base["material_cost"]["amount"], 6),
                    "currency": base["material_cost"]["currency"],
                }
    counts = Counter(row["solver_status"] for row in rows)
    report = {
        "schema_version": SCHEMA_VERSION,
        "scope": SCOPE,
        "claim_boundary": "solver_completion_is_not_design_acceptance; synthetic_prices_not_market_quotes",
        "source": source,
        "registry_sha256": sha256_bytes(json_bytes(registry)),
        "price_basis": price_basis,
        "price_basis_sha256": None if price_basis is None else sha256_bytes(json_bytes(price_basis)),
        "baseline_id": registry["baseline_id"],
        "cost_delta_semantics": "candidate_minus_baseline; null_if_either_case_is_not_priced",
        "summary": {
            "total_count": len(rows),
            **{f"{status}_count": counts[status] for status in STATUSES},
            "solver_attempt_count": sum(row["solver_attempted"] for row in rows),
            "solver_execution_count": sum(
                row["solver_provenance"].get("solver_executed") is True for row in rows
            ),
            "priced_count": sum(row["material_cost"] is not None for row in rows),
        },
        "cases": rows,
    }
    report["replay_sha256"] = _fingerprint(report)
    return report


def _source() -> dict[str, Any]:
    paths = (
        "scripts/benchmark_rc_candidate_screening.py",
        "scripts/rc_screening_candidates.py",
        "scripts/rc_screening_solver.py",
        "scripts/rc_screening_price.py",
        "scripts/rc_screening_report.py",
        "examples/public_rc_fiber_frame_cantilever.json",
    )
    try:
        revision = subprocess.check_output(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        revision = None
    return {"commit": revision, "file_sha256": {p: _file_sha(ROOT / p) for p in paths}}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True, help="New directory for the comparison.")
    parser.add_argument("--no-price", action="store_true", help="Show verifiable quantities, but do not use demo prices.")
    args = parser.parse_args(argv)
    sys.path.insert(0, str(ROOT / "src"))
    sys.path.insert(0, str(ROOT / "scripts"))
    from rc_screening_candidates import make_registry
    from rc_screening_price import SYNTHETIC_PRICE_BASIS, price_case
    from rc_screening_report import render_html
    from rc_screening_solver import solve_case

    registry = make_registry()
    _validate_registry(registry)
    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=False)
    prereg = json_bytes(registry)
    (output / "registry.json").write_bytes(prereg)  # committed before any solve is attempted
    receipts: dict[str, bytes] = {}
    report = compare(
        registry,
        price_basis=None if args.no_price else SYNTHETIC_PRICE_BASIS,
        source=_source(),
        solve=solve_case,
        price=price_case,
        save_result=receipts.__setitem__,
    )
    files = {
        **receipts,
        "report.json": json_bytes(report),
        "report.html": render_html(report).encode("utf-8"),
    }
    for name, content in files.items():
        (output / name).write_bytes(content)
    manifest = {"registry.json": prereg, **files}
    (output / "SHA256SUMS").write_text(
        "".join(f"{sha256_bytes(manifest[name])}  {name}\n" for name in sorted(manifest)), encoding="ascii"
    )
    print(json.dumps(report["summary"], sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
