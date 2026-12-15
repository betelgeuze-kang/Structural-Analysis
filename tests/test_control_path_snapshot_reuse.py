"""Per-call snapshot reuse preserves the existing fail-closed checks."""
from copy import deepcopy
from dataclasses import replace
import json

import pytest
from test_stateful_fiber_frame2d_control_path import actual, paths, problem  # noqa: F401

def payload(path):
    return json.loads(path._payload)

def test_later_receipt_mismatch_precedes_earlier_snapshot_mismatch(actual):
    _, _, resumed, _ = actual
    stored = payload(resumed)
    stored["attempts"][-1]["step"]["metrics"]["unexpected"] = 1
    malformed = replace(resumed, _payload=paths._json(stored),
                        _step_snapshots=(b"bad", *resumed._step_snapshots[1:]))
    with pytest.raises(ValueError, match="^control path step changed in replay/suffix group$"):
        malformed.to_dict()

def test_live_plus_reencoded_receipt_still_fails_original_snapshot(actual):
    _, _, resumed, _ = actual
    altered=deepcopy(resumed)
    altered.replayed_steps[0].metrics["unexpected"] = 1
    stored=payload(altered)
    stored["replay_attempts"][0]["step"]=altered.replayed_steps[0].to_dict()
    forged=replace(altered,_payload=paths._json(stored))
    with pytest.raises(ValueError, match="^control path step changed after execution$"):
        forged.to_dict()
    with pytest.raises(ValueError, match="^control path step changed after execution$"):
        forged.restart_artifact()

@pytest.mark.parametrize("offset",[-1,1])
def test_strict_snapshot_alignment(actual,offset):
    full, _, _, _=actual
    original=full._step_snapshots
    changed=replace(full,_step_snapshots=original[:-1] if offset==-1 else (*original, b"extra"))
    with pytest.raises(ValueError,match="zip"):
        changed.to_dict()

def test_no_cross_call_cache(actual):
    full=deepcopy(actual[0])
    ok=full.to_dict()
    ok["scope"].clear()
    assert full.to_dict()["scope"]
    full.steps[0].metrics["unexpected"] = 1
    with pytest.raises(ValueError, match="^control path step changed in replay/suffix group$"):
        full.to_dict()

def test_signed_zero_is_not_equal_in_canonical_bytes(actual):
    full=deepcopy(actual[0])
    full.steps[0].metrics["signed_test"]=0.0
    stored=payload(full)
    stored["attempts"][0]["step"]=full.steps[0].to_dict()
    stored["attempts"][0]["step"]["metrics"]["signed_test"]=-0.0
    altered=replace(full,_payload=paths._json(stored))
    with pytest.raises(ValueError, match="^control path step changed in replay/suffix group$"):
        altered.to_dict()

@pytest.mark.parametrize(("kind","error","message"),[
    ("missing",KeyError,"step"),
    ("null",ValueError,"replay/suffix step group changed"),
    ("false",ValueError,"step changed in replay/suffix group"),
])
def test_malformed_receipt_distinctions(actual,kind,error,message):
    full=actual[0]
    stored=payload(full)
    receipt=stored["attempts"][0]
    if kind=="missing":
        receipt.pop("step")
    else:
        receipt["step"]=None if kind=="null" else False
    altered=replace(full,_payload=paths._json(stored))
    with pytest.raises(error, match=message):
        altered.to_dict()

def test_observed_per_call_step_export_count(actual,monkeypatch):
    full=actual[0]
    calls=[]
    cls=paths.StatefulFiberFrame2DDisplacementControlStepResult
    original=cls.to_dict
    def counted(self):
        calls.append(id(self))
        return original(self)
    monkeypatch.setattr(cls,"to_dict",counted)
    assert full.to_dict()["status"]=="ready"
    assert len(calls) == len(set(calls)) == len(full.steps)
