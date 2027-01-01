# PR 2516 — Review Governance

Review-Seal-Version: v1

## Lane Start Provenance
Packet: `artifacts/orchestration/task_packets/d6821599a47c.json`

## Experiment Runner Evidence
Artifact: `artifacts/orchestration/experiments/results/oracle_attachments/f992a3d3ce03bda23e2d8a8d74b14b8da6920cc6622999fae3afa358f28e8b9c/result.json`

## Discussion Thread Pass
- [x] Discussion-thread pass completed
- [x] Fixed in commit mapping completed

## Fixed in Commit Mapping

Disposition: FIXED
Commit: 7c021c1a6ccaa8b87bc1731515dcba4979c4d03d
Evidence: app/routers/bayes_adherence.py:60 and app/routers/nutrition_log.py:219 acquire the same subject lock. tests/edges/test_bayes_daily_adherence.py:351 covers simultaneous first writes.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2516#discussion_r4987285758 -> 7c021c1a6ccaa8b87bc1731515dcba4979c4d03d

Disposition: FIXED
Commit: 7c021c1a6ccaa8b87bc1731515dcba4979c4d03d
Evidence: app/services/coaching_state_builder.py:235-273 reads the analyzer and closing rows in one SQL statement. tests/test_user_coaching_state.py:1184 checks both query count and a consistent projection.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2516#discussion_r4987285764 -> 7c021c1a6ccaa8b87bc1731515dcba4979c4d03d

Disposition: FIXED
Commit: 7c021c1a6ccaa8b87bc1731515dcba4979c4d03d
Evidence: tests/test_bayes_adherence_replay.py:48-65 sets DATABASE_URL only in an isolated child. The parent engine and environment are unchanged.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2516#discussion_r4987294463 -> 7c021c1a6ccaa8b87bc1731515dcba4979c4d03d

Disposition: FIXED
Commit: 7c021c1a6ccaa8b87bc1731515dcba4979c4d03d
Evidence: The file-backed journal fixture now in tests/edges/test_bayes_daily_adherence.py:165-178 sets check_same_thread=False and NullPool.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2516#discussion_r4987294466 -> 7c021c1a6ccaa8b87bc1731515dcba4979c4d03d

Disposition: FIXED
Commit: 7c021c1a6ccaa8b87bc1731515dcba4979c4d03d
Evidence: app/routers/_helpers.py:165-199 bounds admission before dispatch, uses a nonblocking PostgreSQL lock and a local one-second lock timeout. tests/edges/test_bayes_daily_adherence.py:466-554 verifies saturation, cancellation, contention and rollback.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2516#discussion_r4987295218 -> 7c021c1a6ccaa8b87bc1731515dcba4979c4d03d

Disposition: FIXED
Commit: 0d3a2f480cb66db251c23ebf7dd4a294e7ccb508
Evidence: tests/test_bayes_adherence_replay.py:155 uses the typed matrix report for actual replay data.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2516#discussion_r4988547770 -> 0d3a2f480cb66db251c23ebf7dd4a294e7ccb508

Disposition: FIXED
Commit: 0d3a2f480cb66db251c23ebf7dd4a294e7ccb508
Evidence: tests/test_user_coaching_state.py:1114,1185,1228 uses the database fixture protocol for each session scope.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2516#discussion_r4988547772 -> 0d3a2f480cb66db251c23ebf7dd4a294e7ccb508

Disposition: FIXED
Commit: 268b49607c132ab5b187195b09539838df4050b0
Evidence: tests/edges/test_bayes_daily_adherence.py:165-174 scopes each SQLite path by worker inside tmp_path.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2516#discussion_r4989039394 -> 268b49607c132ab5b187195b09539838df4050b0

Disposition: FIXED
Commit: 268b49607c132ab5b187195b09539838df4050b0
Evidence: tests/edges/test_bayes_daily_adherence.py:253-273 supplies complete pending records for the lock and unrelated-integrity cases.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2516#discussion_r4989039396 -> 268b49607c132ab5b187195b09539838df4050b0

Disposition: FIXED
Commit: 6ee1885aa927277d7b769be2e9f3d20020839cdd
Evidence: app/routers/_helpers.py:157-210 owns shared admission and locks for both routers. tests/edges/test_bayes_daily_adherence.py:484-525 exercises all three routes against one limit.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2516#discussion_r5075492262 -> 6ee1885aa927277d7b769be2e9f3d20020839cdd

Disposition: FIXED
Commit: 268b49607c132ab5b187195b09539838df4050b0
Evidence: tests/edges/test_bayes_daily_adherence.py:165-178,253-273 completes the two fixtures reported in the review summary.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2516#issuecomment-7864933192 -> 268b49607c132ab5b187195b09539838df4050b0

Disposition: FIXED
Commit: 7c021c1a6ccaa8b87bc1731515dcba4979c4d03d
Evidence: tests/test_bayes_adherence_replay.py:48-65 and tests/edges/test_bayes_daily_adherence.py:165-178 isolate the child environment and SQLite connections.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2516#pullrequestreview-6422873304 -> 7c021c1a6ccaa8b87bc1731515dcba4979c4d03d

Disposition: FIXED
Commit: 7c021c1a6ccaa8b87bc1731515dcba4979c4d03d
Evidence: app/routers/_helpers.py:165-199 and tests/edges/test_bayes_daily_adherence.py:466-554 cover the one security finding on bounded writer admission and timeouts.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2516#pullrequestreview-6422874220 -> 7c021c1a6ccaa8b87bc1731515dcba4979c4d03d

Disposition: FIXED
Commit: 0d3a2f480cb66db251c23ebf7dd4a294e7ccb508
Evidence: tests/test_bayes_adherence_replay.py:155 and tests/test_user_coaching_state.py:1114,1185,1228 replace loose annotations using actual typed reports and protocol.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2516#pullrequestreview-6424498380 -> 0d3a2f480cb66db251c23ebf7dd4a294e7ccb508

Disposition: FIXED
Commit: 268b49607c132ab5b187195b09539838df4050b0
Evidence: tests/edges/test_bayes_daily_adherence.py:165-178,253-273 isolates the database and completes event fixtures. PR description includes the file groups, choices, exact commands and next step.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2516#pullrequestreview-6425184501 -> 268b49607c132ab5b187195b09539838df4050b0

Disposition: FIXED
Commit: 6ee1885aa927277d7b769be2e9f3d20020839cdd
Evidence: app/routers/_helpers.py:157-210 owns one writer state. tests/edges/test_bayes_daily_adherence.py:484-525 verifies the shared two-slot limit.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2516#pullrequestreview-6532390819 -> 6ee1885aa927277d7b769be2e9f3d20020839cdd

Disposition: NOT-A-BUG
Evidence: docs/evals/BAYES_ADHERENCE_DAY_CLOSE_V1.md:258-265 and tests/edges/test_bayes_daily_adherence.py:196,224.
Reason: The supported transition drains and verifies all old writers before traffic resumes. Mixed binaries can double count and remain prohibited. Rollback cannot repair old ambiguous rows. This PR does not deploy.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2516#discussion_r4987285761

Disposition: NOT-A-BUG
Evidence: app/models/events.py:49-61, docs/evals/BAYES_ADHERENCE_DAY_CLOSE_V1.md:93-99 and tests/edges/test_bayes_daily_adherence.py:425.
Reason: The v1 uniqueness key includes the UTC server date, subject and source. Cross-midnight replay cannot be distinguished from permitted new-day key reuse. Global deduplication would discard a valid meal.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2516#discussion_r4987285762

Disposition: NOT-A-BUG
Evidence: tests/edges/test_bayes_daily_adherence.py:196,351,425, tests/test_user_coaching_state.py:1184 and docs/evals/BAYES_ADHERENCE_DAY_CLOSE_V1.md:258-265.
Reason: No independent issue beyond the four mapped findings. Both writers serialize and the projections share one statement. The day-scoped key and mandatory old-worker drain remain explicit. Rollback preserves the journal.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2516#pullrequestreview-6422863360

## Review Material Seal
<!-- PULSEPLATE_PR_REVIEW_SEAL_V1_BEGIN -->
<!-- pragma: allowlist nextline secret -->
{"authority":"human_asserted_content_receipt","code_review":{"blocking":false,"material_digest":"sha256:a8eb74ebf707d1cbcf33cb1666952d81229ee7d031fabb5d835d44106c42fdba","material_head_sha":"c3bbd9209d4e5261055cfed74ac39c241e8c9ea4","output_required":false,"review_claim":"none"},"codex_security":{"base_revision":"c53f98e004b41c66a9cd9f39b588b7748ea2ae92","blocking":false,"head_revision":"c3bbd9209d4e5261055cfed74ac39c241e8c9ea4","material_digest":"sha256:a8eb74ebf707d1cbcf33cb1666952d81229ee7d031fabb5d835d44106c42fdba","no_findings_claim":false,"output_required":false,"scan_claim":"none"},"material":{"base_ref_oid":"c53f98e004b41c66a9cd9f39b588b7748ea2ae92","digest":"sha256:a8eb74ebf707d1cbcf33cb1666952d81229ee7d031fabb5d835d44106c42fdba","material_head_sha":"c3bbd9209d4e5261055cfed74ac39c241e8c9ea4","merge_base_sha":"c53f98e004b41c66a9cd9f39b588b7748ea2ae92","policy_version":"pulseplate.material-classification/v1"},"pr_number":2516,"repository":"Katsiarynakavaleuskaya/PulsePlate","schema_version":"pulseplate.pr-review-seal/v1","self_review":{"actionable_findings_count":0,"authority":"repo_native_pulseplate_pr_review_advisory","blocking":false,"findings_count":1,"material_digest":"sha256:a8eb74ebf707d1cbcf33cb1666952d81229ee7d031fabb5d835d44106c42fdba","material_head_sha":"c3bbd9209d4e5261055cfed74ac39c241e8c9ea4","report_payload":{"actionable_findings_count":0,"base_ref_oid":"c53f98e004b41c66a9cd9f39b588b7748ea2ae92","calibration":{"case_labels":["review-source-degraded","large-diff-risk"],"false_positive_controls":["clean context must produce zero findings","benign fixed-mapping presence must not become a governance finding","warnings and governance uncertainty remain actionable findings, not diagnostic notes","review-source degradation is status/warning only unless an explicit blocking source finding exists","large diff risk is review-planning evidence, not a merge-readiness claim"],"posting_eligible":false,"posting_gate":"GitHub posting remains out of scope until a dedicated calibrated posting PR.","rubric_version":"pr4-2026-04-28"},"coordinator_packet":{"path":"artifacts/orchestration/task_packets/d6821599a47c.json","role_order":["agent-coordinator","architecture-specialist","security-auditor","qa-engineer-agent","bug-hunter","data-scientist-agent"],"task_packet_id":"d6821599a47c"},"decision_log":["This report is advisory and side-effect free.","This report does not post GitHub comments, resolve review threads, merge PRs, or claim merge readiness.","External CodeRabbit, Sourcery, and Cubic statuses remain separate PR governance signals."],"deferred_followups":[],"findings":[{"category":"tests","diagnostic_code":"large_diff_review_risk","disposition_candidate":"NOT-A-BUG","evidence":"Diff contains 2242 changed lines, above review-risk threshold 800.","file":"docs/roadmap/BACKLOG_LEDGER.md","gate_to_run":"make validate-changed","line":null,"role_agent":"bug-hunter","severity":"note","suggested_fix":"Confirm PR split rationale and targeted deterministic gates before opening review."}],"findings_count":1,"gate_plan":["python3 scripts/orchestration/check_preflight.py","python3 scripts/orchestration/check_agent_consistency.py","python3 -m pytest tests/test_pr_review_report.py tests/test_pr_review_context.py -q","Add and fill docs/review/PR_<N>_FIXED_MAPPING.md before merge-ready loop","make test-fast","make validate-changed"],"generated_at_utc":"2026-12-28T16:39:25Z","material_digest":"sha256:a8eb74ebf707d1cbcf33cb1666952d81229ee7d031fabb5d835d44106c42fdba","material_head_sha":"c3bbd9209d4e5261055cfed74ac39c241e8c9ea4","merge_base_sha":"c53f98e004b41c66a9cd9f39b588b7748ea2ae92","mode":"dry-run-report","review_source_status":[{"blocking":false,"evidence":"gh api repos/<repo>/pulls/<pr>","fallback_required":false,"reason":"","source":"github_pr_metadata","source_degraded":false,"status":"available"},{"blocking":false,"evidence":"c53f98e004b41c66a9cd9f39b588b7748ea2ae92..c3bbd9209d4e5261055cfed74ac39c241e8c9ea4","fallback_required":false,"reason":"","source":"git_diff","source_degraded":false,"status":"available"},{"blocking":false,"evidence":"docs/review/PR_2516_FIXED_MAPPING.md","fallback_required":true,"reason":"Fixed-mapping artifact unavailable","source":"fixed_mapping_artifact","source_degraded":true,"status":"unavailable"}],"role_review":[{"role_agent":"agent-coordinator","summary":"agent-coordinator has no deterministic findings from the supplied context."},{"role_agent":"architecture-specialist","summary":"architecture-specialist has no deterministic findings from the supplied context."},{"role_agent":"security-auditor","summary":"security-auditor has no deterministic findings from the supplied context."},{"role_agent":"qa-engineer-agent","summary":"qa-engineer-agent has no deterministic findings from the supplied context."},{"role_agent":"bug-hunter","summary":"bug-hunter flagged 1 advisory finding(s) for human review."},{"role_agent":"data-scientist-agent","summary":"data-scientist-agent has no scoring calibration changes in this dry-run report."}],"schema_version":"2.0.0","scope_reviewed":{"changed_files":[".secrets.baseline","app/routers/_helpers.py","app/routers/bayes_adherence.py","app/routers/nutrition_log.py","app/schemas/nutrition_log.py","app/schemas/user_coaching_state.py","app/services/coaching_state_builder.py","core/bayes/daily_adherence.py","docs/evals/BAYES_ADHERENCE_DAY_CLOSE_V1.md","docs/roadmap/BACKLOG_LEDGER.md","scripts/evals/run_bayes_adherence_replay.py","tests/edges/test_bayes_daily_adherence.py","tests/test_bayes_adherence_replay.py","tests/test_nutrition_log_idempotency.py","tests/test_user_coaching_state.py"],"diff_summary":{"additions":2050,"changed_lines":2242,"deletions":192,"files":15},"fixed_mapping_errors":[],"omitted_surfaces":["GitHub posting","PR thread resolution","merge readiness claims"],"pr_metadata_available":true,"scoped_agents_md":["AGENTS.md","app/AGENTS.md","core/AGENTS.md","scripts/AGENTS.md","tests/AGENTS.md"]},"warnings":[]},"report_sha256":"sha256:9d8408cc3112915b4aa86035a610e07c3942d51ef5780e96be5574d057ee9f04","review_claim":"none","review_tool":"pulseplate-pr-review","schema_version":"pulseplate.self-review-advisory/v1","status":"advisory_report_attached"}}
<!-- PULSEPLATE_PR_REVIEW_SEAL_V1_END -->
