# 2D RC candidate comparison: Sprint 1

This developer-only experiment reuses the bounded public synthetic cantilever
and the existing Python reference nonlinear frame solver. It neither changes
the analysis solver nor authorizes a building design. It does not use AI,
reduced-order analysis, or market prices. Solver completion is not a structural
acceptance criterion.

Run from this checkout with the project dependencies available:

```sh
python3 scripts/benchmark_rc_candidate_screening.py --output-dir /tmp/rc-screening-demo
python3 scripts/verify_rc_screening_report.py --output-dir /tmp/rc-screening-demo
```

Choose a new output directory for each run. Use `--no-price` on the benchmark
and `--expect-no-price` on the verifier to exercise the quantity-only path.
The benchmark freezes `registry.json` before invoking the first candidate.
The manifest hashes the registry, JSON report, and standalone HTML; a directory
without a manifest is not a complete report. The replay fingerprint ignores only
the measured per-candidate elapsed time.

The cohort uses fixed geometry, topology, load and supports, changes only the
declared section dimensions for the nine comparison designs, and includes one
deliberately invalid element type as an admission control, not a convergence
failure. Configured cases, calls into the solver API, and confirmed entry into
the solve path are separate counts; neither API entry nor a load step is counted
as a separate design. The bounded static reference uses four increments for the
same applied load pattern, not a dynamic time-history suite.

The quantity boundary is gross section concrete volume and explicit authored
straight longitudinal reinforcement only. The synthetic XTS price basis is
not a quotation and excludes transverse reinforcement, laps, anchorage, waste,
labor, formwork, and all other construction costs. An unavailable cost is
`null`, not zero. Signed cost difference means **candidate minus baseline**;
a negative difference is lower priced only under this fixture basis.
