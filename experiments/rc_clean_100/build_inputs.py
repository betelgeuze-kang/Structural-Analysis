"""Build the exact 100-case synthetic manifest; do not import or run the solver."""
from __future__ import annotations

import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

BASE_SHA = "9725e1e30ee540c54b3235e281841adcb497df6710531e60858cf8a7fe048f1a"
MANIFEST_SHA = "5a6debdc1ae6936f6c1e08ef89aeddec180984f0dfbe78ebc5ca47124c69e197"
OFFSETS = range(-4, 6)
CONTROL_OPTIONS = {
    "allow_reversals": False,
    "control_global_dof": 19,
    "maximum_reversals": 0,
    "maximum_targets": 3,
}
TARGETS_M = [-0.00005, -0.0001, -0.00015]


def digest(raw: bytes) -> str:
    return sha256(raw).hexdigest()


def encode(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode() + b"\n"


def build(baseline: Path, output: Path) -> None:
    raw = baseline.read_bytes()
    if digest(raw) != BASE_SHA:
        raise ValueError("baseline model bytes do not match the frozen fixture")
    template = json.loads(raw)
    pairs = sorted(
        ((dw, dd) for dw in OFFSETS for dd in OFFSETS),
        key=lambda pair: (max(map(abs, pair)), sum(map(abs, pair)), pair),
    )
    entries: list[dict[str, str]] = []
    files: dict[str, bytes] = {}
    for dw, dd in pairs:
        width = 400 + 2 * dw
        depth = 600 + 3 * dd
        case_id = f"rc-elbow-06m-w{width}-d{depth}"
        model_name = f"{case_id}.model.json"
        case_name = f"{case_id}.case.json"
        model = deepcopy(template)
        model["sections"][0].update(width_m=width / 1000, depth_m=depth / 1000)
        model_raw = raw if (dw, dd) == (0, 0) else encode(model)
        case_raw = encode({
            "id": case_id, "model_path": model_name,
            "targets_m": TARGETS_M, "options": CONTROL_OPTIONS,
        })
        files[model_name] = model_raw
        files[case_name] = case_raw
        entries.append({
            "case_id": case_id, "case_path": f"timing/{case_name}",
            "case_sha256": digest(case_raw), "model_sha256": digest(model_raw),
        })
    manifest = encode({"cases": entries})
    if digest(manifest) != MANIFEST_SHA:
        raise ValueError("generated manifest differs from the frozen case order and bytes")
    output.mkdir()
    timing = output / "timing"
    timing.mkdir()
    for filename, data in files.items():
        (timing / filename).write_bytes(data)
    (output / "timing-manifest.json").write_bytes(manifest)
    print(f"{len(entries)} cases, manifest sha256 {MANIFEST_SHA}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new output directory")
    args = parser.parse_args()
    build(Path(__file__).with_name("baseline_model.json"), args.output)
