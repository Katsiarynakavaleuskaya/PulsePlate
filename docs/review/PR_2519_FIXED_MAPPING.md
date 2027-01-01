# PR 2519 — Review Governance

Review-Seal-Version: v1

## Lane Start Provenance
Packet: `artifacts/orchestration/task_packets/94c9f03b15d5.json`

## Experiment Runner Evidence
Artifact: `artifacts/orchestration/experiments/results/oracle_attachments/7ef1909498b54f8992702c8caa2a249635d93b78d3aeae589a13a06d635b5e9f/result.json`

## Discussion Thread Pass
- [x] Discussion-thread pass completed
- [x] Fixed in commit mapping completed

## Fixed in Commit Mapping

Disposition: FIXED
Commit: 03f4f863b91ad804ae107597bc7e07d650e4e1ab
Evidence: alembic/versions/202612190002_account_profile.py:108-134 locks the four profile tables before checking for retained rows and handles FORCE RLS inside a savepoint. The empty PostgreSQL downgrade and re-upgrade passed on the isolated VPS.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2519#discussion_r4988272736 -> 03f4f863b91ad804ae107597bc7e07d650e4e1ab

Disposition: FIXED
Commit: 03f4f863b91ad804ae107597bc7e07d650e4e1ab
Evidence: core/models.py:207-220 prevents create_all from creating a missing profile table in a managed PostgreSQL schema. The startup guard directs the operator to Alembic.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2519#discussion_r4988272737 -> 03f4f863b91ad804ae107597bc7e07d650e4e1ab

Disposition: FIXED
Commit: 03f4f863b91ad804ae107597bc7e07d650e4e1ab
Evidence: app/services/account_profile.py:175-197 refuses a stale state-changing restriction. tests/test_account_auth.py:814 covers late restrictions after resume.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2519#discussion_r4988272741 -> 03f4f863b91ad804ae107597bc7e07d650e4e1ab

Disposition: FIXED
Commit: 03f4f863b91ad804ae107597bc7e07d650e4e1ab
Evidence: app/security/account_session.py:204-219 sets bounded lock and statement timeouts before taking account locks. tests/test_account_auth.py:1235,1252 checks connection and pool bounds and the migrated PostgreSQL transaction.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2519#discussion_r4988272744 -> 03f4f863b91ad804ae107597bc7e07d650e4e1ab

Disposition: FIXED
Commit: 03f4f863b91ad804ae107597bc7e07d650e4e1ab
Evidence: app/services/account_profile.py:347-368 retains the original restriction timestamp when resuming or replacing an already withdrawn version. tests/test_account_auth.py:962 covers version history.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2519#discussion_r4988272746 -> 03f4f863b91ad804ae107597bc7e07d650e4e1ab

Disposition: FIXED
Commit: 03f4f863b91ad804ae107597bc7e07d650e4e1ab
Evidence: app/schemas/account_profile.py:130 and frontend/src/api/schema.ts:4218 keep resume optional. make openapi and make openapi-check reproduced the committed generated contract.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2519#discussion_r4988272747 -> 03f4f863b91ad804ae107597bc7e07d650e4e1ab

Disposition: FIXED
Commit: 03f4f863b91ad804ae107597bc7e07d650e4e1ab
Evidence: tests/test_account_auth.py:755-813 compares the state of the real owner immediately after denied cross-owner operations, before a subsequent owner retry.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2519#discussion_r4988272750 -> 03f4f863b91ad804ae107597bc7e07d650e4e1ab

Disposition: FIXED
Commit: 03f4f863b91ad804ae107597bc7e07d650e4e1ab
Evidence: tests/test_account_auth.py:985 verifies the authenticated account reference itself is absent from serialized export data.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2519#discussion_r4988272753 -> 03f4f863b91ad804ae107597bc7e07d650e4e1ab

Disposition: FIXED
Commit: 03f4f863b91ad804ae107597bc7e07d650e4e1ab
Evidence: alembic/versions/202612190002_account_profile.py:93-104 uses SQLAlchemy DDL against a table from a fixed inventory for the PostgreSQL RLS statements. Fresh and seeded PostgreSQL upgrades passed.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2519#discussion_r4988272757 -> 03f4f863b91ad804ae107597bc7e07d650e4e1ab

Disposition: FIXED
Commit: 03f4f863b91ad804ae107597bc7e07d650e4e1ab
Evidence: alembic/versions/202612190002_account_profile.py:93-104 binds the schema-qualified table via SQLAlchemy DDL for the owner policy, without interpolating a raw table name.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2519#discussion_r4988272758 -> 03f4f863b91ad804ae107597bc7e07d650e4e1ab

Disposition: FIXED
Commit: 03f4f863b91ad804ae107597bc7e07d650e4e1ab
Evidence: app/services/account_profile.py:42-43,265-272,420-438 bounds receipts to seven days and 1000 per owner. Exact replay precedes quota admission. tests/test_account_auth.py:860 verifies expiry, isolation and restriction access.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2519#discussion_r4988286322 -> 03f4f863b91ad804ae107597bc7e07d650e4e1ab

Disposition: FIXED
Commit: 1377e0dd5eca89c5f845a7c1f640f9b20cbb0a44
Evidence: app/services/account_profile.py:59-67 treats expiry at confirmation as a conflict. tests/test_account_auth.py:637 verifies HTTP 409 across UTC midnight during the five-minute preview, HTTP 422 on a fresh request and no write.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2519#discussion_r5099818567 -> 1377e0dd5eca89c5f845a7c1f640f9b20cbb0a44

Disposition: FIXED
Commit: 1377e0dd5eca89c5f845a7c1f640f9b20cbb0a44
Evidence: docs/contracts/API_CANONICAL_MAP.md:66-81 makes the disabled retry policy explicit. tests/test_account_auth.py:790-805 verifies 403, no mutation, continued restriction access, replay after re-enabling and expiry from the original acceptance.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2519#discussion_r5099818583 -> 1377e0dd5eca89c5f845a7c1f640f9b20cbb0a44

Disposition: FIXED
Commit: 1377e0dd5eca89c5f845a7c1f640f9b20cbb0a44
Evidence: app/services/account_profile.py:508-536 requires a verified external revision bound, rejects incompatible data and sets restored revisions above the lost timeline. tests/test_account_auth.py:523,997-1085,1356 covers exact integer headroom, invalid bounds, stale requests and PostgreSQL RLS denial.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2519#discussion_r5099818593 -> 1377e0dd5eca89c5f845a7c1f640f9b20cbb0a44

Disposition: FIXED
Commit: 03f4f863b91ad804ae107597bc7e07d650e4e1ab
Evidence: The ten inline findings in this review were corrected in the migration, session, model, contract and test changes. See alembic/versions/202612190002_account_profile.py:93-134, core/models.py:207, app/security/account_session.py:204 and tests/test_account_auth.py:755-989.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2519#pullrequestreview-6424161066 -> 03f4f863b91ad804ae107597bc7e07d650e4e1ab

Disposition: FIXED
Commit: 03f4f863b91ad804ae107597bc7e07d650e4e1ab
Evidence: The retained receipt finding is addressed by transaction-local expiry and bounded admission in app/services/account_profile.py:265-272,420-438. tests/test_account_auth.py:860 confirms replay and restrictions remain available.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2519#pullrequestreview-6424180561 -> 03f4f863b91ad804ae107597bc7e07d650e4e1ab

Disposition: FIXED
Commit: 1377e0dd5eca89c5f845a7c1f640f9b20cbb0a44
Evidence: All three inline requests have corrections in app/services/account_profile.py:59-67,508-536 and docs/contracts/API_CANONICAL_MAP.md:66-81,105-121. tests/test_account_auth.py:523,637,755,997-1085 verifies expiry, replay, recovery and restriction behavior.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2519#pullrequestreview-6562451377 -> 1377e0dd5eca89c5f845a7c1f640f9b20cbb0a44

Disposition: NOT-A-BUG
Evidence: tests/test_account_auth.py:1030-1085 recreates a post-backup revision and observes HTTP 409 without mutation after login. app/services/account_profile.py:508-536 checks the external bound against both tables before invalidation. docs/contracts/API_CANONICAL_MAP.md:105-121 requires independent history and reconciliation before reopening.
Reason: The summary requests review of residual operator error. The restored revision exceeds the independently established maximum issued revision. A backup alone cannot establish that maximum and the documented recovery procedure leaves access closed without this evidence. The earlier inline defect is mapped separately.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2519#issuecomment-7868645856

Disposition: NOT-A-BUG
Evidence: CI job 163468191623 measures 517 of 525 changed executable lines. tests/test_account_auth.py:1252-1363 executed with PostgreSQL 15 on the VPS in the 227-case run with zero skips, exercising connection timeouts, transaction-local RLS and refusal of recovery with the application role.
Reason: Reviewed the coverage report. Both the Codecov patch estimate of 97.90% and the canonical diff coverage of 98% exceed the 97% threshold. The CI misses are PostgreSQL paths. Native database verification is separate from CI coverage and does not change its denominator.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2519#issuecomment-8226599497

## Review Material Seal
<!-- PULSEPLATE_PR_REVIEW_SEAL_V1_BEGIN -->
<!-- pragma: allowlist nextline secret -->
{"authority":"human_asserted_content_receipt","code_review":{"blocking":false,"material_digest":"sha256:5a3db718adc12cdb6fc4dbe1596d345ef0ed923b9eb436b39f4464a6d48a44bd","material_head_sha":"1377e0dd5eca89c5f845a7c1f640f9b20cbb0a44","output_required":false,"review_claim":"none"},"codex_security":{"base_revision":"4653ad6b1a8f5348075a999a37ed50d545952491","blocking":false,"head_revision":"1377e0dd5eca89c5f845a7c1f640f9b20cbb0a44","material_digest":"sha256:5a3db718adc12cdb6fc4dbe1596d345ef0ed923b9eb436b39f4464a6d48a44bd","no_findings_claim":false,"output_required":false,"scan_claim":"none"},"material":{"base_ref_oid":"4653ad6b1a8f5348075a999a37ed50d545952491","digest":"sha256:5a3db718adc12cdb6fc4dbe1596d345ef0ed923b9eb436b39f4464a6d48a44bd","material_head_sha":"1377e0dd5eca89c5f845a7c1f640f9b20cbb0a44","merge_base_sha":"4653ad6b1a8f5348075a999a37ed50d545952491","policy_version":"pulseplate.material-classification/v1"},"pr_number":2519,"repository":"Katsiarynakavaleuskaya/PulsePlate","schema_version":"pulseplate.pr-review-seal/v1","self_review":{"actionable_findings_count":0,"authority":"repo_native_pulseplate_pr_review_advisory","blocking":false,"findings_count":1,"material_digest":"sha256:5a3db718adc12cdb6fc4dbe1596d345ef0ed923b9eb436b39f4464a6d48a44bd","material_head_sha":"1377e0dd5eca89c5f845a7c1f640f9b20cbb0a44","report_payload":{"actionable_findings_count":0,"base_ref_oid":"4653ad6b1a8f5348075a999a37ed50d545952491","calibration":{"case_labels":["review-source-degraded","large-diff-risk"],"false_positive_controls":["clean context must produce zero findings","benign fixed-mapping presence must not become a governance finding","warnings and governance uncertainty remain actionable findings, not diagnostic notes","review-source degradation is status/warning only unless an explicit blocking source finding exists","large diff risk is review-planning evidence, not a merge-readiness claim"],"posting_eligible":false,"posting_gate":"GitHub posting remains out of scope until a dedicated calibrated posting PR.","rubric_version":"pr4-2026-04-28"},"coordinator_packet":{"path":"artifacts/orchestration/task_packets/94c9f03b15d5.json","role_order":["agent-coordinator","architecture-specialist","security-auditor","qa-engineer-agent","bug-hunter","data-scientist-agent"],"task_packet_id":"94c9f03b15d5"},"decision_log":["This report is advisory and side-effect free.","This report does not post GitHub comments, resolve review threads, merge PRs, or claim merge readiness.","External CodeRabbit, Sourcery, and Cubic statuses remain separate PR governance signals."],"deferred_followups":[],"findings":[{"category":"tests","diagnostic_code":"large_diff_review_risk","disposition_candidate":"NOT-A-BUG","evidence":"Diff contains 4070 changed lines, above review-risk threshold 800.","file":"docs/roadmap/BACKLOG_LEDGER.md","gate_to_run":"make validate-changed","line":null,"role_agent":"bug-hunter","severity":"note","suggested_fix":"Confirm PR split rationale and targeted deterministic gates before opening review."}],"findings_count":1,"gate_plan":["python3 scripts/orchestration/check_preflight.py","python3 scripts/orchestration/check_agent_consistency.py","python3 -m pytest tests/test_pr_review_report.py tests/test_pr_review_context.py -q","Add and fill docs/review/PR_<N>_FIXED_MAPPING.md before merge-ready loop","make test-fast","make validate-changed"],"generated_at_utc":"2026-12-30T20:13:25Z","material_digest":"sha256:5a3db718adc12cdb6fc4dbe1596d345ef0ed923b9eb436b39f4464a6d48a44bd","material_head_sha":"1377e0dd5eca89c5f845a7c1f640f9b20cbb0a44","merge_base_sha":"4653ad6b1a8f5348075a999a37ed50d545952491","mode":"dry-run-report","review_source_status":[{"blocking":false,"evidence":"gh api repos/<repo>/pulls/<pr>","fallback_required":false,"reason":"","source":"github_pr_metadata","source_degraded":false,"status":"available"},{"blocking":false,"evidence":"4653ad6b1a8f5348075a999a37ed50d545952491..1377e0dd5eca89c5f845a7c1f640f9b20cbb0a44","fallback_required":false,"reason":"","source":"git_diff","source_degraded":false,"status":"available"},{"blocking":false,"evidence":"docs/review/PR_2519_FIXED_MAPPING.md","fallback_required":true,"reason":"Fixed-mapping artifact unavailable","source":"fixed_mapping_artifact","source_degraded":true,"status":"unavailable"}],"role_review":[{"role_agent":"agent-coordinator","summary":"agent-coordinator has no deterministic findings from the supplied context."},{"role_agent":"architecture-specialist","summary":"architecture-specialist has no deterministic findings from the supplied context."},{"role_agent":"security-auditor","summary":"security-auditor has no deterministic findings from the supplied context."},{"role_agent":"qa-engineer-agent","summary":"qa-engineer-agent has no deterministic findings from the supplied context."},{"role_agent":"bug-hunter","summary":"bug-hunter flagged 1 advisory finding(s) for human review."},{"role_agent":"data-scientist-agent","summary":"data-scientist-agent has no scoring calibration changes in this dry-run report."}],"schema_version":"2.0.0","scope_reviewed":{"changed_files":[".github/workflows/ci.yml",".secrets.baseline","alembic/versions/202612190002_account_profile.py","app/bootstrap/openapi.py","app/middleware/request_telemetry.py","app/routers/account.py","app/schemas/account_profile.py","app/security/account_session.py","app/services/account_profile.py","core/db.py","core/models.py","docs/contracts/API_CANONICAL_MAP.md","docs/contracts/OPENAPI_VISIBILITY_MATRIX.md","docs/security/AUTHENTICATED_PRINCIPAL_MAPPING.md","frontend/src/api/openapi.json","frontend/src/api/schema.ts","scripts/ci/ci_risk_profile.py","tests/AGENTS.md","tests/edges/test_account_auth_edges.py","tests/security/_api_authz_contracts.py","tests/test_account_auth.py","tests/test_ci_risk_profile.py","tests/test_ci_workflow_pr_size_governance_contract.py","tests/test_db_model_registry.py","tests/test_legacy_bmi_shims.py","tests/test_openapi_namespace_guards.py","tests/test_pgvector_compat.py","tests/test_postgres_orm_alembic_drift_reconciliation.py"],"diff_summary":{"additions":3999,"changed_lines":4070,"deletions":71,"files":28},"fixed_mapping_errors":[],"omitted_surfaces":["GitHub posting","PR thread resolution","merge readiness claims"],"pr_metadata_available":true,"scoped_agents_md":["AGENTS.md","alembic/AGENTS.md","app/AGENTS.md","core/AGENTS.md","frontend/AGENTS.md","scripts/AGENTS.md","tests/AGENTS.md"]},"warnings":[]},"report_sha256":"sha256:0c8108a1f0afa7d1f7fa6b18a81768449c590e62417198e8c48bb9895523c8cc","review_claim":"none","review_tool":"pulseplate-pr-review","schema_version":"pulseplate.self-review-advisory/v1","status":"advisory_report_attached"}}
<!-- PULSEPLATE_PR_REVIEW_SEAL_V1_END -->
