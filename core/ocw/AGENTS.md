# OCW replay

Keep this package pure. Receive already checked, immutable fields from the
[offline consumer](../../scripts/evals/fitchef_ocw_replay.py). Leave schema
reconstruction, graph admission, I/O and reference comparison outside the
core. Do not import app, scripts, persistence, provider or cache modules.

Keep the versioned field order, snapshot identity, invocation identity and
event key distinct. A change to the projection or replay rules needs an
explicit version decision and matching independent controls. Preserve the
[frozen reference](../../tests/evals/test_fitchef_ocw_replay.py) when a
candidate fails. Run the [focused checks](../../docs/evals/FITCHEF_OCW_REPLAY_V1.md#verification).
