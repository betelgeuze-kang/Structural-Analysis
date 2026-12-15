#!/usr/bin/env python3
"""Check Sprint 1 synthetic RC screening receipts without running a solver.

Exit 0 is an artifact consistency check, not independent numerical validation,
design approval, a benchmark speedup, or an authentication of the producer.
"""
from __future__ import annotations

import argparse
from collections import Counter
from hashlib import sha256
from html.parser import HTMLParser
import json
from math import isclose, isfinite
from pathlib import Path
import re
import sys
from typing import Any, NoReturn

_SCHEMA = "rc_screening_report_v1"
_SCOPE = "synthetic_2d_rc_research_only"
_REGISTRY_SCHEMA = "structural-analysis-rc-screening-candidates.v1"
_REGISTRY_SCOPE = "synthetic_bounded_rc_cantilever"
_ARTIFACTS = ("registry.json", "report.json", "report.html")
_STATUSES = ("converged", "blocked", "failed")
_HEX = re.compile(r"[0-9a-f]{64}\Z")
_MAX_BYTES = 8 * 1024 * 1024


class VerificationError(ValueError):
    """The receipts are missing, malformed, or inconsistent."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise VerificationError(message)


def _read(directory: Path, name: str) -> bytes:
    path = directory / name
    _require(not path.is_symlink() and path.is_file(), f"{name}: expected a regular file")
    with path.open("rb") as stream:
        content = stream.read(_MAX_BYTES + 1)
    _require(0 < len(content) <= _MAX_BYTES, f"{name}: invalid file size")
    return content


def _sha(raw: bytes) -> str:
    return sha256(raw).hexdigest()


def _canonical(value: Any) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        + "\n"
    ).encode("utf-8")


def _json_digest(value: Any) -> str:
    return _sha(_canonical(value))


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        _require(key not in result, "duplicate JSON key")
        result[key] = value
    return result


def _reject_constant(_token: str) -> NoReturn:
    raise VerificationError("nonfinite JSON number")


def _finite_float(token: str) -> float:
    value = float(token)
    _require(isfinite(value), "nonfinite JSON number")
    return value


def _object(value: Any, where: str) -> dict[str, Any]:
    _require(isinstance(value, dict), f"{where}: expected an object")
    return value


def _load(raw: bytes, where: str) -> dict[str, Any]:
    try:
        result = json.loads(
            raw.decode("utf-8"), object_pairs_hook=_unique,
            parse_constant=_reject_constant, parse_float=_finite_float,
        )
    except (ValueError, UnicodeError, RecursionError) as error:
        raise VerificationError(f"{where}: {error}") from error
    return _object(result, where)


def _text(value: Any, where: str) -> str:
    _require(isinstance(value, str) and bool(value.strip()), f"{where}: missing text")
    return value


def _number(value: Any, where: str) -> float:
    _require(type(value) in (int, float), f"{where}: expected a finite number")
    try:
        number = float(value)
    except OverflowError as error:
        raise VerificationError(f"{where}: expected a finite number") from error
    _require(isfinite(number), f"{where}: expected a finite number")
    return number


def _bool(value: Any, where: str) -> bool:
    _require(type(value) is bool, f"{where}: expected a boolean")
    return value


def _hex(value: Any, where: str) -> str:
    _require(isinstance(value, str) and _HEX.fullmatch(value) is not None,
             f"{where}: expected lowercase SHA-256 hex")
    return value


def _manifest(raw: bytes, files: dict[str, bytes]) -> None:
    seen: set[str] = set()
    for row in raw.decode("ascii").splitlines():
        digest, sep, name = row.partition("  ")
        _require(bool(sep) and name in files and name not in seen,
                 "SHA256SUMS: unexpected or repeated file")
        _require(_hex(digest, f"SHA256SUMS:{name}") == _sha(files[name]),
                 f"SHA256SUMS: {name} digest mismatch")
        seen.add(name)
    _require(seen == set(files), "SHA256SUMS: missing file")


def _rows(value: Any, where: str) -> dict[str, dict[str, Any]]:
    _require(isinstance(value, list), f"{where}: expected an array")
    result: dict[str, dict[str, Any]] = {}
    for index, row in enumerate(value):
        row = _object(row, f"{where}[{index}]")
        case = _text(row.get("case_id"), f"{where}[{index}].case_id")
        _require(case == case.strip() and case not in result, f"{where}: invalid or duplicate case id")
        result[case] = row
    return result


def _money(value: Any, where: str, *, signed: bool) -> tuple[float, str] | None:
    if value is None:
        return None
    fields = _object(value, where)
    amount = _number(fields.get("amount"), f"{where}.amount")
    currency = _text(fields.get("currency"), f"{where}.currency")
    _require(signed or amount >= 0, f"{where}: negative material cost")
    return amount, currency


class _ScreeningHTML(HTMLParser):
    """Read table labels without loading a browser or executing report content."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[tuple[dict[str, str | None], list[tuple[str | None, str, list[str]]]]] = []
        self.row: tuple[dict[str, str | None], list[tuple[str | None, str, list[str]]]] | None = None
        self.cell: list[str] | None = None
        self.field: str | None = None
        self.bold_labels: list[str] = []
        self.bold: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        _require(tag not in {"script", "iframe", "frame", "object", "embed", "form"},
                 "report.html: expected a static report")
        _require(all(not key.startswith("on") for key, _value in attrs),
                 "report.html: active handler is not part of the static report")
        if tag == "tr":
            _require(self.row is None, "report.html: nested table row")
            self.row = (dict(attrs), [])
        elif tag in {"td", "th"} and self.row is not None:
            _require(self.cell is None, "report.html: nested table cell")
            self.cell = []
            self.field = dict(attrs).get("data-field")
            self.bold_labels = []
        elif tag == "br" and self.cell is not None:
            self.cell.append("\n")
        elif tag == "strong" and self.cell is not None:
            _require(self.bold is None, "report.html: nested status label")
            self.bold = []

    def handle_data(self, data: str) -> None:
        if self.cell is not None:
            self.cell.append(data)
        if self.bold is not None:
            self.bold.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "strong" and self.bold is not None:
            self.bold_labels.append("".join(self.bold).strip())
            self.bold = None
        elif tag in {"td", "th"} and self.row is not None and self.cell is not None:
            _require(self.bold is None, "report.html: unclosed status label")
            self.row[1].append((self.field, "".join(self.cell).strip(), self.bold_labels))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            _require(self.cell is None, "report.html: unclosed table cell")
            self.rows.append(self.row)
            self.row = None


def _check_shown_money(
    text: str | None, expected: tuple[float, str] | None, where: str, *, signed: bool,
) -> None:
    _require(text is not None, f"{where}: missing financial cell")
    if expected is None:
        _require(text == "미확인 / Unavailable", f"{where}: unknown price was not hidden")
        return
    number, sep, currency = text.rpartition(" ")
    _require(
        bool(sep) and currency == expected[1]
        and re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", number) is not None
        and float(number) == expected[0],
        f"{where}: displayed amount or currency differs from JSON",
    )
    if signed and expected[0] > 0:
        _require(number.startswith("+"), f"{where}: missing positive sign")


def _check_html(
    raw: bytes, cases: dict[str, str], costs: dict[str, tuple[float, str] | None],
    deltas: dict[str, tuple[float, str] | None],
) -> None:
    document = _ScreeningHTML()
    document.feed(raw.decode("utf-8"))
    document.close()
    _require(document.row is None, "report.html: unclosed table row")
    seen: set[str] = set()
    for attrs, cells in document.rows:
        case = attrs.get("data-case-id")
        if case is None:
            continue  # The table heading is not a result row.
        _require(case in cases and case not in seen, "report.html: unexpected or duplicate case row")
        labels = [label for _field, text, bold in cells for label in [text, *bold]]
        visible_statuses = {label.rsplit(" / ", 1)[-1].casefold() for label in labels}
        visible_ids = {text.partition("\n")[0].strip() for _field, text, _bold in cells}
        _require(attrs.get("data-solver-status") == cases[case] and case in visible_ids
                 and cases[case] in visible_statuses,
                 f"report.html: inconsistent displayed case row {case}")
        fields = [field for field, _text, _bold in cells if field is not None]
        _require(len(fields) == len(set(fields)), f"report.html: duplicate data-field for {case}")
        displayed = {field: text for field, text, _bold in cells if field is not None}
        _check_shown_money(displayed.get("material_cost"), costs[case],
                           f"report.html:{case}.material_cost", signed=False)
        _check_shown_money(displayed.get("cost_delta"), deltas[case],
                           f"report.html:{case}.cost_delta", signed=True)
        seen.add(case)
    _require(seen == set(cases), "report.html: missing case rows")


def verify_rc_screening_report(
    directory: Path, *, expect_no_price: bool = False, require_converged_raw: bool = False,
) -> dict[str, Any]:
    """Verify local screening artifacts and return an informational count summary."""
    files = {name: _read(directory, name) for name in _ARTIFACTS}
    report = _load(files["report.json"], "report.json")
    registry = _load(files["registry.json"], "registry.json")
    _require(report.get("schema_version") == _SCHEMA, "report: unexpected schema")
    _require(report.get("scope") == _SCOPE, "report: unexpected scope")
    _require(_hex(report.get("registry_sha256"), "registry_sha256") == _sha(files["registry.json"]),
             "registry_sha256: does not bind the exact registry file")
    source = _object(report.get("source"), "source")
    commit = _text(source.get("commit"), "source.commit")
    _require(re.fullmatch(r"[0-9a-f]{40}", commit) is not None, "source.commit: expected full Git revision")
    source_hashes = _object(source.get("file_sha256"), "source.file_sha256")
    _require(bool(source_hashes), "source.file_sha256: empty provenance")
    for value in source_hashes.values():
        _hex(value, "recorded source file digest")

    _require(registry.get("schema_version") == _REGISTRY_SCHEMA and registry.get("scope") == _REGISTRY_SCOPE,
             "registry: unexpected schema or scope")
    cases = _rows(report.get("cases"), "report.cases")
    entries = _rows(registry.get("cases"), "registry.cases")
    _require(8 <= len(cases) <= 12, "report.cases: expected 8–12 fixed synthetic cases")
    _require(set(cases) == set(entries), "registry: case ids do not match the report")
    baseline = _text(report.get("baseline_id"), "baseline_id")
    _require(baseline in cases and registry.get("baseline_id") == baseline,
             "baseline_id: unknown case or registry mismatch")

    _require("price_basis" in report and "price_basis_sha256" in report,
             "report: missing price basis or its digest")
    basis = report["price_basis"]
    if expect_no_price:
        _require(basis is None, "expected an unpriced report")
    if basis is None:
        _require(report["price_basis_sha256"] is None, "unpriced report has a price digest")
        rates = None
    else:
        basis = _object(basis, "price_basis")
        _require(_hex(report["price_basis_sha256"], "price_basis_sha256") == _json_digest(basis),
                 "price_basis_sha256: digest mismatch")
        _require(basis.get("currency") == "XTS" and basis.get("calibration") == "synthetic_not_market",
                 "price_basis: expected the synthetic XTS price table, not a market price")
        rates = tuple(_number(basis.get(key), f"price_basis.{key}")
                      for key in ("concrete_per_m3", "rebar_per_kg"))
        _require(all(rate > 0 for rate in rates), "price_basis: expected positive rates")

    stats: Counter[str] = Counter()
    statuses: dict[str, str] = {}
    costs: dict[str, tuple[float, str] | None] = {}
    deltas: dict[str, tuple[float, str] | None] = {}
    preflight_block = False
    for index, (case, row) in enumerate(cases.items(), start=1):
        need = {"design", "solver_status", "solver_attempted", "solver_provenance",
                "reason", "metrics", "quantity", "material_cost", "cost_delta", "hashes",
                "elapsed_seconds"}
        _require(need <= set(row), f"{case}: missing required case fields")
        entry = entries[case]
        hashes = _object(row["hashes"], f"{case}.hashes")
        _require({"model_sha256", "result_sha256", "result_file"} <= set(hashes),
                 f"{case}: missing model or solver receipt binding")
        design = _object(row["design"], f"{case}.design")
        _require(_canonical(entry.get("design")) == _canonical(design),
                 f"{case}: registry design mismatch")
        _require(_hex(hashes["model_sha256"], f"{case}.model_sha256")
                 == _json_digest(_object(entry.get("model_payload"), f"{case}.registry model")),
                 f"{case}: registry model payload digest mismatch")
        _require(_number(row["elapsed_seconds"], f"{case}.elapsed_seconds") >= 0,
                 f"{case}: negative elapsed time")

        status = row["solver_status"]
        _require(isinstance(status, str) and status in _STATUSES, f"{case}: invalid solver status")
        attempted = _bool(row["solver_attempted"], f"{case}.solver_attempted")
        provenance = _object(row["solver_provenance"], f"{case}.solver_provenance")
        executed = _bool(provenance.get("solver_executed"), f"{case}.solver_executed")
        _require(provenance.get("source_commit_sha", commit) == commit,
                 f"{case}: solver provenance source revision mismatch")
        _require(not executed or attempted, f"{case}: solver executed without an attempted entrypoint")
        if status == "converged":
            _require(executed, f"{case}: convergence without a solver execution")
            _require(bool(_object(row["metrics"], f"{case}.metrics")), f"{case}: missing metrics")
        else:
            _text(row["reason"], f"{case}.reason")
        result_file, result_sha = hashes["result_file"], hashes["result_sha256"]
        _require((result_file is None) == (result_sha is None), f"{case}: incomplete solver receipt binding")
        if result_file is not None:
            expected_name = f"solver-result-{index:02d}.json"
            _require(result_file == expected_name, f"{case}: unexpected solver receipt name")
            raw = _read(directory, expected_name)
            _require(_hex(result_sha, f"{case}.result_sha256") == _sha(raw),
                     f"{case}: solver receipt digest mismatch")
            receipt = _load(raw, expected_name)
            _require(raw == _canonical(receipt), f"{case}: raw solver receipt is not canonical JSON")
            metrics = _object(receipt.get("metrics"), f"{case}.raw metrics")
            _require("solver_executed" in metrics and metrics["solver_executed"] is executed,
                     f"{case}: raw solver execution flag mismatch")
            if status == "converged":
                authority = _object(receipt.get("authority"), f"{case}.raw authority")
                _require(receipt.get("status") == "ready" and receipt.get("contract_pass") is True
                         and authority.get("engineering_design") == "not_authoritative",
                         f"{case}: raw solver result does not support research-only convergence")
            for raw_field, provenance_field in (
                ("result_hash", "engine_result_hash"),
                ("canonical_model_checksum", "canonical_model_checksum"),
            ):
                if provenance_field in provenance:
                    _require(receipt.get(raw_field) == provenance[provenance_field],
                             f"{case}: raw solver {raw_field} disagrees with provenance")
            files[expected_name] = raw
            stats["raw_receipts"] += 1
        elif status == "converged":
            stats["converged_without_raw"] += 1
            _require(not require_converged_raw, f"{case}: missing raw result for a converged case")

        costs[case] = _money(row["material_cost"], f"{case}.material_cost", signed=False)
        deltas[case] = _money(row["cost_delta"], f"{case}.cost_delta", signed=True)
        if status != "converged" or basis is None:
            _require(costs[case] is None and deltas[case] is None,
                     f"{case}: pricing on an unpriced or nonconverged case")
        if costs[case] is not None and rates is not None:
            quantity = _object(row["quantity"], f"{case}.quantity")
            concrete = _number(quantity.get("concrete_m3"), f"{case}.quantity.concrete_m3")
            rebar = _number(quantity.get("rebar_kg"), f"{case}.quantity.rebar_kg")
            _require(concrete > 0 and rebar > 0 and quantity.get("structural_steel_kg") is None,
                     f"{case}: invalid quantity basis for RC material-only cost")
            expected_material = concrete * rates[0] + rebar * rates[1]
            amount, currency = costs[case]
            _require(currency == "XTS", f"{case}: price currency differs from its basis")
            _require(isclose(amount, expected_material, rel_tol=1e-12, abs_tol=1e-12),
                     f"{case}: amount differs from concrete/rebar quantities times rates")
        preflight_block |= status == "blocked" and not executed
        statuses[case] = status
        stats[status] += 1
        stats["attempted"] += int(attempted)
        stats["executed"] += int(executed)
        stats["priced"] += int(costs[case] is not None)

    _manifest(_read(directory, "SHA256SUMS"), files)
    _require(preflight_block, "report: intentional preflight block missing")
    _require(stats["converged"] > 0, "report: no converged synthetic case")
    expected = {
        "total_count": len(cases), "converged_count": stats["converged"],
        "blocked_count": stats["blocked"], "failed_count": stats["failed"],
        "solver_attempt_count": stats["attempted"], "solver_execution_count": stats["executed"],
        "priced_count": stats["priced"],
    }
    summary = _object(report.get("summary"), "summary")
    for name, expected_count in expected.items():
        supplied = summary.get(name)
        _require(type(supplied) is int and supplied == expected_count, f"summary: {name} mismatch")

    root_cost = costs[baseline]
    for case, amount in costs.items():
        delta = deltas[case]
        if amount is None or root_cost is None:
            _require(delta is None, f"{case}: cost delta without both prices")
        else:
            _require(amount[1] == root_cost[1], f"{case}: material price currency differs from baseline")
            _require(delta == (round(amount[0] - root_cost[0], 6), amount[1]),
                     f"{case}: cost delta differs from candidate minus baseline")

    replay = {key: value for key, value in report.items() if key != "replay_sha256"}
    replay["cases"] = [
        {key: value for key, value in row.items() if key != "elapsed_seconds"}
        for row in report["cases"]
    ]
    replay_sha = _hex(report.get("replay_sha256"), "replay_sha256")
    _require(replay_sha == _json_digest(replay), "replay_sha256: deterministic payload digest mismatch")
    _check_html(files["report.html"], statuses, costs, deltas)
    return {
        "status": "artifact_consistency_pass",
        "scope": _SCOPE,
        "replay_sha256": replay_sha,
        "numerical_truth_or_design_approval_verified": False,
        "raw_solver_receipt_count": stats["raw_receipts"],
        "converged_without_raw_count": stats["converged_without_raw"],
        **expected,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--expect-no-price", action="store_true")
    parser.add_argument("--require-converged-raw", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = verify_rc_screening_report(
            args.output_dir, expect_no_price=args.expect_no_price,
            require_converged_raw=args.require_converged_raw,
        )
    except (OSError, ValueError, RecursionError) as error:
        print(f"rc screening verification failed: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
