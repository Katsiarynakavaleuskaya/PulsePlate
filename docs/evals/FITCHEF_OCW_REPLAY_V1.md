# OCW-1B · FitChef replay for QA

QA can replay one synthetic sequence in memory and locate the first
difference from an independently prepared reference. A change between two
steps can be expected. For example, pausing a confirmed goal changes
`ready` to `no_intervention` with `goal_paused`. If the reference predicts
that transition, the list of differences stays empty.

## Inputs and ownership

Call `scripts.evals.fitchef_ocw_replay.replay_fitchef` with explicit keyword
arguments. The default `enabled=False` returns `None` before inspecting
inputs. Only literal `True` enables replay. This is separate from the
adapter's internal `shadow_disabled` decision.

Supply three tuples from a trusted synthetic test harness.

- `expected` holds one independently recorded `Expected` per raw observation.
  Bind the scenario scope, step, subject, goal and revision references,
  assembly time in ISO format, shadow flag and allowed scenarios. Capture the
  complete Markov result fingerprint with `fingerprint_payload` on its JSON-mode
  model dump. Prepare any OCW-1A invocation and original source material
  before examining the candidate. Never rebuild these controls from it.
- `observed` holds the corresponding `Observed` values, each with its binding,
  preceding step number, existing Markov result and optional pair of graph
  projection and observed invocation. The consumer rechecks each binding.
  The harness owns the correspondence. Time, prose and array position alone
  cannot establish it.
- `reference` holds one `ReferenceStep` per expected distinct step, with a
  complete flat field projection and ordered changes. Stable step numbers
  identify rows in either order. Use the independently authored
  [OCW-1B-AC-v1 tests](../../tests/evals/test_fitchef_ocw_replay.py) for a
  working example. Their marked block is digest-pinned before implementation.

The [consumer](../../scripts/evals/fitchef_ocw_replay.py) reads original
native fields, reconstructs the
[canonical result](../../app/schemas/user_coaching_state.py) and rejects
normalization drift, unexpected fields, wrong types, nonfinite scores and
inconsistent plans. Scores range from 0 to 1. Positive Beta shapes may
exceed 1. The adapter and planner run only in the test harness. The consumer
does not repeat planning, compute nutrition, collect answers or access
client history, providers, persistent state or semantic cache.

## Snapshot and transition

[The core](../../core/ocw/cognitive_state.py) defines the ordered
`cognitive_state_v1` projection under policy `ocw1b-replay-v1`.

| Group | Fields and meaning |
| --- | --- |
| Goal | Status, active flag, source and data status. Revision is a local ordinal for the first occurrence of each goal and version pair, or null without references. |
| Diary | Observation count, source status, need for more data, confidence and analyzer key come from `adherence`. At zero observations, 0.35 is a prior. A supplied daily incomplete-report probability is copied separately. |
| Decision | Adapter status, abstention reason, transition state, recommended scenario, plan reasons, confidence and plan version, state and planner degradation flags and degradation codes. |
| Evidence | Lookup state, graph input and result fingerprints, ordered content statuses and loaded body hashes, current and historical counts for each adverse relation. |

A missing plan has null planner confidence. A valid empty plan keeps its
zero. No confidence is assigned to a goal. Only a current confirmed active
goal can reach planning when shadow mode is enabled. A ready result grants
no action or consent.

[GRAPH-FED-1](../../core/evidence/federation.py) selects by exact claim,
context and time. `no_attachment` is distinct from `claim_absent`,
`scope_absent`, `no_epistemic_links` and `present`. The
[OCW-1A builder](../../scripts/orchestration/qoder_dispatch_bridge.py)
checks independent bindings, original asset payloads and source versions,
then enforces the complete compact attachment limit of 65,536 bytes.
Oversized input is rejected whole. Preserve `missing`, `empty` and `loaded`
in canonical asset order. A body hash identifies the loaded text separately
from its original asset payload. Count `contradicted_by` and `invalidated_by`
separately for current and historical links. Completeness extends only to
the supplied inventory. No fingerprint establishes semantic support or
authenticates the harness. E1–E5 remain unchanged.

A chain contains 1–32 observations before deduplication. Step 1 has a null
predecessor. Each new step names the immediately preceding step and advances
by one. An adjacent exact duplicate is ignored. Changed material at the same
step, invalid predecessors, gaps and reversals reject the whole sequence.
The core neither sorts nor truncates it.

The snapshot ID hashes the versioned projection with signed zero normalized.
Each transition links the preceding and current snapshot IDs and records
`initial`, `unchanged` or `changed`. The first step has no changed fields.
Later steps list every difference in declaration order without causal
interpretation. The event key hashes scope, policy, step, both snapshot IDs
and event code. Invocation fingerprints remain separate. A new step with
the same state keeps the snapshot ID and gets a new event key.

## Reading a result

`ReplayReport.transitions` retains the checked snapshots in memory.
`ReplayReport.encoded` is deterministic JSON with a per-step summary,
all discrepancies and the earliest one in step and field order. Missing
and extra steps are checked in both directions. This excerpt illustrates
an incorrect expected abstention reason on step 2.

```json
{
  "first_difference": {
    "step": 2,
    "field": "no_intervention_reason",
    "code": "different_value"
  },
  "authority_granted": false,
  "answer_change_allowed": false
}
```

The advisory gate report records its policy, upstream invocation
fingerprints, read-only replay behavior, deterministic idempotency key and
fingerprint. Only the encoded summary is intended for QA evidence. It omits
subject, goal and run identifiers, free text, timestamps, raw events and
personal parameters. Never publish input objects or exception traces.
Malformed inputs raise a fixed `ValueError` code without a partial report.
For a discrepancy stop publication, preserve the synthetic reproducer,
and turn off the explicit replay call. Reverting this offline change
requires no database or client migration.

## Verification

Run from the repository root in the admitted Linux validation environment.

```bash
python -m pytest --collect-only -q tests/core/ocw/test_cognitive_state.py \
  tests/core/evidence/test_ocw_transitions.py tests/evals/test_fitchef_ocw_replay.py
python -m pytest -q tests/core/ocw/test_cognitive_state.py
python -m pytest -q tests/core/evidence/test_ocw_transitions.py
python -m pytest -q tests/evals/test_fitchef_ocw_replay.py
python -m pytest -q tests/test_user_coaching_state.py
python -m pytest -q tests/test_coaching_transition_planner.py
python -m pytest -q tests/test_coaching_markov_orchestration_adapter.py
python -m pytest -q tests/core/evidence/test_federation.py
python -m pytest -q tests/test_ocw_context.py
python -m pytest -q tests/test_qoder_dispatch_bridge.py -k ocw
python -m pytest -q tests/test_fitchef_claim_assurance_eval.py -k ocw
python scripts/ci/check_semantic_cache_gate.py
```

A01–A06 cover disabling, lifecycle, planner decisions and diary signals.
A07–A09 cover the graph, source gaps and simultaneous changes. A10–A12
cover replay, binding failures, discrepancies and redaction. Measure replay
time separately from test startup and fixture assembly. The synthetic
controls do not measure forecast accuracy, retention or cost savings.

The [original OCW-1A evaluation](FITCHEF_CLAIM_EVIDENCE_EVAL_V1.md) retains
its historical observations. The replay examples use independently paired
test inputs. N02 concerns a diary correction. N04 and N05 both describe
120 g of edible food with different weighing histories. The graph tests
link structure only. [Response quality](../roadmap/BACKLOG_LEDGER.md#ledger-p1-fitchef-observed-nutrition-response-gaps)
and [AC-06](../roadmap/BACKLOG_LEDGER.md#bayes-adherence-uncertainty)
retain their own acceptance requirements.
