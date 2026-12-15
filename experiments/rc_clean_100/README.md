# Fixed 100-case synthetic RC throughput experiment

This is an opt-in Linux research harness, not a shipped scheduler. It makes no
changes to production defaults, contains no fault-injection program, requires no
actual project inputs, and does not support design acceptance.

- Build the deterministic inputs and expected SHA in a fresh scratch directory.
- The recorded harness deliberately rejects a different source tree, CPU topology,
  failed cgroup readback, or missing user systemd/bubblewrap setup. It is not a
  portable performance promise. The before/after memory and CPU readings have
  different meanings: cgroup peak, CPU core-seconds and wall time are separate.
- A run starts four successive transient user scopes; each has the hard
  320 MiB maximum, no swap, fixed affinity for the recorded CPU pair, a fixed
  240-second arm deadline and 12-second per-child deadline. No solver failure
  receives verification credit. No existing outputs are overwritten.
- The verifier requires all four arms, fresh solver replay receipts, and exact
  SHA-256 equality of the three raw artifacts for each repeated candidate.

From the checkout with the same project dependencies and the matching host:

```sh
root="$PWD"
scratch="$(mktemp -d)"
cp -R experiments/rc_clean_100/. "$scratch/"
cd "$scratch"
python3 -B build_inputs.py inputs
mkdir out
./run_pairs.sh "$root"
python3 -B verify.py artifacts.csv > summary.json
```

This branch pins the prior source digest rather than accepting arbitrary source
updates. For interpretation, reference bounds, and historical measurements, see
[the research record](../../docs/engineering/rc-screening-research-record.md).

`fixtures/` retains the historical 15-member/16-node synthetic case plus its
digest ledger. It is **not** part of the frozen 100-case input set. No evidence
of two heavy 15-member cases fitting under the same cap is claimed.
