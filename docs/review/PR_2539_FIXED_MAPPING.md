# PR 2539 — Review Governance

Review-Seal-Version: v1

## Lane Start Provenance
Packet: `artifacts/orchestration/task_packets/7d7ba47c4c50.json`

## Experiment Runner Evidence
Artifact: `artifacts/orchestration/experiments/results/oracle_attachments/5e62c7c0db4c624f2b9f49ad5904f183a286b1d21ed443bd5476b21444b20113/result.json`

## Discussion Thread Pass
- [x] Discussion-thread pass completed
- [x] Fixed in commit mapping completed

## Fixed in Commit Mapping

Disposition: FIXED
Commit: d1fdb3cc11971f6201e989bf20039c5e6d9133da
Evidence: scripts/ops/staging_monitor.py _queue_external persists recoveries and unsent openings before SMTP, covered by tests/test_staging_monitor.py::test_unsent_incidents_persist_through_close_and_restart.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2539#discussion_r5066139481 -> d1fdb3cc11971f6201e989bf20039c5e6d9133da

Disposition: FIXED
Commit: d1fdb3cc11971f6201e989bf20039c5e6d9133da
Evidence: scripts/ops/run_manual_staging.sh reads image refs in a portable while loop, covered by tests/test_staging_manual_workflow.py::test_registry_selection_pins_exact_roles.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2539#discussion_r5066149378 -> d1fdb3cc11971f6201e989bf20039c5e6d9133da

Disposition: FIXED
Commit: d1fdb3cc11971f6201e989bf20039c5e6d9133da
Evidence: scripts/ops/staging_monitor.py _queue_external persists recoveries and unsent openings before SMTP, covered by tests/test_staging_monitor.py::test_unsent_incidents_persist_through_close_and_restart.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2539#discussion_r5066149386 -> d1fdb3cc11971f6201e989bf20039c5e6d9133da

Disposition: FIXED
Commit: d1fdb3cc11971f6201e989bf20039c5e6d9133da
Evidence: scripts/ops/staging_monitor.py _queue_external persists recoveries and unsent openings before SMTP, covered by tests/test_staging_monitor.py::test_unsent_incidents_persist_through_close_and_restart.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2539#discussion_r5066149391 -> d1fdb3cc11971f6201e989bf20039c5e6d9133da

Disposition: FIXED
Commit: d1fdb3cc11971f6201e989bf20039c5e6d9133da
Evidence: tests/test_staging_manual_workflow.py::test_ops03_raw_postgres_registry changes child bytes at fixed length to isolate the digest rejection.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2539#discussion_r5066149396 -> d1fdb3cc11971f6201e989bf20039c5e6d9133da

Disposition: FIXED
Commit: d1fdb3cc11971f6201e989bf20039c5e6d9133da
Evidence: tests/test_staging_monitor.py::test_notification_marker_rejects_symlinks_and_root_paths_are_fixed verifies the parent before rejecting a symlink.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2539#discussion_r5066149397 -> d1fdb3cc11971f6201e989bf20039c5e6d9133da

Disposition: FIXED
Commit: c2af9395bdc3b794796f8dbbe1f34de7f1353c9e
Evidence: tests/test_staging_monitor.py::test_scheduled_backup_bound_to_service covers active and completed backups past the invocation deadline.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2539#discussion_r5066346690 -> c2af9395bdc3b794796f8dbbe1f34de7f1353c9e

Disposition: FIXED
Commit: 9be6aaf933e51fd3e30eb115e7213d9f8249dea2
Evidence: scripts/ops/staging_monitor.py _tls_context enforces TLS 1.2 or newer with certificate validation, checked in tests/test_staging_monitor.py by _assert_client_tls.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2539#discussion_r5066518849 -> 9be6aaf933e51fd3e30eb115e7213d9f8249dea2

Disposition: FIXED
Commit: 175a1a7f35a7f87b21f9342ded663ca092d76d38
Evidence: tests/test_staging_monitor.py::test_local_opening_must_be_confirmed_before_close exercises per-signal persistence and replay before resolution.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2539#discussion_r5080899566 -> 175a1a7f35a7f87b21f9342ded663ca092d76d38

Disposition: FIXED
Commit: 175a1a7f35a7f87b21f9342ded663ca092d76d38
Evidence: tests/test_staging_manual_workflow.py::test_registry_selection_pins_exact_roles requires the intended rejection diagnostic for each invalid case.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2539#discussion_r5080899568 -> 175a1a7f35a7f87b21f9342ded663ca092d76d38

Disposition: FIXED
Commit: d554590a7da5ffdb39d29c39de59452772bfda24
Evidence: tests/test_staging_monitor.py::test_opening_requires_continuous_live_alertmanager invalidates acceptance across Alertmanager restarts.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2539#discussion_r5081204917 -> d554590a7da5ffdb39d29c39de59452772bfda24

Disposition: FIXED
Commit: d554590a7da5ffdb39d29c39de59452772bfda24
Evidence: tests/test_staging_monitor.py::test_same_labels_wait_for_resolution_and_refresh_recovered_reopening exercises a reopened group through its refresh interval.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2539#discussion_r5081204921 -> d554590a7da5ffdb39d29c39de59452772bfda24

Disposition: FIXED
Commit: d1fdb3cc11971f6201e989bf20039c5e6d9133da
Evidence: scripts/ops/staging_monitor.py _queue_external persists recoveries and unsent openings before SMTP, covered by tests/test_staging_monitor.py::test_unsent_incidents_persist_through_close_and_restart.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2539#pullrequestreview-6521124575 -> d1fdb3cc11971f6201e989bf20039c5e6d9133da

Disposition: FIXED
Commit: d1fdb3cc11971f6201e989bf20039c5e6d9133da
Evidence: scripts/ops/run_manual_staging.sh portable registry loop, tests/test_staging_manual_workflow.py raw digest fixture and tests/test_staging_monitor.py unsent incident, recovery and symlink cases cover the five inline findings.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2539#pullrequestreview-6521136037 -> d1fdb3cc11971f6201e989bf20039c5e6d9133da

Disposition: FIXED
Commit: c2af9395bdc3b794796f8dbbe1f34de7f1353c9e
Evidence: tests/test_staging_monitor.py::test_scheduled_backup_bound_to_service covers active and completed backups past the invocation deadline.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2539#pullrequestreview-6521359370 -> c2af9395bdc3b794796f8dbbe1f34de7f1353c9e

Disposition: FIXED
Commit: 175a1a7f35a7f87b21f9342ded663ca092d76d38
Evidence: tests/test_staging_monitor.py::test_local_opening_must_be_confirmed_before_close and tests/test_staging_manual_workflow.py::test_registry_selection_pins_exact_roles verify pending openings and exact rejection paths.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2539#pullrequestreview-6538877794 -> 175a1a7f35a7f87b21f9342ded663ca092d76d38

Disposition: FIXED
Commit: d554590a7da5ffdb39d29c39de59452772bfda24
Evidence: scripts/ops/staging_monitor.py checks process continuity and group timing before closure, covered by restart and immediate recurrence cases in tests/test_staging_monitor.py.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2539#pullrequestreview-6539241760 -> d554590a7da5ffdb39d29c39de59452772bfda24

## Review Material Seal
<!-- PULSEPLATE_PR_REVIEW_SEAL_V1_BEGIN -->
<!-- pragma: allowlist nextline secret -->
{"authority":"human_asserted_content_receipt","code_review":{"blocking":false,"material_digest":"sha256:7975cf78275e2eb9c0f9faa856f9153582dfb4a591865fd3c059738b3c0dd630","material_head_sha":"d554590a7da5ffdb39d29c39de59452772bfda24","output_required":false,"review_claim":"none"},"codex_security":{"base_revision":"fa5696735350102b6f1b6bd4fe35fc87b06ec87e","blocking":false,"head_revision":"d554590a7da5ffdb39d29c39de59452772bfda24","material_digest":"sha256:7975cf78275e2eb9c0f9faa856f9153582dfb4a591865fd3c059738b3c0dd630","no_findings_claim":false,"output_required":false,"scan_claim":"none"},"material":{"base_ref_oid":"fa5696735350102b6f1b6bd4fe35fc87b06ec87e","digest":"sha256:7975cf78275e2eb9c0f9faa856f9153582dfb4a591865fd3c059738b3c0dd630","material_head_sha":"d554590a7da5ffdb39d29c39de59452772bfda24","merge_base_sha":"fa5696735350102b6f1b6bd4fe35fc87b06ec87e","policy_version":"pulseplate.material-classification/v1"},"pr_number":2539,"repository":"Katsiarynakavaleuskaya/PulsePlate","schema_version":"pulseplate.pr-review-seal/v1","self_review":{"actionable_findings_count":0,"authority":"repo_native_pulseplate_pr_review_advisory","blocking":false,"findings_count":1,"material_digest":"sha256:7975cf78275e2eb9c0f9faa856f9153582dfb4a591865fd3c059738b3c0dd630","material_head_sha":"d554590a7da5ffdb39d29c39de59452772bfda24","report_payload":{"actionable_findings_count":0,"base_ref_oid":"fa5696735350102b6f1b6bd4fe35fc87b06ec87e","calibration":{"case_labels":["review-source-degraded","large-diff-risk"],"false_positive_controls":["clean context must produce zero findings","benign fixed-mapping presence must not become a governance finding","warnings and governance uncertainty remain actionable findings, not diagnostic notes","review-source degradation is status/warning only unless an explicit blocking source finding exists","large diff risk is review-planning evidence, not a merge-readiness claim"],"posting_eligible":false,"posting_gate":"GitHub posting remains out of scope until a dedicated calibrated posting PR.","rubric_version":"pr4-2026-04-28"},"coordinator_packet":{"path":"artifacts/orchestration/task_packets/7d7ba47c4c50.json","role_order":["agent-coordinator","architecture-specialist","security-auditor","qa-engineer-agent","bug-hunter","data-scientist-agent"],"task_packet_id":"7d7ba47c4c50"},"decision_log":["This report is advisory and side-effect free.","This report does not post GitHub comments, resolve review threads, merge PRs, or claim merge readiness.","External CodeRabbit, Sourcery, and Cubic statuses remain separate PR governance signals."],"deferred_followups":[],"findings":[{"category":"tests","diagnostic_code":"large_diff_review_risk","disposition_candidate":"NOT-A-BUG","evidence":"Diff contains 2992 changed lines, above review-risk threshold 800.","file":"docs/roadmap/BACKLOG_LEDGER.md","gate_to_run":"make validate-changed","line":null,"role_agent":"bug-hunter","severity":"note","suggested_fix":"Confirm PR split rationale and targeted deterministic gates before opening review."}],"findings_count":1,"gate_plan":["python3 scripts/orchestration/check_preflight.py","python3 scripts/orchestration/check_agent_consistency.py","python3 -m pytest tests/test_pr_review_report.py tests/test_pr_review_context.py -q","Add and fill docs/review/PR_<N>_FIXED_MAPPING.md before merge-ready loop","make test-fast","make validate-changed"],"generated_at_utc":"2026-12-29T05:15:03Z","material_digest":"sha256:7975cf78275e2eb9c0f9faa856f9153582dfb4a591865fd3c059738b3c0dd630","material_head_sha":"d554590a7da5ffdb39d29c39de59452772bfda24","merge_base_sha":"fa5696735350102b6f1b6bd4fe35fc87b06ec87e","mode":"dry-run-report","review_source_status":[{"blocking":false,"evidence":"gh api repos/<repo>/pulls/<pr>","fallback_required":false,"reason":"","source":"github_pr_metadata","source_degraded":false,"status":"available"},{"blocking":false,"evidence":"fa5696735350102b6f1b6bd4fe35fc87b06ec87e..d554590a7da5ffdb39d29c39de59452772bfda24","fallback_required":false,"reason":"","source":"git_diff","source_degraded":false,"status":"available"},{"blocking":false,"evidence":"docs/review/PR_2539_FIXED_MAPPING.md","fallback_required":true,"reason":"Fixed-mapping artifact unavailable","source":"fixed_mapping_artifact","source_degraded":true,"status":"unavailable"}],"role_review":[{"role_agent":"agent-coordinator","summary":"agent-coordinator has no deterministic findings from the supplied context."},{"role_agent":"architecture-specialist","summary":"architecture-specialist has no deterministic findings from the supplied context."},{"role_agent":"security-auditor","summary":"security-auditor has no deterministic findings from the supplied context."},{"role_agent":"qa-engineer-agent","summary":"qa-engineer-agent has no deterministic findings from the supplied context."},{"role_agent":"bug-hunter","summary":"bug-hunter flagged 1 advisory finding(s) for human review."},{"role_agent":"data-scientist-agent","summary":"data-scientist-agent has no scoring calibration changes in this dry-run report."}],"schema_version":"2.0.0","scope_reviewed":{"changed_files":["deploy/AGENTS.md","deploy/systemd/pulseplate-ops03@.service.example","deploy/systemd/pulseplate-ops03@.timer.example","docs/deploy/OPERATIONAL_SIGNALS.md","docs/deploy/STAGING.md","docs/roadmap/BACKLOG_LEDGER.md","scripts/AGENTS.md","scripts/ci/ci_risk_profile.py","scripts/ops/run_manual_staging.sh","scripts/ops/staging_monitor.py","tests/edges/test_ops03_staging_boundaries.py","tests/test_ci_risk_profile.py","tests/test_staging_manual_workflow.py","tests/test_staging_monitor.py"],"diff_summary":{"additions":2973,"changed_lines":2992,"deletions":19,"files":14},"fixed_mapping_errors":[],"omitted_surfaces":["GitHub posting","PR thread resolution","merge readiness claims"],"pr_metadata_available":true,"scoped_agents_md":["AGENTS.md","deploy/AGENTS.md","scripts/AGENTS.md","tests/AGENTS.md"]},"warnings":[]},"report_sha256":"sha256:e0e619a7007a25d418564e7ba0336f33c161bb46938ee2e742f1ff72531ec55a","review_claim":"none","review_tool":"pulseplate-pr-review","schema_version":"pulseplate.self-review-advisory/v1","status":"advisory_report_attached"}}
<!-- PULSEPLATE_PR_REVIEW_SEAL_V1_END -->
