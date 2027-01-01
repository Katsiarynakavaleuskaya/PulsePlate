# PR 2520 — Review Governance

Review-Seal-Version: v1

## Lane Start Provenance
Packet: `artifacts/orchestration/task_packets/bc4809566fc1.json`

## Experiment Runner Evidence
Artifact: `artifacts/orchestration/experiments/results/oracle_attachments/09059e8c30ff1c60a5e0b086188157f634f7876e02ddf2e5bdf0e78ed391be87/result.json`

## Discussion Thread Pass
- [x] Discussion-thread pass completed
- [x] Fixed in commit mapping completed

## Fixed in Commit Mapping

Disposition: FIXED
Commit: ebd2fa13af94f0981a68879eb3a08e1727488fe4
Evidence: scripts/release/check_ios_appstore_verify.py:1519 pins every directory descriptor and opens the file without following links. tests/ios/test_ios_appstore_verify.py:2048 checks a parent swap and a FIFO.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2520#discussion_r4989353495 -> ebd2fa13af94f0981a68879eb3a08e1727488fe4

Disposition: FIXED
Commit: ebd2fa13af94f0981a68879eb3a08e1727488fe4
Evidence: scripts/release/check_ios_appstore_verify.py:1579 handles Apple Unicode and octal literals. tests/ios/test_ios_appstore_verify.py:2048 covers both forms and a surrogate pair.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2520#discussion_r4989353496 -> ebd2fa13af94f0981a68879eb3a08e1727488fe4

Disposition: FIXED
Commit: ebd2fa13af94f0981a68879eb3a08e1727488fe4
Evidence: scripts/release/check_ios_appstore_verify.py:1621 checks parsed keys only. tests/ios/test_ios_appstore_verify.py:1989 accepts benign comments and rejects an escaped write key.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2520#discussion_r4989353499 -> ebd2fa13af94f0981a68879eb3a08e1727488fe4

Disposition: FIXED
Commit: ebd2fa13af94f0981a68879eb3a08e1727488fe4
Evidence: scripts/release/reviewer_packet_hashes.py:283 reports unscanned catalogs explicitly. tests/test_release_reviewer_packet_hashes.py:443 exercises both unsupported formats.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2520#discussion_r4989353501 -> ebd2fa13af94f0981a68879eb3a08e1727488fe4

Disposition: FIXED
Commit: ebd2fa13af94f0981a68879eb3a08e1727488fe4
Evidence: scripts/release/reviewer_packet_hashes.py:267 permits one line ending without stripping spaces. tests/test_release_reviewer_packet_hashes.py:381 checks leading and trailing whitespace, CRLF and repeated newlines.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2520#discussion_r4989353505 -> ebd2fa13af94f0981a68879eb3a08e1727488fe4

Disposition: FIXED
Commit: 86947f6c370e4b9d211c5b2debc10f91e608729f
Evidence: tests/ios/test_ios_appstore_verify.py:1989 and :2038 verify the actual permission failure and each parser diagnostic. The independent synchronized Oracle ran 68 tests successfully.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2520#discussion_r4989365856 -> 86947f6c370e4b9d211c5b2debc10f91e608729f

Disposition: FIXED
Commit: 8531cc1cd3fdaea0b6ade8f0abfbd90e64e71f18
Evidence: tests/test_release_reviewer_packet_hashes.py:167 builds 24 complete packages and verifies zero baseline errors. At line 260 six independent cases check the exact sole error. Both affected suites passed 58 tests on Linux.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2520#discussion_r5114046563 -> 8531cc1cd3fdaea0b6ade8f0abfbd90e64e71f18

Disposition: FIXED
Commit: ebd2fa13af94f0981a68879eb3a08e1727488fe4
Evidence: The five child fixes cover pinned reads, decoded literals, permission keys, unsupported catalog formats and padded URLs. tests/ios/test_ios_appstore_verify.py:1989 and tests/test_release_reviewer_packet_hashes.py:381 cover these checks.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2520#pullrequestreview-6425617500 -> ebd2fa13af94f0981a68879eb3a08e1727488fe4

Disposition: FIXED
Commit: 86947f6c370e4b9d211c5b2debc10f91e608729f
Evidence: tests/ios/test_ios_appstore_verify.py:1989 and :2038 verify the actual permission failure and each parser diagnostic. The independent synchronized Oracle ran 68 tests successfully.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2520#pullrequestreview-6425631302 -> 86947f6c370e4b9d211c5b2debc10f91e608729f

Disposition: FIXED
Commit: 8531cc1cd3fdaea0b6ade8f0abfbd90e64e71f18
Evidence: tests/test_release_reviewer_packet_hashes.py:167 builds 24 complete packages and verifies zero baseline errors. At line 260 six independent cases check the exact sole error. Both affected suites passed 58 tests on Linux.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2520#pullrequestreview-6580402432 -> 8531cc1cd3fdaea0b6ade8f0abfbd90e64e71f18

## Review Material Seal
<!-- PULSEPLATE_PR_REVIEW_SEAL_V1_BEGIN -->
<!-- pragma: allowlist nextline secret -->
{"authority":"human_asserted_content_receipt","code_review":{"blocking":false,"material_digest":"sha256:e2e33f3d2f8bc66ad4708ea24dc207ec980c067b45dca667ba8a534d3d92b10d","material_head_sha":"8531cc1cd3fdaea0b6ade8f0abfbd90e64e71f18","output_required":false,"review_claim":"none"},"codex_security":{"base_revision":"038ece05c901c0da13fbcaa7d3680821bcbe8cc8","blocking":false,"head_revision":"8531cc1cd3fdaea0b6ade8f0abfbd90e64e71f18","material_digest":"sha256:e2e33f3d2f8bc66ad4708ea24dc207ec980c067b45dca667ba8a534d3d92b10d","no_findings_claim":false,"output_required":false,"scan_claim":"none"},"material":{"base_ref_oid":"038ece05c901c0da13fbcaa7d3680821bcbe8cc8","digest":"sha256:e2e33f3d2f8bc66ad4708ea24dc207ec980c067b45dca667ba8a534d3d92b10d","material_head_sha":"8531cc1cd3fdaea0b6ade8f0abfbd90e64e71f18","merge_base_sha":"038ece05c901c0da13fbcaa7d3680821bcbe8cc8","policy_version":"pulseplate.material-classification/v1"},"pr_number":2520,"repository":"Katsiarynakavaleuskaya/PulsePlate","schema_version":"pulseplate.pr-review-seal/v1","self_review":{"actionable_findings_count":0,"authority":"repo_native_pulseplate_pr_review_advisory","blocking":false,"findings_count":1,"material_digest":"sha256:e2e33f3d2f8bc66ad4708ea24dc207ec980c067b45dca667ba8a534d3d92b10d","material_head_sha":"8531cc1cd3fdaea0b6ade8f0abfbd90e64e71f18","report_payload":{"actionable_findings_count":0,"base_ref_oid":"038ece05c901c0da13fbcaa7d3680821bcbe8cc8","calibration":{"case_labels":["review-source-degraded","large-diff-risk"],"false_positive_controls":["clean context must produce zero findings","benign fixed-mapping presence must not become a governance finding","warnings and governance uncertainty remain actionable findings, not diagnostic notes","review-source degradation is status/warning only unless an explicit blocking source finding exists","large diff risk is review-planning evidence, not a merge-readiness claim"],"posting_eligible":false,"posting_gate":"GitHub posting remains out of scope until a dedicated calibrated posting PR.","rubric_version":"pr4-2026-04-28"},"coordinator_packet":{"path":"artifacts/orchestration/task_packets/bc4809566fc1.json","role_order":["agent-coordinator","architecture-specialist","security-auditor","qa-engineer-agent","bug-hunter","data-scientist-agent"],"task_packet_id":"bc4809566fc1"},"decision_log":["This report is advisory and side-effect free.","This report does not post GitHub comments, resolve review threads, merge PRs, or claim merge readiness.","External CodeRabbit, Sourcery, and Cubic statuses remain separate PR governance signals."],"deferred_followups":[],"findings":[{"category":"tests","diagnostic_code":"large_diff_review_risk","disposition_candidate":"NOT-A-BUG","evidence":"Diff contains 873 changed lines, above review-risk threshold 800.","file":"docs/roadmap/BACKLOG_LEDGER.md","gate_to_run":"make validate-changed","line":null,"role_agent":"bug-hunter","severity":"note","suggested_fix":"Confirm PR split rationale and targeted deterministic gates before opening review."}],"findings_count":1,"gate_plan":["python3 scripts/orchestration/check_preflight.py","python3 scripts/orchestration/check_agent_consistency.py","python3 -m pytest tests/test_pr_review_report.py tests/test_pr_review_context.py -q","Add and fill docs/review/PR_<N>_FIXED_MAPPING.md before merge-ready loop","make test-fast","make validate-changed"],"generated_at_utc":"2027-01-01T02:50:38Z","material_digest":"sha256:e2e33f3d2f8bc66ad4708ea24dc207ec980c067b45dca667ba8a534d3d92b10d","material_head_sha":"8531cc1cd3fdaea0b6ade8f0abfbd90e64e71f18","merge_base_sha":"038ece05c901c0da13fbcaa7d3680821bcbe8cc8","mode":"dry-run-report","review_source_status":[{"blocking":false,"evidence":"gh api repos/<repo>/pulls/<pr>","fallback_required":false,"reason":"","source":"github_pr_metadata","source_degraded":false,"status":"available"},{"blocking":false,"evidence":"038ece05c901c0da13fbcaa7d3680821bcbe8cc8..8531cc1cd3fdaea0b6ade8f0abfbd90e64e71f18","fallback_required":false,"reason":"","source":"git_diff","source_degraded":false,"status":"available"},{"blocking":false,"evidence":"docs/review/PR_2520_FIXED_MAPPING.md","fallback_required":true,"reason":"Fixed-mapping artifact unavailable","source":"fixed_mapping_artifact","source_degraded":true,"status":"unavailable"}],"role_review":[{"role_agent":"agent-coordinator","summary":"agent-coordinator has no deterministic findings from the supplied context."},{"role_agent":"architecture-specialist","summary":"architecture-specialist has no deterministic findings from the supplied context."},{"role_agent":"security-auditor","summary":"security-auditor has no deterministic findings from the supplied context."},{"role_agent":"qa-engineer-agent","summary":"qa-engineer-agent has no deterministic findings from the supplied context."},{"role_agent":"bug-hunter","summary":"bug-hunter flagged 1 advisory finding(s) for human review."},{"role_agent":"data-scientist-agent","summary":"data-scientist-agent has no scoring calibration changes in this dry-run report."}],"schema_version":"2.0.0","scope_reviewed":{"changed_files":["docs/roadmap/BACKLOG_LEDGER.md","docs/runbooks/IOS_APPSTORE_ASSETS_ROLLOUT.md","scripts/AGENTS.md","scripts/release/apple_locale_targets.json","scripts/release/check_ios_appstore_verify.py","scripts/release/reviewer_packet_hashes.py","tests/ios/test_ios_appstore_verify.py","tests/test_release_reviewer_packet_hashes.py"],"diff_summary":{"additions":832,"changed_lines":873,"deletions":41,"files":8},"fixed_mapping_errors":[],"omitted_surfaces":["GitHub posting","PR thread resolution","merge readiness claims"],"pr_metadata_available":true,"scoped_agents_md":["AGENTS.md","scripts/AGENTS.md","tests/AGENTS.md"]},"warnings":[]},"report_sha256":"sha256:97a2e85edf6a0b376f9c4d06b57f2287feb25a9300714539ba8d225cfdb3dcdd","review_claim":"none","review_tool":"pulseplate-pr-review","schema_version":"pulseplate.self-review-advisory/v1","status":"advisory_report_attached"}}
<!-- PULSEPLATE_PR_REVIEW_SEAL_V1_END -->
