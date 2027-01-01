# PR 2518 — Review Governance

Review-Seal-Version: v1

## Lane Start Provenance
Packet: `artifacts/orchestration/task_packets/5dc104412785.json`

## Experiment Runner Evidence
Artifact: `artifacts/orchestration/experiments/results/oracle_attachments/a4895fa9dc218d0a81c676852554ceb9e70c889c11f3121966b4dad026004305/result.json`

## Discussion Thread Pass
- [x] Discussion-thread pass completed
- [x] Fixed in commit mapping completed

## Fixed in Commit Mapping

Disposition: FIXED
Commit: 0c55233cd2b74e503343b129a59aef27081c3f68
Evidence: app/security/account_session.py:61 requires ACCOUNT_LEGACY_WORKERS_DRAINED before issuance. tests/edges/test_account_auth_edges.py:613 verifies the default denial.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2518#discussion_r4988228531 -> 0c55233cd2b74e503343b129a59aef27081c3f68

Disposition: FIXED
Commit: 0c55233cd2b74e503343b129a59aef27081c3f68
Evidence: app/routers/account.py:104 decodes the exchange with the duplicate-key guard from app/services/apple_sign_in.py:65 before consuming a challenge. tests/edges/test_account_auth_edges.py:707 covers ambiguous bodies.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2518#discussion_r4988228539 -> 0c55233cd2b74e503343b129a59aef27081c3f68

Disposition: FIXED
Commit: 0c55233cd2b74e503343b129a59aef27081c3f68
Evidence: app/services/apple_sign_in.py:158 distinguishes provider configuration failure from invalid authorization codes. tests/edges/test_account_auth_edges.py:390 covers provider failures.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2518#discussion_r4988228545 -> 0c55233cd2b74e503343b129a59aef27081c3f68

Disposition: FIXED
Commit: 0c55233cd2b74e503343b129a59aef27081c3f68
Evidence: app/security/account_session.py:139 serializes first login before the SQLite lookup. tests/edges/test_account_auth_edges.py:805 exercises racing clients.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2518#discussion_r4988228551 -> 0c55233cd2b74e503343b129a59aef27081c3f68

Disposition: FIXED
Commit: 0c55233cd2b74e503343b129a59aef27081c3f68
Evidence: app/middleware/request_telemetry.py:332 suppresses account capture. tests/edges/test_account_auth_edges.py:729 verifies that credential previews and vault artifacts are absent.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2518#discussion_r4988230974 -> 0c55233cd2b74e503343b129a59aef27081c3f68

Disposition: FIXED
Commit: 0c55233cd2b74e503343b129a59aef27081c3f68
Evidence: app/services/apple_sign_in.py:158 classifies invalid_client as service failure. tests/edges/test_account_auth_edges.py:390 checks safe errors.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2518#discussion_r4988239654 -> 0c55233cd2b74e503343b129a59aef27081c3f68

Disposition: FIXED
Commit: 0c55233cd2b74e503343b129a59aef27081c3f68
Evidence: The checked and string_field response helpers at tests/test_account_auth.py:147 in the correcting commit use explicit types. Current tests/edges/test_account_auth_edges.py:161 checks values at the boundary.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2518#discussion_r4988239660 -> 0c55233cd2b74e503343b129a59aef27081c3f68

Disposition: FIXED
Commit: 0c55233cd2b74e503343b129a59aef27081c3f68
Evidence: tests/test_account_auth.py:179 guarantees engine disposal in a nested finally even on a cleanup failure. The migrated PostgreSQL non-owner test passed.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2518#discussion_r4988239662 -> 0c55233cd2b74e503343b129a59aef27081c3f68

Disposition: FIXED
Commit: 0c55233cd2b74e503343b129a59aef27081c3f68
Evidence: app/services/apple_sign_in.py:185 caches public keys and coalesces refreshes with a cooldown. tests/edges/test_account_auth_edges.py:886 and :937 cover rotation, the request budget and concurrent callers.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2518#discussion_r4988253906 -> 0c55233cd2b74e503343b129a59aef27081c3f68

Disposition: FIXED
Commit: 98fc48007a1a8677a290fed674fd2b3a44d22c78
Evidence: tests/test_account_auth.py:619 and :935 in the correcting commit use NullPool for both standalone SQLite engines. Current concurrency coverage is in tests/edges/test_account_auth_edges.py:805.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2518#discussion_r4988459465 -> 98fc48007a1a8677a290fed674fd2b3a44d22c78

Disposition: FIXED
Commit: 98fc48007a1a8677a290fed674fd2b3a44d22c78
Evidence: tests/edges/test_account_auth_edges.py:904 signs with the actual challenge nonce and verifies a positive control for the matching key.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2518#discussion_r4988459469 -> 98fc48007a1a8677a290fed674fd2b3a44d22c78

Disposition: FIXED
Commit: 1e086311c13c305c36149147aa28351d8295dd3d
Evidence: tests/edges/test_account_auth_edges.py:190 checks log output for the bare session credential independently of the Bearer prefix.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2518#discussion_r4988796266 -> 1e086311c13c305c36149147aa28351d8295dd3d

Disposition: FIXED
Commit: 1e086311c13c305c36149147aa28351d8295dd3d
Evidence: tests/edges/test_account_auth_edges.py:707 duplicates each field of a valid exchange document in turn and verifies the original still succeeds.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2518#discussion_r4988796273 -> 1e086311c13c305c36149147aa28351d8295dd3d

Disposition: FIXED
Commit: 1e086311c13c305c36149147aa28351d8295dd3d
Evidence: tests/edges/test_account_auth_edges.py:937 places both refresh callers in one timed TaskGroup and checks their terminal results.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2518#discussion_r4988796281 -> 1e086311c13c305c36149147aa28351d8295dd3d

Disposition: FIXED
Commit: 0c55233cd2b74e503343b129a59aef27081c3f68
Evidence: app/security/account_session.py:61 and :139 guard legacy worker drain and concurrent login. app/routers/account.py:104 rejects duplicates. app/services/apple_sign_in.py:158 distinguishes a configuration error.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2518#pullrequestreview-6424108908 -> 0c55233cd2b74e503343b129a59aef27081c3f68

Disposition: FIXED
Commit: 0c55233cd2b74e503343b129a59aef27081c3f68
Evidence: app/middleware/request_telemetry.py:332 and tests/edges/test_account_auth_edges.py:729 exclude Apple exchange credentials from telemetry.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2518#pullrequestreview-6424111802 -> 0c55233cd2b74e503343b129a59aef27081c3f68

Disposition: FIXED
Commit: 0c55233cd2b74e503343b129a59aef27081c3f68
Evidence: app/services/apple_sign_in.py:158 separates provider configuration failures. tests/edges/test_account_auth_edges.py:161 checks typed responses. tests/test_account_auth.py:179 guarantees engine disposal.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2518#pullrequestreview-6424121301 -> 0c55233cd2b74e503343b129a59aef27081c3f68

Disposition: FIXED
Commit: 0c55233cd2b74e503343b129a59aef27081c3f68
Evidence: app/services/apple_sign_in.py:185 bounds JWKS retrieval. tests/edges/test_account_auth_edges.py:886 and :937 exercise throttling and coalescing.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2518#pullrequestreview-6424136538 -> 0c55233cd2b74e503343b129a59aef27081c3f68

Disposition: FIXED
Commit: 98fc48007a1a8677a290fed674fd2b3a44d22c78
Evidence: tests/test_account_auth.py:619, :935 and :1029 in the correcting commit isolate SQLite connections and keep a valid nonce for the unknown-key case.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2518#pullrequestreview-6424380925 -> 98fc48007a1a8677a290fed674fd2b3a44d22c78

Disposition: FIXED
Commit: 1e086311c13c305c36149147aa28351d8295dd3d
Evidence: tests/edges/test_account_auth_edges.py:190, :707 and :937 check raw-token log exclusion, isolate malformed bodies and bound both concurrent refresh calls.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2518#pullrequestreview-6424862517 -> 1e086311c13c305c36149147aa28351d8295dd3d

## Review Material Seal
<!-- PULSEPLATE_PR_REVIEW_SEAL_V1_BEGIN -->
<!-- pragma: allowlist nextline secret -->
{"authority":"human_asserted_content_receipt","code_review":{"blocking":false,"material_digest":"sha256:2279e3768ba9845dabfa45e4c167b7c1bf8507595230675685444f2a584d633e","material_head_sha":"6bb62b3710f81e6e49671c8ef1d173951c0dcec1","output_required":false,"review_claim":"none"},"codex_security":{"base_revision":"f359f8e0a5f964af92287e8a0f6002875a45bfe5","blocking":false,"head_revision":"6bb62b3710f81e6e49671c8ef1d173951c0dcec1","material_digest":"sha256:2279e3768ba9845dabfa45e4c167b7c1bf8507595230675685444f2a584d633e","no_findings_claim":false,"output_required":false,"scan_claim":"none"},"material":{"base_ref_oid":"f359f8e0a5f964af92287e8a0f6002875a45bfe5","digest":"sha256:2279e3768ba9845dabfa45e4c167b7c1bf8507595230675685444f2a584d633e","material_head_sha":"6bb62b3710f81e6e49671c8ef1d173951c0dcec1","merge_base_sha":"f359f8e0a5f964af92287e8a0f6002875a45bfe5","policy_version":"pulseplate.material-classification/v1"},"pr_number":2518,"repository":"Katsiarynakavaleuskaya/PulsePlate","schema_version":"pulseplate.pr-review-seal/v1","self_review":{"actionable_findings_count":0,"authority":"repo_native_pulseplate_pr_review_advisory","blocking":false,"findings_count":1,"material_digest":"sha256:2279e3768ba9845dabfa45e4c167b7c1bf8507595230675685444f2a584d633e","material_head_sha":"6bb62b3710f81e6e49671c8ef1d173951c0dcec1","report_payload":{"actionable_findings_count":0,"base_ref_oid":"f359f8e0a5f964af92287e8a0f6002875a45bfe5","calibration":{"case_labels":["review-source-degraded","large-diff-risk"],"false_positive_controls":["clean context must produce zero findings","benign fixed-mapping presence must not become a governance finding","warnings and governance uncertainty remain actionable findings, not diagnostic notes","review-source degradation is status/warning only unless an explicit blocking source finding exists","large diff risk is review-planning evidence, not a merge-readiness claim"],"posting_eligible":false,"posting_gate":"GitHub posting remains out of scope until a dedicated calibrated posting PR.","rubric_version":"pr4-2026-04-28"},"coordinator_packet":{"path":"artifacts/orchestration/task_packets/5dc104412785.json","role_order":["agent-coordinator","architecture-specialist","security-auditor","qa-engineer-agent","bug-hunter","data-scientist-agent"],"task_packet_id":"5dc104412785"},"decision_log":["This report is advisory and side-effect free.","This report does not post GitHub comments, resolve review threads, merge PRs, or claim merge readiness.","External CodeRabbit, Sourcery, and Cubic statuses remain separate PR governance signals."],"deferred_followups":[],"findings":[{"category":"tests","diagnostic_code":"large_diff_review_risk","disposition_candidate":"NOT-A-BUG","evidence":"Diff contains 3050 changed lines, above review-risk threshold 800.","file":"docs/roadmap/BACKLOG_LEDGER.md","gate_to_run":"make validate-changed","line":null,"role_agent":"bug-hunter","severity":"note","suggested_fix":"Confirm PR split rationale and targeted deterministic gates before opening review."}],"findings_count":1,"gate_plan":["python3 scripts/orchestration/check_preflight.py","python3 scripts/orchestration/check_agent_consistency.py","python3 -m pytest tests/test_pr_review_report.py tests/test_pr_review_context.py -q","Add and fill docs/review/PR_<N>_FIXED_MAPPING.md before merge-ready loop","make test-fast","make validate-changed"],"generated_at_utc":"2026-12-30T07:02:59Z","material_digest":"sha256:2279e3768ba9845dabfa45e4c167b7c1bf8507595230675685444f2a584d633e","material_head_sha":"6bb62b3710f81e6e49671c8ef1d173951c0dcec1","merge_base_sha":"f359f8e0a5f964af92287e8a0f6002875a45bfe5","mode":"dry-run-report","review_source_status":[{"blocking":false,"evidence":"gh api repos/<repo>/pulls/<pr>","fallback_required":false,"reason":"","source":"github_pr_metadata","source_degraded":false,"status":"available"},{"blocking":false,"evidence":"f359f8e0a5f964af92287e8a0f6002875a45bfe5..6bb62b3710f81e6e49671c8ef1d173951c0dcec1","fallback_required":false,"reason":"","source":"git_diff","source_degraded":false,"status":"available"},{"blocking":false,"evidence":"docs/review/PR_2518_FIXED_MAPPING.md","fallback_required":true,"reason":"Fixed-mapping artifact unavailable","source":"fixed_mapping_artifact","source_degraded":true,"status":"unavailable"}],"role_review":[{"role_agent":"agent-coordinator","summary":"agent-coordinator has no deterministic findings from the supplied context."},{"role_agent":"architecture-specialist","summary":"architecture-specialist has no deterministic findings from the supplied context."},{"role_agent":"security-auditor","summary":"security-auditor has no deterministic findings from the supplied context."},{"role_agent":"qa-engineer-agent","summary":"qa-engineer-agent has no deterministic findings from the supplied context."},{"role_agent":"bug-hunter","summary":"bug-hunter flagged 1 advisory finding(s) for human review."},{"role_agent":"data-scientist-agent","summary":"data-scientist-agent has no scoring calibration changes in this dry-run report."}],"schema_version":"2.0.0","scope_reviewed":{"changed_files":[".secrets.baseline","alembic/versions/202612190001_account_auth.py","app/AGENTS.md","app/bootstrap/openapi.py","app/main.py","app/middleware/request_telemetry.py","app/routers/account.py","app/routers/users.py","app/schemas/account.py","app/security/account_session.py","app/services/apple_sign_in.py","core/compliance/dsar_service.py","core/db.py","core/models.py","docs/contracts/API_CANONICAL_MAP.md","docs/contracts/OPENAPI_VISIBILITY_MATRIX.md","docs/roadmap/BACKLOG_LEDGER.md","docs/security/AUTHENTICATED_PRINCIPAL_MAPPING.md","frontend/src/api/openapi.json","frontend/src/api/schema.ts","tests/edges/test_account_auth_edges.py","tests/security/_api_authz_contracts.py","tests/test_account_auth.py","tests/test_compliance_control_plane.py","tests/test_db_model_registry.py","tests/test_legacy_bmi_shims.py","tests/test_openapi_namespace_guards.py","tests/test_pgvector_compat.py","tests/test_users_router.py"],"diff_summary":{"additions":3005,"changed_lines":3050,"deletions":45,"files":29},"fixed_mapping_errors":[],"omitted_surfaces":["GitHub posting","PR thread resolution","merge readiness claims"],"pr_metadata_available":true,"scoped_agents_md":["AGENTS.md","alembic/AGENTS.md","app/AGENTS.md","core/AGENTS.md","frontend/AGENTS.md","tests/AGENTS.md"]},"warnings":[]},"report_sha256":"sha256:6b477fc0dbb98e395fdbe3f12c03af5db119ab947351235348fedea84704275c","review_claim":"none","review_tool":"pulseplate-pr-review","schema_version":"pulseplate.self-review-advisory/v1","status":"advisory_report_attached"}}
<!-- PULSEPLATE_PR_REVIEW_SEAL_V1_END -->
