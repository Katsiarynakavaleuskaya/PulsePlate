# PR 2430 — Review Governance

Review-Seal-Version: v1

## Lane Start Provenance
Packet: `artifacts/orchestration/task_packets/63db9cbaa196.json`

## Experiment Runner Evidence
Artifact: `artifacts/orchestration/experiments/results/oracle_attachments/ec2c2c70ff57495ad999ba6eae5e9158701f59e01bbbe2c9148b63fcfbd6247b/result.json`

## Discussion Thread Pass
- [x] Discussion-thread pass completed
- [x] Fixed in commit mapping completed

## Fixed in Commit Mapping

Disposition: FIXED
Commit: 0423e8c3b5e65f00e283c5e86debe7544ae3b986
Evidence: core/insight/fitchef_output_safety.py:28-85 and core/insight/fitchef_companion.py:1049-1059 check second-person instructions. tests/edges/test_fitchef_output_safety.py:100 and tests/test_fitchef_structured_api.py:2192 cover the isolated replacement and VIP response.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2430#discussion_r4103858688 -> 0423e8c3b5e65f00e283c5e86debe7544ae3b986

Disposition: FIXED
Commit: 0423e8c3b5e65f00e283c5e86debe7544ae3b986
Evidence: tests/test_fitchef_companion_helpers.py:349-380 changes only one value per case and checks both fallback actions. tests/edges/test_fitchef_output_safety.py:100 covers each of seven VIP positions across 13 text variants.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2430#discussion_r4103858695 -> 0423e8c3b5e65f00e283c5e86debe7544ae3b986

Disposition: FIXED
Commit: 534c61fa7ea202ece6c13a4714745aebd40f230f
Evidence: core/insight/fitchef_output_safety.py:143-156 checks projected text without requiring a format marker. tests/edges/test_fitchef_output_safety.py:134,228 exercises goal interpolation and both draft builders.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2430#discussion_r5080201742 -> 534c61fa7ea202ece6c13a4714745aebd40f230f

Disposition: FIXED
Commit: 534c61fa7ea202ece6c13a4714745aebd40f230f
Evidence: core/insight/fitchef_output_safety.py:158-173 checks only distress matches spanning actual field breaks in the joined projection. tests/edges/test_fitchef_output_safety.py:307-350 covers splits and complete denials.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2430#discussion_r5080201754 -> 534c61fa7ea202ece6c13a4714745aebd40f230f

Disposition: FIXED
Commit: 0423e8c3b5e65f00e283c5e86debe7544ae3b986
Evidence: Both original items are covered by the output-specific checker and isolated regression cases in tests/test_fitchef_companion_helpers.py:349-380 and tests/edges/test_fitchef_output_safety.py:100-122.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2430#pullrequestreview-5316859270 -> 0423e8c3b5e65f00e283c5e86debe7544ae3b986

Disposition: FIXED
Commit: 534c61fa7ea202ece6c13a4714745aebd40f230f
Evidence: The two projection findings have separate regression cases in tests/edges/test_fitchef_output_safety.py:228,307-350. The updated PR body identifies scope, files, verification, rollout limits and rollback. GitHub scope and Phase 2 checks passed on the corrected material.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2430#pullrequestreview-6538072073 -> 534c61fa7ea202ece6c13a4714745aebd40f230f

## Review Material Seal
<!-- PULSEPLATE_PR_REVIEW_SEAL_V1_BEGIN -->
<!-- pragma: allowlist nextline secret -->
{"authority":"human_asserted_content_receipt","code_review":{"blocking":false,"material_digest":"sha256:3f6a371d3e7f9e44596a1a6a9406b4a2bf96714a9bd788e35ea52a90754251cb","material_head_sha":"559b071d477210d4fe8a975862bf35231c08f63d","output_required":false,"review_claim":"none"},"codex_security":{"base_revision":"fa5696735350102b6f1b6bd4fe35fc87b06ec87e","blocking":false,"head_revision":"559b071d477210d4fe8a975862bf35231c08f63d","material_digest":"sha256:3f6a371d3e7f9e44596a1a6a9406b4a2bf96714a9bd788e35ea52a90754251cb","no_findings_claim":false,"output_required":false,"scan_claim":"none"},"material":{"base_ref_oid":"fa5696735350102b6f1b6bd4fe35fc87b06ec87e","digest":"sha256:3f6a371d3e7f9e44596a1a6a9406b4a2bf96714a9bd788e35ea52a90754251cb","material_head_sha":"559b071d477210d4fe8a975862bf35231c08f63d","merge_base_sha":"fa5696735350102b6f1b6bd4fe35fc87b06ec87e","policy_version":"pulseplate.material-classification/v1"},"pr_number":2430,"repository":"Katsiarynakavaleuskaya/PulsePlate","schema_version":"pulseplate.pr-review-seal/v1","self_review":{"actionable_findings_count":0,"authority":"repo_native_pulseplate_pr_review_advisory","blocking":false,"findings_count":1,"material_digest":"sha256:3f6a371d3e7f9e44596a1a6a9406b4a2bf96714a9bd788e35ea52a90754251cb","material_head_sha":"559b071d477210d4fe8a975862bf35231c08f63d","report_payload":{"actionable_findings_count":0,"base_ref_oid":"fa5696735350102b6f1b6bd4fe35fc87b06ec87e","calibration":{"case_labels":["review-source-degraded","large-diff-risk"],"false_positive_controls":["clean context must produce zero findings","benign fixed-mapping presence must not become a governance finding","warnings and governance uncertainty remain actionable findings, not diagnostic notes","review-source degradation is status/warning only unless an explicit blocking source finding exists","large diff risk is review-planning evidence, not a merge-readiness claim"],"posting_eligible":false,"posting_gate":"GitHub posting remains out of scope until a dedicated calibrated posting PR.","rubric_version":"pr4-2026-04-28"},"coordinator_packet":{"path":"artifacts/orchestration/task_packets/63db9cbaa196.json","role_order":["agent-coordinator","architecture-specialist","security-auditor","qa-engineer-agent","bug-hunter","data-scientist-agent"],"task_packet_id":"63db9cbaa196"},"decision_log":["This report is advisory and side-effect free.","This report does not post GitHub comments, resolve review threads, merge PRs, or claim merge readiness.","External CodeRabbit, Sourcery, and Cubic statuses remain separate PR governance signals."],"deferred_followups":[],"findings":[{"category":"tests","diagnostic_code":"large_diff_review_risk","disposition_candidate":"NOT-A-BUG","evidence":"Diff contains 1056 changed lines, above review-risk threshold 800.","file":"docs/roadmap/BACKLOG_LEDGER.md","gate_to_run":"make validate-changed","line":null,"role_agent":"bug-hunter","severity":"note","suggested_fix":"Confirm PR split rationale and targeted deterministic gates before opening review."}],"findings_count":1,"gate_plan":["python3 scripts/orchestration/check_preflight.py","python3 scripts/orchestration/check_agent_consistency.py","python3 -m pytest tests/test_pr_review_report.py tests/test_pr_review_context.py -q","Add and fill docs/review/PR_<N>_FIXED_MAPPING.md before merge-ready loop","make test-fast","make validate-changed"],"generated_at_utc":"2026-12-29T01:52:55Z","material_digest":"sha256:3f6a371d3e7f9e44596a1a6a9406b4a2bf96714a9bd788e35ea52a90754251cb","material_head_sha":"559b071d477210d4fe8a975862bf35231c08f63d","merge_base_sha":"fa5696735350102b6f1b6bd4fe35fc87b06ec87e","mode":"dry-run-report","review_source_status":[{"blocking":false,"evidence":"gh api repos/<repo>/pulls/<pr>","fallback_required":false,"reason":"","source":"github_pr_metadata","source_degraded":false,"status":"available"},{"blocking":false,"evidence":"fa5696735350102b6f1b6bd4fe35fc87b06ec87e..559b071d477210d4fe8a975862bf35231c08f63d","fallback_required":false,"reason":"","source":"git_diff","source_degraded":false,"status":"available"},{"blocking":false,"evidence":"docs/review/PR_2430_FIXED_MAPPING.md","fallback_required":true,"reason":"Fixed-mapping artifact unavailable","source":"fixed_mapping_artifact","source_degraded":true,"status":"unavailable"}],"role_review":[{"role_agent":"agent-coordinator","summary":"agent-coordinator has no deterministic findings from the supplied context."},{"role_agent":"architecture-specialist","summary":"architecture-specialist has no deterministic findings from the supplied context."},{"role_agent":"security-auditor","summary":"security-auditor has no deterministic findings from the supplied context."},{"role_agent":"qa-engineer-agent","summary":"qa-engineer-agent has no deterministic findings from the supplied context."},{"role_agent":"bug-hunter","summary":"bug-hunter flagged 1 advisory finding(s) for human review."},{"role_agent":"data-scientist-agent","summary":"data-scientist-agent has no scoring calibration changes in this dry-run report."}],"schema_version":"2.0.0","scope_reviewed":{"changed_files":["core/insight/fitchef_companion.py","core/insight/fitchef_output_safety.py","docs/contracts/FITCHEF_STRUCTURED_COACH_CONTRACT.md","docs/roadmap/BACKLOG_LEDGER.md","tests/edges/test_fitchef_output_safety.py","tests/test_fitchef_companion_helpers.py","tests/test_fitchef_structured_api.py"],"diff_summary":{"additions":954,"changed_lines":1056,"deletions":102,"files":7},"fixed_mapping_errors":[],"omitted_surfaces":["GitHub posting","PR thread resolution","merge readiness claims"],"pr_metadata_available":true,"scoped_agents_md":["AGENTS.md","core/AGENTS.md","tests/AGENTS.md"]},"warnings":[]},"report_sha256":"sha256:aebd807ba852380c8b3d511a5a289775d052ee631dd8fc6f53e7c240cf908373","review_claim":"none","review_tool":"pulseplate-pr-review","schema_version":"pulseplate.self-review-advisory/v1","status":"advisory_report_attached"}}
<!-- PULSEPLATE_PR_REVIEW_SEAL_V1_END -->
