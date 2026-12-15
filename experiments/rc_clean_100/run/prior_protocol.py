#!/usr/bin/env python3
"""Measure one bounded synthetic RC control request in one isolated process."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import resource
import shutil
import site
import stat
import subprocess
import sys
import tempfile
import time

SCHEMA = "rc-control-budget-run.v1"
BASE_HEAD = "0699a86700560d77b95151091c75d13f557b5312"
RUNNER = Path(__file__).resolve()
ARTIFACTS = ("result.json", "checkpoint.json", "validation.json")
THREAD_ENV = {
    "OMP_NUM_THREADS": "1",
    "OPENBLAS_NUM_THREADS": "1",
    "MKL_NUM_THREADS": "1",
    "BLIS_NUM_THREADS": "1",
    "VECLIB_MAXIMUM_THREADS": "1",
    "NUMEXPR_NUM_THREADS": "1",
    "RAYON_NUM_THREADS": "1",
    "OMP_DYNAMIC": "FALSE",
    "MKL_DYNAMIC": "FALSE",
    "CUDA_VISIBLE_DEVICES": "",
}
API_OPTIONS = {
    "control_global_dof",
    "allow_reversals",
    "maximum_reversals",
    "maximum_targets",
    "experimental_pin_roller_beam",
    "experimental_fixed_guided_axial",
}
CASE_KEYS = {"id", "model_path", "targets_m", "options"}
MODEL_MAX = 16 * 1024 * 1024


def canonical(value):
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def digest(raw):
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def file_descriptor(path):
    h = hashlib.sha256()
    count = 0
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(block)
            count += len(block)
    return {"sha256": "sha256:" + h.hexdigest(), "bytes": count}


def read_bounded(path, limit):
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError(f"not a regular file: {path}")
    with path.open("rb") as handle:
        raw = handle.read(limit + 1)
    if not raw or len(raw) > limit:
        raise ValueError(f"empty or oversized input: {path}")
    return raw


def _unique(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"duplicate JSON key: {key}")
        out[key] = value
    return out


def _constant(value):
    raise ValueError(f"nonfinite JSON token: {value}")


def decode_case(raw):
    case = json.loads(raw, object_pairs_hook=_unique, parse_constant=_constant)
    if type(case) is not dict or set(case) - {"model_sha256"} != CASE_KEYS:
        raise ValueError("case keys must be id, model_path, targets_m, options; optional model_sha256")
    if type(case["id"]) is not str or not case["id"].strip():
        raise ValueError("case id must be a nonempty string")
    rel = case["model_path"]
    if type(rel) is not str or not rel or Path(rel).is_absolute():
        raise ValueError("model_path must be relative to the case directory")
    targets = case["targets_m"]
    if type(targets) is not list or not 1 <= len(targets) <= 255:
        raise ValueError("targets_m must contain 1–255 explicit targets")
    try:
        finite = all(type(v) in (float, int) and math.isfinite(v) for v in targets)
    except OverflowError:
        finite = False
    if not finite:
        raise ValueError("targets_m must contain finite numbers")
    options = case["options"]
    if type(options) is not dict or "control_global_dof" not in options:
        raise ValueError("options must declare control_global_dof")
    if set(options) - API_OPTIONS:
        raise ValueError("unsupported options key; this runner uses the default solver profile")
    for k, v in options.items():
        integer = k in {"control_global_dof", "maximum_reversals", "maximum_targets"}
        if type(v) is not (int if integer else bool):
            raise ValueError(f"invalid {k} type")
    return case


def load_input(case_path):
    raw = read_bounded(case_path, 256 * 1024)
    case = decode_case(raw)
    model = read_bounded((case_path.parent / case["model_path"]).resolve(strict=True), MODEL_MAX)
    model_hash = digest(model)
    if "model_sha256" in case:
        pin = case["model_sha256"]
        if type(pin) is not str or pin.removeprefix("sha256:") != model_hash[7:]:
            raise ValueError("declared model_sha256 differs from exact model bytes")
    return raw, model, case, {
        "case_sha256": digest(raw),
        "model_sha256": model_hash,
        "target_count": len(case["targets_m"]),
        "options": case["options"],
    }


def source_identity(source):
    files = {}
    for name in ("src/structural_analysis", "schemas"):
        directory = source / name
        if not directory.is_dir() or directory.is_symlink():
            raise ValueError(f"missing or symlinked source directory: {name}")
        for current, subdirs, names in os.walk(directory, followlinks=False):
            current = Path(current)
            subdirs[:] = sorted(d for d in subdirs if d != "__pycache__")
            if any((current / d).is_symlink() for d in subdirs):
                raise ValueError("source tree contains a symlinked directory")
            for n in sorted(names):
                if n.endswith((".pyc", ".pyo")):
                    continue
                path = current / n
                if not stat.S_ISREG(path.lstat().st_mode):
                    raise ValueError("source tree contains a non-regular file")
                files[path.relative_to(source).as_posix()] = file_descriptor(path)
    if "src/structural_analysis/api/rc_fiber_frame_direct_control.py" not in files:
        raise ValueError("bounded RC direct-control source is missing")
    meta = {
        "root": str(source),
        "base_head": BASE_HEAD,
        "head": None,
        "tree": None,
        "working_diff_sha256": None,
        "source_sha256": digest(canonical(files)),
        "source_file_count": len(files),
        "head_basis": "declared_base_git_free_snapshot",
    }
    if (source / ".git").exists():
        cmd = ["/usr/bin/git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", str(source)]
        env = {
            "PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_NO_LAZY_FETCH": "1", "GIT_PAGER": "cat", "GIT_OPTIONAL_LOCKS": "0",
        }
        def git(*args):
            return subprocess.check_output(cmd + list(args), env=env, timeout=10)
        meta["head"] = git("rev-parse", "HEAD").decode().strip()
        if meta["head"] != BASE_HEAD:
            raise ValueError("source Git HEAD is not the pinned base")
        meta["tree"] = git("rev-parse", "HEAD^{tree}").decode().strip()
        meta["working_diff_sha256"] = digest(git(
            "diff", "--no-ext-diff", "--no-textconv", "--binary", "HEAD", "--",
            "src/structural_analysis", "schemas",
        ))
        meta["head_basis"] = "source_git_head"
    return meta


def _stage_summary(path, payload):
    with path.open("xb") as handle:
        handle.write(canonical(payload) + b"\n")


def _analysis_summary(payload):
    metrics = payload["metrics"]
    path = payload.get("path") or {}
    return {
        "status": payload["status"],
        "contract_pass": payload["contract_pass"],
        "control_work": metrics.get("control_work"),
        "response_reassembly_attempts": metrics.get("response_reassembly_attempts"),
        "response_reassembly_verified_count": metrics.get("response_reassembly_verified_count"),
        "accepted_target_count": path.get("metrics", {}).get("accepted_target_count"),
        "result_hash": payload["result_hash"],
    }


def _validation_summary(payload):
    return {k: payload[k] for k in (
        "status", "contract_pass", "artifact_contract_pass", "fresh_source_execution_invoked",
        "solver_replay_performed", "replay_control_work", "response_reassembly_attempts",
        "response_reassembly_verified_count", "verified_result_hash", "errors",
    ) if k in payload}


def child_main():
    if os.environ.get("RC_TIMING_SANDBOX") != "1" or Path("/source").resolve() != Path.cwd():
        raise SystemExit("sandbox child may only run in the read-only bwrap workspace")
    sys.path[0:0] = [
        "/source/src", "/deps/user", *site.getsitepackages(),
    ]  # -I -S prevents inherited path, sitecustomize, or .pth execution.
    stage = "import"
    started = time.perf_counter()
    summary = {
        "status": "error", "phases": {}, "analysis": None, "validation": None, "artifacts": {},
        "peak_rss_kib": None, "error": None,
    }
    try:
        begin = time.perf_counter()
        from structural_analysis.api import rc_fiber_frame_direct_control as api
        from structural_analysis.io.neutral.loader import load_neutral_json_bytes
        if not Path(api.__file__).resolve().is_relative_to(Path("/source/src")):
            raise ValueError("solver import did not resolve to mounted source")
        summary["phases"]["import_seconds"] = time.perf_counter() - begin
        stage = "input"
        case = decode_case(Path("/case/case.json").read_bytes())
        options = case["options"]
        targets = case["targets_m"]
        begin = time.perf_counter()
        model = load_neutral_json_bytes(Path("/case/model.json").read_bytes())
        summary["phases"]["load_model_seconds"] = time.perf_counter() - begin
        stage = "analyze"
        begin = time.perf_counter()
        result = api.analyze_bounded_rc_fiber_direct_control(model, targets, **options)
        summary["phases"]["analyze_seconds"] = time.perf_counter() - begin
        stage = "export"
        begin = time.perf_counter()
        raw = result.result_artifact_bytes()
        payload = json.loads(raw)
        checkpoint = None if payload["checkpoint"] is None else result.checkpoint_artifact_bytes()
        summary["analysis"] = _analysis_summary(payload)
        if checkpoint is not None:
            if payload["checkpoint"] != {"sha256": digest(checkpoint), "byte_length": len(checkpoint)}:
                raise ValueError("checkpoint raw byte binding mismatch")
        body = {k: v for k, v in payload.items() if k != "result_hash"}
        if payload["result_hash"] != digest(canonical(body)):
            raise ValueError("result self hash mismatch")
        summary["phases"]["export_seconds"] = time.perf_counter() - begin
        stage = "validate"
        begin = time.perf_counter()
        validated = api.validate_bounded_rc_fiber_direct_control_artifacts(
            model, targets, result=raw, checkpoint=checkpoint, **options,
        ).to_dict()
        encoded_validation = canonical(validated)
        summary["phases"]["validate_seconds"] = time.perf_counter() - begin
        summary["validation"] = _validation_summary(validated)
        stage = "retain"
        begin = time.perf_counter()
        for name, data in zip(ARTIFACTS, (raw, checkpoint, encoded_validation), strict=True):
            if data is not None:
                out = Path("/output") / name
                with out.open("xb") as handle:
                    handle.write(data)
                summary["artifacts"][name] = {"sha256": digest(data), "bytes": len(data)}
        summary["phases"]["retain_seconds"] = time.perf_counter() - begin
        if (
            validated.get("artifact_contract_pass") is not True
            or validated.get("fresh_source_execution_invoked") is not True
            or validated.get("contract_pass") is not payload["contract_pass"]
            or validated.get("verified_result_hash") != payload["result_hash"]
        ):
            raise ValueError("fresh source validation did not verify the exact original artifacts")
        summary["status"] = "completed"
    except Exception as exc:
        summary["error"] = {"stage": stage, "type": type(exc).__name__, "message": str(exc)[:1500]}
    summary["worker_wall_seconds"] = time.perf_counter() - started
    summary["peak_rss_kib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    _stage_summary(Path("/output/worker.json"), summary)
    return 0 if summary["status"] == "completed" else 2


def sandbox_command(source, stage):
    cmd = [
        "/usr/bin/bwrap", "--unshare-all", "--die-with-parent", "--clearenv",
        "--ro-bind", "/usr", "/usr", "--ro-bind", "/lib", "/lib",
        "--ro-bind-try", "/lib64", "/lib64",
        "--ro-bind-try", "/etc/ld.so.cache", "/etc/ld.so.cache",
        "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
        "--ro-bind", str(source), "/source",
        "--ro-bind", str(RUNNER), "/runner.py",
        "--ro-bind", str(stage / "case"), "/case",
        "--bind", str(stage / "output"), "/output",
    ]
    user_site = Path(site.getusersitepackages())
    if user_site.is_dir():
        cmd += ["--ro-bind", str(user_site), "/deps/user"]
    env = {"HOME": "/tmp", "TMPDIR": "/tmp", "PATH": "/usr/bin:/bin", "RC_TIMING_SANDBOX": "1"}
    for k, v in (env | THREAD_ENV).items():
        cmd.extend(("--setenv", k, v))
    return cmd + [
        "--chdir", "/source", "/usr/bin/python3", "-I", "-S", "-B",
        "-X", "pycache_prefix=/tmp/rc-pycache", "/runner.py", "--_sandbox-child",
    ]


def _run_child(cmd, stage, seconds):
    start = time.monotonic()
    with (stage / "stdout.log").open("xb") as out, (stage / "stderr.log").open("xb") as error:
        # Inherit the caller's process group; the throughput parent can kill it.
        # Bubblewrap additionally owns an isolated PID namespace.
        with subprocess.Popen(
            cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=error,
            cwd=stage, env={"PATH": "/usr/bin:/bin"}, close_fds=True,
        ) as proc:
            try:
                code = proc.wait(timeout=max(0.0, seconds - (time.monotonic() - start)))
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                return 124, time.monotonic() - start
    return code, time.monotonic() - start


def _clean_output(directory, source, case):
    if directory is None:
        return None
    # Resolve existing parents but never follow a caller's writable leaf symlink.
    if directory.is_symlink():
        raise ValueError("output must not be a symlink")
    directory = directory.resolve()
    if directory.is_relative_to(source) or directory == case.parent:
        raise ValueError("output conflicts with the source or fixture directory")
    if directory.exists() and (not directory.is_dir() or any(directory.iterdir())):
        raise ValueError("output directory must be absent or empty")
    directory.mkdir(mode=0o700, exist_ok=True)
    return directory


def run_benchmark(args):
    result = {
        "schema_version": SCHEMA, "status": "error", "case_id": None,
        "source": None, "input": None, "timeout_seconds": args.timeout_seconds,
        "subprocess_wall_seconds": None, "subprocess_exit_code": None,
        "peak_rss_kib": None, "phases": {}, "analysis": None, "validation": None,
        "artifacts": {}, "error": None,
        "isolation": {"backend": "bubblewrap", "network": "unshared", "source": "read_only",
                      "thread_env": dict(THREAD_ENV)},
    }
    destination = None
    try:
        if sys.platform != "linux" or not math.isfinite(args.timeout_seconds) or not 0 < args.timeout_seconds <= 3600:
            raise ValueError("Linux and a finite timeout in (0,3600] seconds are required")
        src = args.source.resolve(strict=True)
        case = args.case.resolve(strict=True)
        raw, model, parsed, input_meta = load_input(case)
        result["case_id"], result["input"] = parsed["id"], input_meta
        if not Path("/usr/bin/bwrap").is_file():
            raise ValueError("bubblewrap is required; unsandboxed fallback is forbidden")
        result["source"] = source_identity(src)
        destination = _clean_output(args.output, src, case)
        with tempfile.TemporaryDirectory(prefix=".rc-time-", dir=RUNNER.parent) as folder:
            stage = Path(folder)
            (stage / "case").mkdir()
            (stage / "output").mkdir()
            (stage / "case" / "case.json").write_bytes(raw)
            (stage / "case" / "model.json").write_bytes(model)
            code, elapsed = _run_child(sandbox_command(src, stage), stage, args.timeout_seconds)
            result["subprocess_exit_code"], result["subprocess_wall_seconds"] = code, elapsed
            if code == 124:
                result["status"] = "timeout"
                result["error"] = {"stage": "deadline", "type": "timeout", "message": "sandbox child exceeded deadline"}
            else:
                stamp = stage / "output" / "worker.json"
                if not stamp.is_file():
                    with (stage / "stderr.log").open("rb") as handle:
                        message = handle.read(4096).decode("utf-8", "replace")
                    raise RuntimeError(f"no sandbox worker receipt (exit {code}): {message.strip()}")
                report = json.loads(stamp.read_bytes())
                for name, expected in report["artifacts"].items():
                    if name not in ARTIFACTS or file_descriptor(stage / "output" / name) != expected:
                        raise ValueError("sandbox artifact digest mismatch")
                if (code == 0) != (report["status"] == "completed"):
                    raise ValueError("sandbox exit and report status disagree")
                for key in (
                    "status", "phases", "analysis", "validation", "artifacts",
                    "worker_wall_seconds", "peak_rss_kib", "error",
                ):
                    result[key] = report[key]
                if source_identity(src) != result["source"]:
                    raise ValueError("source byte identity changed while the child was running")
                if destination is not None:
                    for name in result["artifacts"]:
                        with (stage / "output" / name).open("rb") as input_handle:
                            with (destination / name).open("xb") as output_handle:
                                shutil.copyfileobj(input_handle, output_handle, 1024 * 1024)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        result["status"] = "error"
        result["error"] = {"stage": "supervisor", "type": type(exc).__name__, "message": str(exc)[:4500]}
    if destination is not None:
        try:
            _stage_summary(destination / "summary.json", result)
        except OSError as exc:
            result["status"] = "error"
            result["error"] = {"stage": "retain_summary", "type": type(exc).__name__, "message": str(exc)}
    return result


def main():
    if sys.argv[1:] == ["--_sandbox-child"]:
        return child_main()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True, type=Path)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--timeout-seconds", type=float, default=120.0)
    parser.add_argument("--output", type=Path)
    result = run_benchmark(parser.parse_args())
    sys.stdout.buffer.write(canonical(result) + b"\n")
    return {"completed": 0, "timeout": 124, "error": 2}[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
