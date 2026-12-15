# Bounded synthetic RC screening: local research record

These are prior local measurements, not results from the hosted CI of this
branch. No structural design approval, product promotion, signed release,
market-price savings, or AI acceleration was established. Scope: bounded
straight or unbranched planar synthetic RC cases.

## What changed

- A standalone fixed ten-candidate screening demo, quantity/optional synthetic
  pricing report, and independent report verifier. No solver choice or product
  setting is changed by the demo. Nine candidates converged; one unsupported
  element was rejected before solving. The latter is not a convergence failure.
  Priced, replay, and no-price runs matched all raw result fingerprints. In the
  priced fixture the lowest synthetic price was 3.2% lower while peak
  displacement was 20.8% higher. There was no energy dissipation in those nine
  cases. No-price mode yields quantities, not zero cost.
- The control-path exporter reuses the canonical bytes of each live step for
  two different checks within one call. It retains both checks, their order and
  mutations across calls still fail. There is no shared cache or new solver
  path. The earlier L-frame comparison showed 13.1% lower full-path wall
  time across six pairs, exact outputs/checkpoint/resume, and 169 targeted
  tests passing in that earlier tree. That specific measurement does not
  include prefork or imply a 13.1% improvement in a different workload.
- A separate L-frame synthetic sequence included 15 loading increments and one
  unloading increment, with a persistent steel plastic strain and distinct
  reactions at the same displacement before and after unloading. All 16
  increments, three fresh validation replays and the 15+1 restart had matching
  history/checkpoint bytes. This was not an independent material validation.
- A prior warm-start method reduced solve-only time by 27.3% in 108 paired
  trials but increased total guarded time by about 0.7%; it was not adopted.

## Clean 100-candidate sample

The [optional reproduction harness](../../experiments/rc_clean_100/) uses one
6-member/7-node synthetic topology, a fixed three-step load history, and a
10-by-10 rectangle-dimension grid. No price basis or deliberate fault applies.
Frozen manifest SHA-256:
`5a6debdc1ae6936f6c1e08ef89aeddec180984f0dfbe78ebc5ca47124c69e197`.
Source plus schema digest:
`edf3a6aaafffda268756204e78b3ba6c67580c89d81964eaab81308518ad7b16`.
Scope limits: same two physical cores for both arms (affinity, not exclusive
reservation), one native thread per child, 320 MiB cgroup maximum, zero swap,
and AB followed by BA. The wall time includes setup, solve, raw export, fresh
replay, digest checks and worker cleanup.

| Pair | Slots | Full wall (s) | Verified by 30 s | Verified by 60 s | cgroup peak (MiB) | CPU core-s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| AB | 1 | 129.109 | 21 | 45 | 214.86 | 129.29 |
| AB | 2 | 65.969 | 44 | 90 | 266.27 | 129.43 |
| BA | 2 | 66.668 | 44 | 89 | 267.22 | 130.83 |
| BA | 1 | 128.367 | 22 | 45 | 213.34 | 128.50 |

Each arm verified 100/100. Zero unstarted, failed, timed-out, or retried work;
zero cap/OOM event increments; no unreaped process groups. Independent checking
rehashed all 1,200 raw artifacts (three per candidate per arm); each
candidate's result, checkpoint and validation bytes matched in all four runs.
The paired wall decrease was 48.9% and 48.1%; total CPU consumption did not fall.
Observed remaining 2-slot headroom at highest use was 52.78 MiB. This is neither
a worst-case guarantee nor a recommended production default.

## Separate observations and next gate

A 30-case fault-recovery experiment deliberately excluded three injected
failures while 27 healthy cases still verified. A separate pre-solver,
deliberately induced OOM terminated one worker; its peer continued and a
separate explicit retry verified. No retry is counted in the initial batch.
These demonstrate isolation in the historical fixture, not ordinary
heavy-model fit or the throughput of the clean 100-case sample.

For a scale decision, reuse the supported 15-member/16-node fixture, preserve
the exact raw reference, and test two heavy cases together before trying a
mixed queue. Distinguish scope memory from single-process RSS. Retain zero
promotion outside the experiment and leave unsupported topology limits intact.
