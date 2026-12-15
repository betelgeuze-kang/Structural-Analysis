from copy import deepcopy

import pytest

from scripts.benchmark_rc_candidate_screening import _fingerprint, compare, json_bytes, sha256_bytes


PRICE = {"currency": "XTS", "calibration": "synthetic_not_market"}


def _registry():
    base = {k: [] for k in ("nodes", "loads", "supports", "units", "coordinate_system")}
    base["elements"] = [{"type": "test_element"}]
    rows = [
        {"case_id": f"case-{n}", "design": {"variant": n}, "model_payload": {**base, "variant": n}}
        for n in range(7)
    ]
    rows.append({
        "case_id": "rc-admission-unsupported-element",
        "design": {"variant": 7},
        "model_payload": {**base, "variant": 7, "elements": [{"type": "unsupported_fixture_element"}]},
    })
    return {"baseline_id": "case-2", "cases": rows}


def _solve(model):
    if model["variant"] == 7:
        return {"solver_status": "blocked", "solver_attempted": False, "reason": "not admitted"}
    if model["variant"] == 1:
        return {"solver_status": "failed", "solver_attempted": True, "reason": "test failure"}
    return {"solver_status": "converged", "solver_attempted": True, "reason": "test finished"}


def _price(model, basis):
    number = model["variant"]
    return {
        "quantity": {"concrete_m3": number + 1},
        "material_cost": None if basis is None else {"amount": 20 + number, "currency": "XTS"},
    }


def test_comparison_counts_failures_and_keeps_both_cost_directions():
    registry = _registry()
    report = compare(registry, price_basis=PRICE, source={}, solve=_solve, price=_price)
    assert report["summary"] == {
        "total_count": 8, "converged_count": 6, "blocked_count": 1, "failed_count": 1,
        "solver_attempt_count": 7, "solver_execution_count": 0, "priced_count": 6,
    }
    assert [row["case_id"] for row in report["cases"]] == [row["case_id"] for row in registry["cases"]]
    assert report["cases"][0]["cost_delta"] == {"amount": -2.0, "currency": "XTS"}
    assert report["cases"][3]["cost_delta"] == {"amount": 1.0, "currency": "XTS"}
    for n in (1, 7):
        assert report["cases"][n]["material_cost"] is None
        assert report["cases"][n]["cost_delta"] is None
    assert report["registry_sha256"] == sha256_bytes(json_bytes(registry))
    assert report["replay_sha256"] == _fingerprint(report)
    copied = deepcopy(report)
    copied["cases"][0]["elapsed_seconds"] += 1
    assert _fingerprint(report) == _fingerprint(copied)


def test_no_price_keeps_converged_quantities_but_not_cost():
    report = compare(_registry(), price_basis=None, source={}, solve=_solve, price=_price)
    assert report["price_basis_sha256"] is None
    assert report["summary"]["priced_count"] == 0
    assert report["cases"][0]["quantity"] == {"concrete_m3": 1}
    assert all(row["material_cost"] is None and row["cost_delta"] is None for row in report["cases"])


def test_baseline_failure_never_gives_a_cost_delta():
    registry = _registry()
    registry["baseline_id"] = "case-1"
    report = compare(registry, price_basis=PRICE, source={}, solve=_solve, price=_price)
    assert report["summary"]["priced_count"] == 6
    assert all(row["cost_delta"] is None for row in report["cases"])


def test_changed_loading_is_rejected_before_any_callback():
    registry = _registry()
    registry["cases"][3]["model_payload"]["loads"] = ["another load"]

    def should_not_run(*args):
        raise AssertionError("Cohort must be validated before evaluation.")

    with pytest.raises(ValueError, match="fixed input: loads"):
        compare(registry, price_basis=PRICE, source={}, solve=should_not_run, price=should_not_run)


def test_solver_report_receipt_is_bound_and_retained_before_pricing():
    receipts = {}
    payload = {"status": "ready", "numerical": 0.01}
    digest = sha256_bytes(json_bytes(payload))

    def solve(model):
        row = _solve(model)
        if row["solver_status"] == "converged":
            row.update(result_payload=payload, result_sha256=digest)
        return row

    report = compare(
        _registry(), price_basis=PRICE, source={}, solve=solve, price=_price,
        save_result=receipts.__setitem__,
    )
    assert len(receipts) == 6
    assert receipts["solver-result-01.json"] == json_bytes(payload)
    assert report["cases"][0]["hashes"]["result_sha256"] == digest
    assert report["cases"][0]["hashes"]["result_file"] == "solver-result-01.json"
    assert report["cases"][1]["hashes"]["result_file"] is None
    assert report["cases"][-1]["hashes"]["result_file"] is None

    def bad_hash(model):
        return {**solve(model), "result_sha256": "0" * 64}

    with pytest.raises(ValueError, match="receipt does not match"):
        compare(_registry(), price_basis=PRICE, source={}, solve=bad_hash, price=_price)
