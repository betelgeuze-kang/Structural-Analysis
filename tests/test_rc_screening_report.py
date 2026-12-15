"""Contract tests for a standalone, offline RC screening report."""

from copy import deepcopy
from html.parser import HTMLParser
from pathlib import Path
from runpy import run_path
import unittest


RENDERER = Path(__file__).resolve().parents[1] / "scripts" / "rc_screening_report.py"


class Document(HTMLParser):
    def __init__(self, html: str):
        super().__init__()
        self.tags = []
        self.financial_cells = {}
        self._row = None
        self._cell = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.tags.append((tag, attrs))
        if tag == "tr" and "data-case-id" in attrs:
            self._row = self.financial_cells.setdefault(attrs["data-case-id"], {})
        if tag == "td" and self._row is not None and "data-field" in attrs:
            self._cell = attrs["data-field"]
            self._row[self._cell] = ""

    def handle_endtag(self, tag):
        if tag == "td":
            self._cell = None
        if tag == "tr":
            self._row = None

    def handle_data(self, data):
        if self._row is not None and self._cell:
            self._row[self._cell] += data


def case(case_id, status, amount, delta, *, currency="XTS"):
    return {
        "case_id": case_id,
        "design": {"fixture": "synthetic"},
        "solver_status": status,
        "reason": "Recorded fixture observation",
        "metrics": {"max_abs_uy_m": 0.001},
        "quantity": {"concrete_m3": 1.0, "rebar_kg": 20.0, "structural_steel_kg": None},
        "material_cost": {"amount": amount, "currency": currency},
        "cost_delta": {"amount": delta, "currency": currency},
        "model_sha256": "fixture-model-id",
        "result_sha256": "fixture-result-id",
        "elapsed_seconds": 0.123,
    }


def report_with_prices():
    return {
        "schema_version": "rc_screening_report_v1",
        "scope": "synthetic_2d_rc_research_only",
        "baseline_id": "base",
        "source": {"kind": "synthetic fixture, not a model result"},
        "price_basis": {
            "currency": "XTS", "as_of": "2026-12-15", "source": "sprint1_synthetic_fixture_v1",
            "calibration": "synthetic_not_market", "concrete_per_m3": 100.0, "rebar_per_kg": 2.0,
        },
        "summary": {"solver_attempt_count": 4},
        "cases": [
            case("base", "converged", 140, 0),
            case("less", "converged", 120, -20),
            case("more", "converged", 160, 20),
            case("hold", "blocked", 130, -10),
            case("bad", "failed", 145, 5),
            case("unknown", "approved", 135, -5),
        ],
    }


class RcScreeningReportTest(unittest.TestCase):
    def test_standalone_table_escapes_untrusted_text(self):
        render_html = run_path(str(RENDERER))["render_html"]
        report = {
            "schema_version": "rc_screening_report_v1",
            "scope": "synthetic_2d_rc_research_only",
            "source": {},
            "baseline_id": "B <1> & base",
            "price_basis": None,
            "summary": {
                "total_count": 1, "converged_count": 0, "blocked_count": 1,
                "failed_count": 0, "solver_attempt_count": 0, "priced_count": 0,
            },
            "cases": [{
                "case_id": "B <1> & base", "design": {"profile": "Fixture & review"},
                "solver_status": "blocked", "reason": 'Missing <unit> "x"',
                "metrics": None, "quantity": None, "material_cost": None, "cost_delta": None,
            }],
        }
        value = render_html(report)
        tags = Document(value).tags
        self.assertTrue(value.lstrip().lower().startswith("<!doctype html>"))
        self.assertEqual(sum(name == "table" for name, _ in tags), 1)
        self.assertTrue(any(name == "caption" for name, _ in tags))
        self.assertTrue(any(name == "th" and attrs.get("scope") == "col" for name, attrs in tags))
        self.assertTrue(any(name == "th" and attrs.get("scope") == "row" for name, attrs in tags))
        self.assertFalse(any(name in {"script", "iframe", "link", "img"} for name, _ in tags))
        self.assertFalse(any(key in attrs for name, attrs in tags for key in ("href", "src")))
        self.assertIn("B &lt;1&gt; &amp; base", value)
        self.assertIn("Missing &lt;unit&gt; &quot;x&quot;", value)
        self.assertIn("Blocked", value)
        self.assertIn("not a design approval", value)

    def test_show_only_converged_xts_prices_and_signed_deltas(self):
        render_html = run_path(str(RENDERER))["render_html"]
        value = render_html(report_with_prices())
        document = Document(value)
        cells = document.financial_cells
        self.assertEqual(cells["base"], {"material_cost": "140 XTS", "cost_delta": "0 XTS"})
        self.assertEqual(cells["less"], {"material_cost": "120 XTS", "cost_delta": "-20 XTS"})
        self.assertEqual(cells["more"], {"material_cost": "160 XTS", "cost_delta": "+20 XTS"})
        for case_id in ("hold", "bad", "unknown"):
            with self.subTest(case_id=case_id):
                self.assertTrue(all("Unavailable" in v for v in cells[case_id].values()))
        self.assertIn(("tr", {"data-case-id": "bad", "data-solver-status": "failed"}), document.tags)
        self.assertIn(("tr", {"data-case-id": "unknown", "data-solver-status": "unavailable"}), document.tags)
        self.assertIn("fixture-result-id", value)
        self.assertIn("structural_steel_kg", value)
        self.assertIn("XTS is a synthetic unit, not KRW or a market price", value)

    def test_distinct_equal_prices_keep_case_ids_and_input_order(self):
        render_html = run_path(str(RENDERER))["render_html"]
        report = report_with_prices()
        report["cases"].insert(2, case("same price, separate case", "converged", 120, -20))
        document = Document(render_html(report))
        self.assertEqual(
            list(document.financial_cells),
            ["base", "less", "same price, separate case", "more", "hold", "bad", "unknown"],
        )
        self.assertEqual(document.financial_cells["less"], document.financial_cells["same price, separate case"])

    def test_missing_or_non_synthetic_basis_withholds_amounts(self):
        render_html = run_path(str(RENDERER))["render_html"]
        complete = report_with_prices()
        invalid_bases = [None, {}, {"currency": "XTS", "calibration": "synthetic_not_market"}]
        for key, value in (
            ("source", ""), ("as_of", "2026-02-31"), ("calibration", "market"),
            ("currency", "KRW"), ("rebar_per_kg", float("inf")), ("concrete_per_m3", True),
        ):
            invalid_bases.append({**complete["price_basis"], key: value})
        for index, basis in enumerate(invalid_bases):
            with self.subTest(basis=index):
                value = render_html({**complete, "price_basis": basis})
                cells = Document(value).financial_cells["less"]
                self.assertTrue(all("Unavailable" in v for v in cells.values()))
        unsupported = {**complete, "scope": "commercial"}
        self.assertTrue(all("Unavailable" in v for v in Document(render_html(unsupported)).financial_cells["less"].values()))

    def test_invalid_amount_wrong_delta_or_missing_baseline_not_inferred(self):
        render_html = run_path(str(RENDERER))["render_html"]
        report = report_with_prices()
        for amount in (float("nan"), float("inf"), -1, True, "120", 10**400):
            with self.subTest(amount=str(amount)[:18]):
                report["cases"][1]["material_cost"]["amount"] = amount
                cells = Document(render_html(report)).financial_cells["less"]
                self.assertTrue(all("Unavailable" in v for v in cells.values()))
        report["cases"][1] = case("less", "converged", 120, 20)
        cells = Document(render_html(report)).financial_cells["less"]
        self.assertEqual(cells["material_cost"], "120 XTS")
        self.assertIn("Unavailable", cells["cost_delta"])
        report["cases"][1] = case("less", "converged", 120, -20, currency="KRW")
        self.assertTrue(all("Unavailable" in v for v in Document(render_html(report)).financial_cells["less"].values()))

        for invalid_baseline in ("missing", "blocked", "duplicate"):
            with self.subTest(baseline=invalid_baseline):
                report = deepcopy(report_with_prices())
                if invalid_baseline == "missing":
                    report["cases"].pop(0)
                elif invalid_baseline == "blocked":
                    report["cases"][0]["solver_status"] = "blocked"
                else:
                    report["cases"].append(report["cases"][0].copy())
                cells = Document(render_html(report)).financial_cells["less"]
                self.assertEqual(cells["material_cost"], "120 XTS")
                self.assertIn("Unavailable", cells["cost_delta"])


if __name__ == "__main__":
    unittest.main()
