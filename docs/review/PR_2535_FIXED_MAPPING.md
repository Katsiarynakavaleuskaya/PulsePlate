# PR 2535 — Review Governance

Review-Seal-Version: v1

## Lane Start Provenance
Packet: `artifacts/orchestration/task_packets/e87387172d0e.json`

## Experiment Runner Evidence
Artifact: `artifacts/orchestration/experiments/results/oracle_attachments/9480658d2b3427d492cad6280997d825aef5105a884f746100131c5a9e7be496/result.json`

## Discussion Thread Pass
- [x] Discussion-thread pass completed
- [x] Fixed in commit mapping completed

## Fixed in Commit Mapping

Disposition: NOT-A-BUG
Evidence: Sourcery reported 12 remaining review lines for 368 changed lines and did not perform the review.
Reason: The quota notice identifies no source defect. It provides no review or approval. The external review remains outstanding.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2535#issuecomment-8116714570

Disposition: NOT-A-BUG
Evidence: The connector summary for a8048d2e9 contains no request to change the source.
Reason: The status notification does not supply approval or a security finding disposition.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2535#issuecomment-8116717214

Disposition: NOT-A-BUG
Evidence: CodeRabbit reviewed a8048d2e9 and reports passing title and description checks with no inline findings.
Reason: The summary and optional actions identify no additional defect in the seven authored files.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2535#issuecomment-8116718610

Disposition: NOT-A-BUG
Evidence: The Codecov summary requests no changes. Job 161062135018 found no lines with Python coverage information in the TypeScript diff.
Reason: The summary provides no numeric diff coverage claim. Web test evidence is separate in job 161055774790.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2535#issuecomment-8117034801

Disposition: NOT-A-BUG
Evidence: The live PR body has a single discussion heading and pre-closeout marker, a named CI summary, split rationale and next step. CodeRabbit now marks the description check passed in issue comment 8116718610. Phase 2 job 161064724643 passed.
Reason: The duplicate claim is not reproducible. The additional template guidance was applied directly to PR metadata and required no tracked change.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2535#pullrequestreview-6520371087

## Review Material Seal
<!-- PULSEPLATE_PR_REVIEW_SEAL_V1_BEGIN -->
<!-- pragma: allowlist nextline secret -->
{"authority":"human_asserted_content_receipt","code_review":{"blocking":false,"material_digest":"sha256:22538d8a717e511b2a2d4fb7b6b21066f126805a808043ead13cc9675bccde32","material_head_sha":"a8048d2e902bd40dddde9da67c6d29b1144efcc3","output_required":false,"review_claim":"none"},"codex_security":{"base_revision":"00403d62f03d575ec4b8047bddf7edef52744228","blocking":false,"head_revision":"a8048d2e902bd40dddde9da67c6d29b1144efcc3","material_digest":"sha256:22538d8a717e511b2a2d4fb7b6b21066f126805a808043ead13cc9675bccde32","no_findings_claim":false,"output_required":false,"scan_claim":"none"},"material":{"base_ref_oid":"00403d62f03d575ec4b8047bddf7edef52744228","digest":"sha256:22538d8a717e511b2a2d4fb7b6b21066f126805a808043ead13cc9675bccde32","material_head_sha":"a8048d2e902bd40dddde9da67c6d29b1144efcc3","merge_base_sha":"00403d62f03d575ec4b8047bddf7edef52744228","policy_version":"pulseplate.material-classification/v1"},"pr_number":2535,"repository":"Katsiarynakavaleuskaya/PulsePlate","schema_version":"pulseplate.pr-review-seal/v1","self_review":{"actionable_findings_count":0,"authority":"repo_native_pulseplate_pr_review_advisory","blocking":false,"findings_count":1,"material_digest":"sha256:22538d8a717e511b2a2d4fb7b6b21066f126805a808043ead13cc9675bccde32","material_head_sha":"a8048d2e902bd40dddde9da67c6d29b1144efcc3","report_payload":{"actionable_findings_count":0,"base_ref_oid":"00403d62f03d575ec4b8047bddf7edef52744228","calibration":{"case_labels":["review-source-degraded","large-diff-risk"],"false_positive_controls":["clean context must produce zero findings","benign fixed-mapping presence must not become a governance finding","warnings and governance uncertainty remain actionable findings, not diagnostic notes","review-source degradation is status/warning only unless an explicit blocking source finding exists","large diff risk is review-planning evidence, not a merge-readiness claim"],"posting_eligible":false,"posting_gate":"GitHub posting remains out of scope until a dedicated calibrated posting PR.","rubric_version":"pr4-2026-04-28"},"coordinator_packet":{"path":"artifacts/orchestration/task_packets/e87387172d0e.json","role_order":["agent-coordinator","architecture-specialist","security-auditor","qa-engineer-agent","bug-hunter","data-scientist-agent"],"task_packet_id":"e87387172d0e"},"decision_log":["This report is advisory and side-effect free.","This report does not post GitHub comments, resolve review threads, merge PRs, or claim merge readiness.","External CodeRabbit, Sourcery, and Cubic statuses remain separate PR governance signals."],"deferred_followups":[],"findings":[{"category":"tests","diagnostic_code":"large_diff_review_risk","disposition_candidate":"NOT-A-BUG","evidence":"Diff contains 368 changed lines, above review-risk threshold 300.","file":"docs/roadmap/BACKLOG_LEDGER.md","gate_to_run":"make validate-changed","line":null,"role_agent":"bug-hunter","severity":"note","suggested_fix":"Confirm PR split rationale and targeted deterministic gates before opening review."}],"findings_count":1,"gate_plan":["python3 scripts/orchestration/check_preflight.py","python3 scripts/orchestration/check_agent_consistency.py","python3 -m pytest tests/test_pr_review_report.py tests/test_pr_review_context.py -q","Add and fill docs/review/PR_<N>_FIXED_MAPPING.md before merge-ready loop","make validate-changed"],"generated_at_utc":"2026-12-27T09:46:38Z","material_digest":"sha256:22538d8a717e511b2a2d4fb7b6b21066f126805a808043ead13cc9675bccde32","material_head_sha":"a8048d2e902bd40dddde9da67c6d29b1144efcc3","merge_base_sha":"00403d62f03d575ec4b8047bddf7edef52744228","mode":"dry-run-report","review_source_status":[{"blocking":false,"evidence":"gh api repos/<repo>/pulls/<pr>","fallback_required":false,"reason":"","source":"github_pr_metadata","source_degraded":false,"status":"available"},{"blocking":false,"evidence":"00403d62f03d575ec4b8047bddf7edef52744228..a8048d2e902bd40dddde9da67c6d29b1144efcc3","fallback_required":false,"reason":"","source":"git_diff","source_degraded":false,"status":"available"},{"blocking":false,"evidence":"docs/review/PR_2535_FIXED_MAPPING.md","fallback_required":true,"reason":"Fixed-mapping artifact unavailable","source":"fixed_mapping_artifact","source_degraded":true,"status":"unavailable"}],"role_review":[{"role_agent":"agent-coordinator","summary":"agent-coordinator has no deterministic findings from the supplied context."},{"role_agent":"architecture-specialist","summary":"architecture-specialist has no deterministic findings from the supplied context."},{"role_agent":"security-auditor","summary":"security-auditor has no deterministic findings from the supplied context."},{"role_agent":"qa-engineer-agent","summary":"qa-engineer-agent has no deterministic findings from the supplied context."},{"role_agent":"bug-hunter","summary":"bug-hunter flagged 1 advisory finding(s) for human review."},{"role_agent":"data-scientist-agent","summary":"data-scientist-agent has no scoring calibration changes in this dry-run report."}],"schema_version":"2.0.0","scope_reviewed":{"changed_files":["frontend/src/App.tsx","frontend/src/__tests__/App.routeLoading.test.tsx","frontend/src/api/client.ts","frontend/src/config/routes.ts","frontend/src/i18n.ts","frontend/src/i18n/index.ts","frontend/src/lib/analytics.ts"],"diff_summary":{"additions":205,"changed_lines":368,"deletions":163,"files":7},"fixed_mapping_errors":[],"omitted_surfaces":["GitHub posting","PR thread resolution","merge readiness claims"],"pr_metadata_available":true,"scoped_agents_md":["AGENTS.md","frontend/AGENTS.md"]},"warnings":[]},"report_sha256":"sha256:dff5aefb50a3a5ae82fef433fb722704a7a93fc8cf433dbf13e1a929d895a793","review_claim":"none","review_tool":"pulseplate-pr-review","schema_version":"pulseplate.self-review-advisory/v1","status":"advisory_report_attached"}}
<!-- PULSEPLATE_PR_REVIEW_SEAL_V1_END -->
