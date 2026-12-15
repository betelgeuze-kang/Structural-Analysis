"""Render the synthetic RC screening contract as one offline HTML document."""

from __future__ import annotations

from datetime import date
from html import escape
from math import isclose, isfinite
from typing import Any


_SCHEMA = "rc_screening_report_v1"
_SCOPE = "synthetic_2d_rc_research_only"
_UNAVAILABLE = "미확인 / Unavailable"
_STATUSES = {
    "converged": "수렴 / Converged",
    "blocked": "보류 / Blocked",
    "failed": "실패 / Failed",
}

_STYLE = """
body { margin: 0; color: #20252b; background: #f7f8fa; font: 1rem/1.55 system-ui, sans-serif; }
main { max-width: 96rem; margin: 0 auto; padding: 1.5rem; }
h1, h2 { line-height: 1.25; }
h1 { margin: 0 0 .8rem; }
.notice, .table-wrap { border: 1px solid #66768a; border-radius: .45rem; background: #fff; padding: .9rem; }
.table-wrap { overflow-x: auto; padding: 0; }
:focus-visible { outline: 3px solid #19468b; outline-offset: 3px; }
table { border-collapse: collapse; width: 100%; font-variant-numeric: tabular-nums; }
caption { text-align: left; font-weight: 650; padding: .85rem; }
th, td { border: 1px solid #a8b1bc; padding: .6rem; text-align: left; vertical-align: top; overflow-wrap: anywhere; }
thead th { background: #e6edf7; }
tbody th { min-width: 6rem; background: #f2f5f9; }
dl { margin: .25rem 0; }
dt { font-weight: 600; margin-top: .3rem; }
dd { margin: 0; }
.summary { display: flex; flex-wrap: wrap; gap: .25rem 1.4rem; }
.case-reason { white-space: pre-wrap; min-width: 9rem; margin: .25rem 0; }
.amount { white-space: nowrap; }
code { overflow-wrap: anywhere; }
@media print {
  body, .notice, .table-wrap { background: #fff; }
  main { padding: 0; }
  .table-wrap { overflow: visible; }
  thead { display: table-header-group; }
}
"""


def _record(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _number(value: Any) -> int | float | None:
    if type(value) not in (int, float):
        return None
    try:
        return value if isfinite(value) else None
    except OverflowError:
        return None


def _scalar(value: Any) -> str:
    if isinstance(value, str):
        return escape(value) if value.strip() else _UNAVAILABLE
    if type(value) is bool:
        return str(value).lower()
    valid_number = _number(value)
    return escape(str(valid_number)) if valid_number is not None else _UNAVAILABLE


def _fields(values: dict) -> str:
    rows = [
        f"<dt>{escape(key)}</dt><dd>{_scalar(value)}</dd>"
        for key, value in values.items()
        if isinstance(key, str) and not isinstance(value, (dict, list, tuple))
    ]
    return "<dl>" + "".join(rows) + "</dl>" if rows else _UNAVAILABLE


def _status(case: dict, supported: bool) -> str:
    value = case.get("solver_status")
    return value if supported and isinstance(value, str) and value in _STATUSES else "unavailable"


def _price_basis(report: dict, supported: bool) -> dict | None:
    basis = _record(report.get("price_basis"))
    if not supported or basis.get("currency") != "XTS" or basis.get("calibration") != "synthetic_not_market":
        return None
    source, as_of = basis.get("source"), basis.get("as_of")
    if not isinstance(source, str) or not source.strip() or not isinstance(as_of, str):
        return None
    try:
        if date.fromisoformat(as_of).isoformat() != as_of:
            return None
    except ValueError:
        return None
    for key in ("concrete_per_m3", "rebar_per_kg"):
        rate = _number(basis.get(key))
        if rate is None or rate < 0:
            return None
    return basis


def _money(value: Any, currency: str, *, signed: bool = False) -> int | float | None:
    if not isinstance(value, dict) or value.get("currency") != currency:
        return None
    amount = _number(value.get("amount"))
    if amount is None or (not signed and amount < 0):
        return None
    return amount


def _shown_money(amount: int | float | None, *, signed: bool = False) -> str:
    if amount is None:
        return _UNAVAILABLE
    magnitude = 0 if amount == 0 else amount
    sign = "+" if signed and magnitude > 0 else ""
    return f'<span class="amount">{sign}{escape(str(magnitude))} XTS</span>'


def _render_case(case: dict, status: str, amount: int | float | None,
                 base: int | float | None, baseline_row: bool, currency: str) -> str:
    case_id = case.get("case_id")
    identifier = escape(case_id, quote=True) if isinstance(case_id, str) else ""
    baseline = "<br><small>기준 / Baseline</small>" if baseline_row else ""
    delta = _money(case.get("cost_delta"), currency, signed=True) if amount is not None and base is not None else None
    if delta is not None and not isclose(delta, amount - base, rel_tol=1e-10, abs_tol=1e-10):
        delta = None
    measurements = _fields(_record(case.get("metrics"))) if status == "converged" else _UNAVAILABLE
    quantities = _fields(_record(case.get("quantity"))) if status == "converged" else _UNAVAILABLE
    reproduction = {
        key: value for key, value in case.items()
        if isinstance(key, str)
        and (key.endswith(("_sha256", "_digest", "_hash")) or key == "elapsed_seconds")
    }
    return (
        f'<tr data-case-id="{identifier}" data-solver-status="{status}">'
        f'<th scope="row">{_scalar(case_id)}{baseline}</th>'
        f'<td>{_fields(_record(case.get("design")))}</td>'
        f'<td><strong>{_STATUSES.get(status, _UNAVAILABLE)}</strong>'
        f'<p class="case-reason">{_scalar(case.get("reason"))}</p></td>'
        f'<td>{measurements}</td><td>{quantities}</td>'
        f'<td data-field="material_cost">{_shown_money(amount)}</td>'
        f'<td data-field="cost_delta">{_shown_money(delta, signed=True)}</td>'
        f'<td>{_fields(reproduction)}</td></tr>'
    )


def render_html(report: dict) -> str:
    """Render recorded synthetic observations; never infer an estimate or approval."""
    report = _record(report)
    supported = report.get("schema_version") == _SCHEMA and report.get("scope") == _SCOPE
    raw_cases = report.get("cases")
    cases = [_record(case) for case in raw_cases] if isinstance(raw_cases, list) else []
    statuses = [_status(case, supported) for case in cases]
    basis = _price_basis(report, supported)
    currency = "XTS" if basis else ""
    amounts = [
        _money(case.get("material_cost"), currency) if basis and status == "converged" else None
        for case, status in zip(cases, statuses)
    ]
    baseline_id = report.get("baseline_id")
    baseline_rows = [
        index for index, case in enumerate(cases)
        if isinstance(baseline_id, str) and baseline_id.strip() and case.get("case_id") == baseline_id
    ]
    baseline_row = baseline_rows[0] if len(baseline_rows) == 1 else None
    baseline_amount = amounts[baseline_row] if baseline_row is not None else None
    rows = "".join(
        _render_case(case, status, amount, baseline_amount, index == baseline_row, currency)
        for index, (case, status, amount) in enumerate(zip(cases, statuses, amounts))
    )
    if not rows:
        rows = '<tr><td colspan="8">표시할 후보가 없습니다. / No cases available.</td></tr>'

    attempts = _record(report.get("summary")).get("solver_attempt_count")
    inspectable = supported and isinstance(raw_cases, list)
    if not inspectable or type(attempts) is not int or not 0 <= attempts <= len(cases):
        attempts = None
    counts = [
        ("후보 / Cases", len(cases)), ("수렴 / Converged", statuses.count("converged")),
        ("보류 / Blocked", statuses.count("blocked")), ("실패 / Failed", statuses.count("failed")),
        ("상태 미확인 / Unknown", statuses.count("unavailable")), ("실행 시도 / Solver attempts", attempts),
        ("표시된 재료비 / Priced rows", sum(amount is not None for amount in amounts)),
    ]
    summary = "".join(
        f"<div><dt>{label}</dt><dd>{_scalar(value if inspectable else None)}</dd></div>"
        for label, value in counts
    )
    source = _fields(_record(report.get("source")))
    contract = _fields({key: report.get(key) for key in ("schema_version", "scope", "baseline_id")})
    pricing = _fields({key: basis[key] for key in (
        "currency", "as_of", "source", "calibration", "concrete_per_m3", "rebar_per_kg",
    )}) if basis else "<p>검증 가능한 합성 단가 근거가 없어 금액을 숨겼습니다. / No valid synthetic price basis; amounts hidden.</p>"
    schema_note = "" if supported else "<p>지원되지 않는 보고서 형식 또는 범위입니다. / Unrecognized report schema or scope.</p>"
    return f"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>합성 RC 후보 스크리닝 / Synthetic RC screening</title>
<style>{_STYLE}</style>
</head>
<body>
<main>
<h1>합성 RC 후보 스크리닝 <span lang="en">/ Synthetic RC screening</span></h1>
<p class="notice">합성 2D 연구 사례입니다. 솔버 수렴은 설계 승인, 법규 적합, 안전 또는 실제 공사비 절감을 의미하지 않습니다.
<span lang="en">Research only, not a design approval, code-compliance check, or construction-savings claim.</span>
XTS는 합성 단위이며 원화나 시장 가격이 아닙니다. <span lang="en">XTS is a synthetic unit, not KRW or a market price.</span></p>
{schema_note}
<h2>실행 요약 <span lang="en">/ Run summary</span></h2>
<dl class="summary">{summary}</dl>
<h2>출처 <span lang="en">/ Source</span></h2>
{contract}
{source}
<h2>합성 단가 근거 <span lang="en">/ Synthetic price basis</span></h2>
{pricing}
<p id="delta-help">Δ = 후보 재료비 − 기준 재료비. 음수는 같은 합성 단가에서 더 낮다는 뜻입니다.
<span lang="en">Negative means lower against the same synthetic baseline. No ranking or approval is implied.</span></p>
<div class="table-wrap" role="region" aria-label="후보 비교 / Case comparison" tabindex="0">
<table aria-describedby="delta-help">
<caption>후보별 기록 <span lang="en">/ Recorded cases</span></caption>
<thead><tr>
<th scope="col">후보 / Case</th><th scope="col">설계 입력 / Inputs</th>
<th scope="col">솔버 / Solver</th><th scope="col">관측값 / Observations</th>
<th scope="col">물량 / Quantity</th><th scope="col">재료비 / Material cost</th>
<th scope="col">기준 대비 / Δ vs baseline</th><th scope="col">재현 근거 / Provenance</th>
</tr></thead>
<tbody>{rows}</tbody>
</table>
</div>
</main>
</body>
</html>
"""
