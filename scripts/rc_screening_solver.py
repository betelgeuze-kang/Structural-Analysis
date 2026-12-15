"""Sprint 1 synthetic screening adapter for the existing public RC solver.

Accepts a neutral JSON object for a two-node, single-member toy. The reference
engine owns numerical acceptance; this adapter adds no solver, modelling mode,
AI, reduction, design check, or material-cost claim. Callers measure elapsed
time separately. Run from a frozen checkout with src on PYTHONPATH.
"""

from __future__ import annotations

from dataclasses import asdict
from functools import lru_cache
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
from typing import Any

from structural_analysis.api import nonlinear_fiber_frame as rc
from structural_analysis.io.neutral.loader import load_neutral_json_bytes
from structural_analysis.materials.native_steel_batch import active_native_steel_batch
from structural_analysis.solvers.nonlinear.newton import VECTOR_MATRIX_BACKEND


_ROOT = Path(__file__).resolve().parents[1]
_API = "src/structural_analysis/api/nonlinear_fiber_frame.py"
_CONFIG = rc.PublicRCFiberFrameConfig(load_steps=4, matrix_backend=VECTOR_MATRIX_BACKEND)
_FIELDS = {
    "schema_version", "units", "coordinate_system", "nodes", "elements",
    "materials", "sections", "loads", "supports", "unsupported_features",
    "warnings", "metadata",
}
_NUMERICAL_FIELDS = (
    "status", "contract_pass", "configuration", "node_displacements",
    "support_reactions", "member_end_forces", "section_results", "fiber_results",
    "convergence_history", "metrics",
)


def _json_bytes(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")


def _sha256(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _neutral_bytes(payload: object) -> bytes:
    # The underlying neutral loader permits some absent or unknown outer keys.
    # Keep the caller's screening JSON an exact, finite fixture envelope.
    if type(payload) is not dict or set(payload) != _FIELDS:
        raise ValueError("unsupported_neutral_fixture_shape")
    if not isinstance(payload["warnings"], list) or not all(
        type(warning) is str for warning in payload["warnings"]
    ):
        raise ValueError("invalid_fixture_warning_rows")
    if any(
        type(payload[key]) is not dict or set(payload[key]) != fields
        for key, fields in (
            ("units", {"length", "force"}),
            ("coordinate_system", {"axis_order", "up_axis"}),
        )
    ):
        raise ValueError("unsupported_fixture_units_or_coordinates")

    pending = [(payload, 0)]
    while pending:
        item, depth = pending.pop()
        if depth > 32:
            raise ValueError("fixture_json_depth_exceeded")
        if type(item) is dict:
            if any(type(key) is not str for key in item):
                raise ValueError("non_string_json_key")
            pending.extend((value, depth + 1) for value in item.values())
        elif type(item) is list:
            pending.extend((value, depth + 1) for value in item)
        elif type(item) not in (str, bool, int, float, type(None)):
            raise ValueError("non_json_fixture_value")
    raw = _json_bytes(payload)
    if len(raw) > 65_536:
        raise ValueError("sprint1_fixture_byte_limit")
    return raw


@lru_cache(maxsize=1)
def _source_identity() -> tuple[str, str, str]:
    """Capture the clean engine tree once per frozen, read-only trial process."""
    expected = _ROOT / _API
    if Path(rc.__file__).resolve() != expected:
        raise ValueError("engine_import_not_from_screening_checkout")
    env = {
        name: value for name, value in os.environ.items() if not name.startswith("GIT_")
    }
    env.update(
        GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1",
        GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null", GIT_TERMINAL_PROMPT="0",
        GIT_ALLOW_PROTOCOL="",
    )
    git = [
        "git", "-C", str(_ROOT), "-c", "core.fsmonitor=false",
        "-c", "core.untrackedCache=false", "-c", "core.hooksPath=/dev/null",
        "-c", "submodule.recurse=false",
    ]

    def read_git(*args: str) -> str:
        return subprocess.run(
            [*git, *args], env=env, capture_output=True, text=True, check=True, timeout=5,
        ).stdout.strip()

    commit = read_git("rev-parse", "--verify", "HEAD")
    tree = read_git("rev-parse", "--verify", f"{commit}:src/structural_analysis")
    if not all(re.fullmatch(r"[0-9a-f]{40}", value) for value in (commit, tree)):
        raise ValueError("engine_git_identity_invalid")
    if read_git("status", "--porcelain=v1", "--untracked-files=all", "--", "src/structural_analysis"):
        raise ValueError("engine_source_not_clean")
    return commit, tree, _sha256(expected.read_bytes())


def _summarize(result: rc.PublicRCFiberFrameResult) -> dict[str, int | float]:
    metrics = result.metrics
    summary = {
        "max_abs_uy_m": max(abs(row["UY_m"]) for row in result.node_displacements),
        "free_residual_scaled_linf": metrics["free_residual_scaled_linf"],
        "terminal_load_factor": metrics["terminal_load_factor"],
        "committed_step_count": metrics["committed_step_count"],
        "convergence_history_rows": len(result.convergence_history),
        "fallback_count": metrics["fallback_count"],
        "regularization_count": metrics["regularization_count"],
    }
    if any(
        type(value) not in (int, float) or not math.isfinite(value) for value in summary.values()
    ):
        raise ValueError("nonfinite_or_non_numeric_engine_response")
    return summary


def solve_case(model_payload: object) -> dict[str, Any]:
    """Run the original dense CPU engine or return a fail-closed row.

    solver_attempted means the public entrypoint was called, not that Newton
    ran. solver_executed is the original engine's retained execution flag.
    result_sha256 hashes result_payload as sorted, indented UTF-8 JSON plus LF.
    numerical_fingerprint excludes transport and serialization identity.
    """
    config = asdict(_CONFIG)
    provenance: dict[str, Any] = {
        "scope": "synthetic_single_member_rc_screening_only",
        "solver_entrypoint": (
            "structural_analysis.api.nonlinear_fiber_frame.analyze_public_rc_fiber_frame"
        ),
        "solver_id": rc.PUBLIC_RC_FIBER_FRAME_SOLVER_ID,
        "compiler_profile": rc.PUBLIC_RC_FIBER_FRAME_COMPILER_PROFILE,
        "source_commit_sha": None,
        "engine_source_tree_sha": None,
        "engine_source_sha256": None,
        "model_sha256": None,
        "canonical_model_checksum": None,
        "config": config,
        "config_sha256": _sha256(_json_bytes(config)),
        "engine_status": "not_returned",
        "solver_executed": None,
        "engine_result_hash": None,
        "validation_report_sha256": None,
        "checkpoint_artifact_sha256": None,
        "numerical_fingerprint": None,
    }
    row: dict[str, Any] = {
        "solver_status": "blocked",
        "solver_attempted": False,
        "reason": "",
        "metrics": {},
        "solver_provenance": provenance,
        "result_sha256": None,
        "result_payload": None,
    }
    try:
        commit, tree, source_sha256 = _source_identity()
    except (OSError, subprocess.SubprocessError, ValueError):
        row["reason"] = "unverified_engine_source"
        return row
    provenance.update(
        source_commit_sha=commit, engine_source_tree_sha=tree, engine_source_sha256=source_sha256,
    )

    try:
        raw = _neutral_bytes(model_payload)
        provenance["model_sha256"] = _sha256(raw)
        model = load_neutral_json_bytes(raw, source_path="memory://rc-screening-model.json")
        provenance["canonical_model_checksum"] = model.canonical_model_checksum
    except (ValueError, TypeError, OverflowError, RecursionError):
        row["reason"] = "invalid_neutral_fixture"
        return row
    if (len(model.nodes), len(model.elements), len(model.sections)) != (2, 1, 1):
        row["reason"] = "outside_sprint1_single_member_scope"
        return row
    if active_native_steel_batch() is not None:
        row["reason"] = "native_steel_context_not_allowed"
        return row

    row["solver_attempted"] = True
    try:
        result = rc.analyze_public_rc_fiber_frame(model, _CONFIG)
        provenance["engine_status"] = result.status
        provenance["solver_executed"] = result.metrics.get("solver_executed")
        provenance["engine_result_hash"] = result.result_hash
        engine_payload = result.to_dict()
        raw_result = (
            json.dumps(
                engine_payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False,
            ) + "\n"
        ).encode("utf-8")
        row["result_payload"] = json.loads(raw_result)
        row["result_sha256"] = hashlib.sha256(raw_result).hexdigest()
        report = rc.validate_public_rc_fiber_frame_result(result)
        provenance["validation_report_sha256"] = _sha256(_json_bytes(report.to_dict()))
        if report.checkpoint_available:
            provenance["checkpoint_artifact_sha256"] = _sha256(result.checkpoint_artifact())
        provenance["numerical_fingerprint"] = _sha256(
            _json_bytes(
                {
                    "canonical_model_checksum": model.canonical_model_checksum,
                    **{key: engine_payload[key] for key in _NUMERICAL_FIELDS},
                }
            )
        )

        if result.status == report.status == "ready" and report.contract_pass:
            row["metrics"] = _summarize(result)
            row.update(solver_status="converged", reason="converged")
        else:
            blockers = [item.get("kind") for item in result.unsupported_features]
            row["reason"] = next(
                (code for code in blockers if isinstance(code, str) and code),
                "engine_terminal_contract_not_ready",
            )
            if provenance["solver_executed"] is True or row["reason"] == "rc_fiber_frame_execution_failed":
                row["solver_status"] = "failed"
    except Exception as exc:
        # Preserve a failure row for sweep accounting; never convert exceptions
        # into approximate results or retry with relaxed engine settings.
        row.update(solver_status="failed", reason=f"engine_or_result_error:{type(exc).__name__}")
    return row
