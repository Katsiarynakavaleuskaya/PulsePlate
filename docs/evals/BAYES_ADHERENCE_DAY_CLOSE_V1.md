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
