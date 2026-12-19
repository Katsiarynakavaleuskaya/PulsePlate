# BAYES-01 · Daily adherence estimate

## Scope and interpretation

The internal coaching state estimates the probability that the next eligible
daily self-report will record a score below 1, conditional on the person
closing the day. A missing report says nothing about food intake or motivation.
The estimate does not drive interventions, urgency, prompts, tiers, or plan changes.
The existing FitChef handoff still uses explicit support requests. Without a
confirmed goal the coaching adapter still returns `no_intervention`.

The public `v1:adherence` response keeps its event weights, count and confidence
schedule. Seven partial meals scored 0.99 increase β by 0.07 and change the v1
heuristic to 0.85. They supply zero daily observations. That heuristic cannot
establish forecast accuracy.

## Daily evidence

At UTC date D, the coaching builder reads only the authenticated subject's
`day_close/day_closed` rows for [D−7, D). This is separate from recent activity,
which includes today and may be filled by meal logs. The analyzer and bounded
closing rows share one SQL statement so they observe the same committed data.
The independent recent activity read keeps its previous window. The bounded query detects
overflow with one extra row. An overflow yields `truncated`, unknown coverage
and no estimate. Reading creates no analyzer state. A new snapshot reflects
corrections and removal within the window without retaining a derived history.

Require a literal true `applied` flag and a finite numeric score in [0, 1].
Reject booleans. The recording date must match the report date in UTC.
SQLite server timestamps are stored as naive UTC. At most one score per day
contributes. Identical scores collapse. Conflicting eligible scores exclude
the entire day. With no accepted score, classify the day once in priority
order as invalid, ambiguous time, unapplied, late or missing.

The current snapshot sees what has been applied by read time. The journal's
`created_at` cannot establish when the update committed. Historical as-of
predictions require independently established availability. The replay uses
explicit synthetic availability times instead of reconstructing old predictions
from the current journal or final v1 counters.

Assume a stable rate and conditionally independent daily outcomes within the
seven-day window. For k incomplete reports in n observed days, an initial
Beta(1, 1) gives Beta(1+k, 1+n−k) for the incomplete-report rate. The first
shape corresponds to β in the existing adherence model. Return both shapes,
the mean (1+k)/(2+n), count, coverage n/7, age of the latest observation and
exclusions. At n=0 report `prior_only` with no personal probability. With one
full close the mean is 1/3 and coverage 1/7. With seven full closes the mean
is 1/9. The shapes express model uncertainty. Selective reporting, correlated
days and changes in circumstances can limit generalization.

### Frequency, magnitude and abstention

Group the bounded closing rows by date once. Apply the same day resolver to
each group. An empty window returns seven missing days without scanning the
calendar. Neither path adds SQL calls. The coaching builder still uses two
reads in total.

For each eligible day with score s the reported gap is 1−s. Sum these gaps
once to obtain S. The internal state exposes two descriptive means alongside
the probability and its Beta shapes.

| Observations | `mean_gap` | `mean_incomplete_gap` |
| --- | --- | --- |
| n=0 or truncated window | null | null |
| n>0 and k=0 | 0 | null |
| k>0 | S/n | S/k |

Seven reports at 0.99 and seven at 0.20 each give probability 8/9. Their mean
reported gaps are 0.01 and 0.80 respectively. A report describes the person's
own assessment. The gap measures neither energy intake nor the benefit of
advice. There is no magnitude forecast to score.

AC-06 owns any future decision to use this evidence. It must consider account
ownership, confirmed goals, permission, recency, coverage, uncertainty and
magnitude together. Frequency alone cannot justify more intensive support.
Keep ordinary FitChef available when permission or evidence is insufficient.
Activation requires a paired improvement over relevant alternatives on held-out
observations plus separate evidence of benefit from the proposed action.
Without that evidence, retain a simple policy based on confirmed history.
The projections remain outside current prompts, decisions and plan changes.

## Journal integrity

The original outcome belongs to the first accepted subject, UTC date,
source and key. The established compound key permits the same meal key on
a new date (`app/models/events.py:49-61`,
`alembic/versions/202512220001_add_nutrition_events.py:51-57`).
Meals use the server's UTC date. Retrying across midnight therefore creates
a new day's event. The optional occurrence timestamp does not override the key.
A day close uses the submitted date. The public score fields accept JSON
numbers from 0 to 1 and reject booleans and numeric strings.

A keyed request persists the original pending event before application. An
unkeyed meal stays uncommitted until its update succeeds. Direct and journal
writers share a transaction-scoped subject lock on PostgreSQL. SQLite reserves
the writer even for an absent analyzer row. Refresh the stored event under the
lock, then commit the marker and analyzer change together. A keyed retry on
the same date reuses the original payload. Verify these cases with
`tests/test_nutrition_log_idempotency.py`.

Each application process admits at most two pending writes per subject before
worker dispatch. The third receives HTTP 503. PostgreSQL advisory acquisition
uses a nonblocking try-lock and local lock waits are bounded to one second
per lock. Database contention also returns 503. This per-process admission
limit does not establish a global quota. Risk reads do not use writer slots.

This guarantee covers the journal writers using this transaction path.
Unkeyed meals remain distinct. Legacy pending rows may have affected v1 before
the marker was saved. A flag alone cannot prove whether that happened. No
historical repair or account migration is performed here.

## Synthetic comparison

Run from the qualified Linux workspace with the repository environment active.

```bash
python -m scripts.evals.run_bayes_adherence_replay --synthetic
```

The command accepts fixed synthetic cases only. It runs v1 through the existing
service on isolated in-memory SQLite. The output contains aggregate counts and
metrics only. Freeze each day's forecast before opening its outcome. For scoring
only, use the prior mean 0.5 when there is no history. Compare the candidate,
weighted v1 and constant 0.5 on the same eligible days. A report received after
the UTC day is excluded. Never substitute a later day. An incomplete v1 prefix
makes its paired comparison unavailable.

Brier is the mean squared probability error. Log loss uses natural logarithms.
Report candidate minus baseline Brier, with negative values favoring the
candidate. Empty outcomes yield undefined losses. The five probability bins
start at 0, 0.2, 0.4, 0.6 and 0.8. Each includes its lower bound. The last
includes 1. Assign bins using the direct β/(α+β) ratio to retain 0.2 after
three complete days. The v1 loss still uses the original service probability.
Report observed frequencies and sample sizes, with an undefined
frequency for an empty bin. Evaluation coverage divides observed days by the
number of scheduled days.

| Day | Report | Daily forecast | v1 forecast | Daily squared error |
| --- | --- | --- | --- | --- |
| D1 | 1.0 | 1/2 | 1/2 | 1/4 |
| D2 | Missing | 1/3 | 1/3 | — |
| D3 | 0.8 | 1/3 | 1/3 | 4/9 |
| D4 | 1.0 | 1/2 | 3/8 | 1/4 |

Coverage is 3/4. Daily Brier is 17/54, v1 Brier is 481/1728 and constant
Brier is 1/4. Daily log loss is ln(12)/3. **The daily model loses to both
baselines in this case.** Preserve that result. Synthetic checks establish
calculation and ordering only. Real calibration, action usefulness and
commercial impact remain unmeasured.

### Offline sensitivity and missingness

The same command compares seven forecasts. Only `daily` uses the current
seven-day Beta(1,1) estimate. The offline `beta_2` and `beta_3` variants use
(a+k)/(2a+n) with a=2 and 3. For a single complete day the three probabilities
are 1/3, 2/5 and 3/7. On the four-day control Beta(2,2) scores 43/150, still
worse than v1 and the constant. The production prior stays unchanged.

The constant and v1 remain reference forecasts. The `previous` baseline uses
(1+y)/3 from the last observed binary outcome y. The `cumulative` baseline uses
one pseudo-count per outcome and all earlier eligible dates. Both default to
0.5 before any observation and skip missing reports.

The `matrix` contains 7, 14, 28 and 56-day prefixes of each synthetic stream
starting 1 January 2026 UTC. All models use the same reported outcomes. Each
prediction is frozen before the current outcome, including on days without a
report. Every prefix is scored on its own observed subset. These nested
prefixes are dependent.

| Stream | Fixture and diagnostic |
| --- | --- |
| B01 | Complete every day. The incomplete-only mean stays undefined. |
| B02 | Repeat 0.95, 0.97, 0.99. |
| B03 | Constant 0.80. |
| B04 | Repeat 0.30, 0.40, 0.50. Compare magnitudes with B02. |
| B05 | Rise from 0.40 to 1 over 28 days, then hold. |
| B06 | Fall from 1 to 0.40 over 28 days, then hold. |
| B07 | Alternate 1 and 0.40 starting with 1. |
| B08 | Report 0.40 on Saturdays and Sundays, 1 otherwise. |
| B09 | Use B07, omitting positions 2, 5 and 7 of each week. |
| B10 | Hide every incomplete B07 day from both forecasting and scoring. |
| B11 | Switch from 1 to 0.40 on day 4. |
| B12 | Repeat the original four-day control. Keep D1–D4 separately. |

For B10 the only comparison to the full schedule is an aggregate calculated
after prediction. Over 56 dates, coverage is 1/2, the reported incomplete rate
is zero and the complete synthetic schedule's rate is 1/2. The hidden reports
cannot be recovered from observed data. For B11, `adaptation_days` counts
elapsed days from the switch to the first forecast strictly above 0.5. Null
means the prefix ends before any crossing. This diagnostic has no authority to
trigger an action.

For each model, `calibration_error` is the count-weighted mean absolute
difference between the bin's mean forecast and observed incomplete frequency.
Empty bins have null means and do not contribute. No observed outcomes gives
null calibration error. These synthetic diagnostics cannot establish calibration
on real people.

### Population sensitivity

`weighted_brier` enumerates all 256 binary histories of eight independent
days at fixed incomplete probabilities 0.2, 0.5 and 0.8. Complete and incomplete
scores are 1 and 0.8. Only day eight is scored. With fixed weights, each count
of incomplete reports in the first seven days has a single forecast for these
five models. Reuse eight evaluations of the actual service and daily projection.
Each history with r incomplete outcomes in eight days has weight
p^r × (1−p)^(8−r). Order-sensitive baselines stay in the sequential matrix.
These population assumptions describe a sensitivity check. The command never
selects a winner or changes a runtime prior.

## VPS observations on 2026-12-19

An independent enumeration with exact fractions reproduced the weighted
Brier results for all 256 histories (`study01/exact.json`, shown rounded).
The lowest loss depends on the assumed population.

| Incomplete rate | Constant | v1 | Beta(1,1) | Beta(2,2) | Beta(3,3) |
| --- | --- | --- | --- | --- | --- |
| 20% | 0.250000 | 0.163514 | 0.178272 | 0.181157 | 0.185799 |
| 50% | 0.250000 | 0.303850 | 0.271605 | 0.264463 | 0.260355 |
| 80% | 0.250000 | 0.272069 | 0.178272 | 0.181157 | 0.185799 |

B10 hid all 28 incomplete days out of 56. B11 crossed 0.5 four days after
the change for Beta(1,1) and one day after it for the previous-outcome baseline.

The PostgreSQL 15.19 CI fixture used pgvector 0.8.6, READ COMMITTED and
separate backend processes (`realpg02`). Ten pairs of duplicate closes each
persisted one increment. Ten mixed first writes each persisted two increments.
Four busy responses required retry. Holding the subject lock returned 503,
another subject remained independent, and retry applied the original score
once. This exercise used synthetic subjects and did not verify deployed
accounts or mixed-version operation.

### Paired timing

The shared VPS trial (`timing02/paired.json`) compared `9b8ff9e64` with this
revision using ten interleaved ABBA blocks and 200 samples per version.
Each core sample averages 30 calls. Builder timings include two SQLite SELECTs
in both versions. Dense input contains 275 meal logs and seven closings.
Cursor times cover only the statement execution intervals within the builder.

| Wall time (median / p95) | Base | Revised |
| --- | --- | --- |
| Empty core, µs | 18.73 / 35.64 | 2.56 / 4.58 |
| Seven closings, µs | 66.82 / 135.13 | 26.88 / 98.34 |
| 250 duplicate rows, µs | 476.85 / 1139.96 | 408.59 / 1215.40 |
| Empty builder, ms | 2.889 / 7.770 | 3.187 / 5.477 |
| Empty cursors, ms | 0.442 / 0.833 | 0.466 / 0.705 |
| Dense builder, ms | 5.864 / 12.195 | 6.260 / 16.737 |
| Dense cursors, ms | 0.877 / 1.455 | 0.895 / 1.887 |

Core medians fell. Both builder medians rose, as did dense builder p95 and
duplicate-heavy core p95. The trial establishes no end-to-end speedup or
production latency bound.

## Operational boundary

Before rollout or rollback, drain old write traffic and verify all old
application workers have stopped before admitting the new version. The
self-hosted stop and start sequence (`scripts/deploy.sh:1587,1695`) illustrates
that boundary. Compose recreation alone cannot prove that every replica has
drained. Hold the transition if old writers remain or pending outcomes cannot
be reconciled. Mixed versions are unsafe because old binaries ignore the lock
and can persist the increment separately from its marker. A code rollback
cannot repair previously counted events.

Compare service latency (median and p95) and SQL counts before and after
on identical empty, dense, write and replay cases. Keep the source, host,
load and raw measurements beside the run evidence. To roll back the daily
projection, revert its internal integration independently of the journal fix.
Keep the journal and v1 state. Active coaching requires separate account,
goal, permission, action and real-world evaluation work under AC-06.
