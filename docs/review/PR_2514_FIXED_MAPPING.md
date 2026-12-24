# PR 2514 — Review Governance

Review-Seal-Version: v1

## Lane Start Provenance
Packet: `artifacts/orchestration/task_packets/1346dfba06cb.json`

## Experiment Runner Evidence
Artifact: `artifacts/orchestration/experiments/results/oracle_attachments/3327c8fbab91cda4470ba567a1d9ea41e1f9bc0a8351e6e69224e12fb3ce1a6a/result.json`

## Discussion Thread Pass
- [x] Discussion-thread pass completed
- [x] Fixed in commit mapping completed

## Fixed in Commit Mapping

Disposition: FIXED
Commit: 00a85085d1a11dca4846c60a78c30d697d4b9908
Evidence: AGENTS.md:1180 distinguishes middleware implementation from bootstrap registration.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#discussion_r4970792262 -> 00a85085d1a11dca4846c60a78c30d697d4b9908

Disposition: FIXED
Commit: 00a85085d1a11dca4846c60a78c30d697d4b9908
Evidence: tests/test_application_ownership.py:2417 exercises unrelated mentions before a real loader in a large module.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#discussion_r4970792278 -> 00a85085d1a11dca4846c60a78c30d697d4b9908

Disposition: FIXED
Commit: 00a85085d1a11dca4846c60a78c30d697d4b9908
Evidence: tests/test_application_ownership.py:2447 covers conditional aliases with a reachable loader.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#discussion_r4970792288 -> 00a85085d1a11dca4846c60a78c30d697d4b9908

Disposition: FIXED
Commit: 00a85085d1a11dca4846c60a78c30d697d4b9908
Evidence: tests/test_application_ownership.py:2447 covers relative calls with the retired package.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#discussion_r4970792300 -> 00a85085d1a11dca4846c60a78c30d697d4b9908

Disposition: FIXED
Commit: 00a85085d1a11dca4846c60a78c30d697d4b9908
Evidence: tests/test_application_ownership.py:2268 starts missing-root mutations from an independently validated repository.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#discussion_r4970792309 -> 00a85085d1a11dca4846c60a78c30d697d4b9908

Disposition: FIXED
Commit: 24f3b4f0c35f6aa9ef356e8915a6b74861a8a0d8
Evidence: tests/test_application_ownership.py:2519 distinguishes plain interpolation from conversions and format specifications.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#discussion_r4971634791 -> 24f3b4f0c35f6aa9ef356e8915a6b74861a8a0d8

Disposition: FIXED
Commit: 24f3b4f0c35f6aa9ef356e8915a6b74861a8a0d8
Evidence: tests/test_application_ownership.py:2519 exercises literal positional and keyword unpacking.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#discussion_r4971634796 -> 24f3b4f0c35f6aa9ef356e8915a6b74861a8a0d8

Disposition: FIXED
Commit: 24f3b4f0c35f6aa9ef356e8915a6b74861a8a0d8
Evidence: tests/test_application_ownership.py:2519 checks builtin levels zero and one and positional level arguments.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#discussion_r4971634804 -> 24f3b4f0c35f6aa9ef356e8915a6b74861a8a0d8

Disposition: FIXED
Commit: 24f3b4f0c35f6aa9ef356e8915a6b74861a8a0d8
Evidence: tests/test_application_ownership.py:2519 checks correlated safe and retired targets across conditional bindings.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#discussion_r4971634811 -> 24f3b4f0c35f6aa9ef356e8915a6b74861a8a0d8

Disposition: FIXED
Commit: 24f3b4f0c35f6aa9ef356e8915a6b74861a8a0d8
Evidence: tests/test_application_ownership.py:2535 keeps path text out of CLI diagnostic selection.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#discussion_r4971634817 -> 24f3b4f0c35f6aa9ef356e8915a6b74861a8a0d8

Disposition: FIXED
Commit: ca040fd46e4d10f6f0dde4fbbc08c2ea14b693f6
Evidence: tests/test_application_ownership.py:2544 checks shared literal argument binding in independent owner checks.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#discussion_r4972244107 -> ca040fd46e4d10f6f0dde4fbbc08c2ea14b693f6

Disposition: FIXED
Commit: ca040fd46e4d10f6f0dde4fbbc08c2ea14b693f6
Evidence: tests/test_application_ownership.py:2580 checks earlier and later argument writes in evaluation order.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#discussion_r4972244118 -> ca040fd46e4d10f6f0dde4fbbc08c2ea14b693f6

Disposition: FIXED
Commit: ca040fd46e4d10f6f0dde4fbbc08c2ea14b693f6
Evidence: tests/test_application_ownership.py:2599 distinguishes genuine globals from a shadowed function.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#discussion_r4972244123 -> ca040fd46e4d10f6f0dde4fbbc08c2ea14b693f6

Disposition: FIXED
Commit: ca040fd46e4d10f6f0dde4fbbc08c2ea14b693f6
Evidence: tests/test_application_ownership.py:2610 rejects correlation across an import that rebinds the flag.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#discussion_r4972244128 -> ca040fd46e4d10f6f0dde4fbbc08c2ea14b693f6

Disposition: FIXED
Commit: ca040fd46e4d10f6f0dde4fbbc08c2ea14b693f6
Evidence: tests/test_application_ownership.py:2571 verifies a parse failure does not assert API-key ownership failure.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#discussion_r4972244134 -> ca040fd46e4d10f6f0dde4fbbc08c2ea14b693f6

Disposition: FIXED
Commit: 9bf8ad9a0cca0d28def3aae6ce78aa4a07538f18
Evidence: tests/test_application_ownership.py:2544 covers named expression arguments in independent lookups.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#discussion_r4972838626 -> 9bf8ad9a0cca0d28def3aae6ce78aa4a07538f18

Disposition: FIXED
Commit: 9bf8ad9a0cca0d28def3aae6ce78aa4a07538f18
Evidence: tests/test_python_import_semantics.py:240 compares argument writes and reads with the isolated interpreter.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#discussion_r4972838633 -> 9bf8ad9a0cca0d28def3aae6ce78aa4a07538f18

Disposition: FIXED
Commit: 9bf8ad9a0cca0d28def3aae6ce78aa4a07538f18
Evidence: tests/test_application_ownership.py:2412 and tests/test_python_import_semantics.py:290 accept unrelated calls despite repeated flag assignments.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#discussion_r4972838639 -> 9bf8ad9a0cca0d28def3aae6ce78aa4a07538f18

Disposition: FIXED
Commit: 9bf8ad9a0cca0d28def3aae6ce78aa4a07538f18
Evidence: tests/test_python_import_semantics.py:290 covers shadowed function parameters as unresolved.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#discussion_r4972838645 -> 9bf8ad9a0cca0d28def3aae6ce78aa4a07538f18

Disposition: FIXED
Commit: 07e1ce8b6a630ab657a1d905b9c5f797ee342172
Evidence: tests/test_python_import_semantics.py:247 preserves side effects of overwritten dictionary values.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#discussion_r4975525080 -> 07e1ce8b6a630ab657a1d905b9c5f797ee342172

Disposition: FIXED
Commit: 20e604868f078d8c17799af0683a9c10d24cba2a
Evidence: tests/test_app_public_surface.py:120 checks inherited production and staging commands separately from development. All three image probes returned HTTP 200.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#discussion_r5002456393 -> 20e604868f078d8c17799af0683a9c10d24cba2a

Disposition: FIXED
Commit: 20e604868f078d8c17799af0683a9c10d24cba2a
Evidence: tests/test_python_import_semantics.py:143 and :153 annotate the child audit hook and finder.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#discussion_r5002456432 -> 20e604868f078d8c17799af0683a9c10d24cba2a

Disposition: FIXED
Commit: 21a555d4b59ec4fd6c0c2cc542542b76efe4cac8
Evidence: docs/architecture/LEGACY_COMPATIBILITY_SEAM.md:526 and :574 correct spacing and the PR mention. markdownlint-cli2 reported zero issues.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#discussion_r5043155333 -> 21a555d4b59ec4fd6c0c2cc542542b76efe4cac8

Disposition: FIXED
Commit: 21a555d4b59ec4fd6c0c2cc542542b76efe4cac8
Evidence: tests/test_python_import_semantics.py:273 checks explicit package dictionaries against CPython, including nested and level-zero controls.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#discussion_r5043155339 -> 21a555d4b59ec4fd6c0c2cc542542b76efe4cac8

Disposition: FIXED
Commit: 21a555d4b59ec4fd6c0c2cc542542b76efe4cac8
Evidence: tests/test_python_import_semantics.py:279 keeps unresolved targets and relative packages visible to known loaders.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#discussion_r5043155348 -> 21a555d4b59ec4fd6c0c2cc542542b76efe4cac8

Disposition: FIXED
Commit: 24236c85600461a6b6eb31eda1d8d7bfe1eab26f
Evidence: tests/test_python_import_semantics.py:261 checks condition writes before arm selection and later arguments.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#discussion_r5043820024 -> 24236c85600461a6b6eb31eda1d8d7bfe1eab26f

Disposition: FIXED
Commit: 24236c85600461a6b6eb31eda1d8d7bfe1eab26f
Evidence: tests/test_python_import_semantics.py:268 checks unknown levels with potentially retired absolute or relative targets and a safe control.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#discussion_r5043820032 -> 24236c85600461a6b6eb31eda1d8d7bfe1eab26f

Disposition: FIXED
Commit: 2a79495f258ca6c85236762e1ebaafdcc4743bba
Evidence: tests/test_python_import_semantics.py:219 checks ambiguous roots across addition, interpolation and literal joins.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#discussion_r5044982641 -> 2a79495f258ca6c85236762e1ebaafdcc4743bba

Disposition: FIXED
Commit: d3b63cb2fac3820e73e5179aa6c182e772081482
Evidence: tests/test_python_import_semantics.py:214 verifies empty and singleton joins with an unresolved separator against CPython.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#discussion_r5045730885 -> d3b63cb2fac3820e73e5179aa6c182e772081482

Disposition: FIXED
Commit: 00a85085d1a11dca4846c60a78c30d697d4b9908
Evidence: AGENTS.md:1180 and tests/test_application_ownership.py:2268, :2417 and :2447 cover registration, fixture validity, analysis limits and loader scope.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#pullrequestreview-6402213269 -> 00a85085d1a11dca4846c60a78c30d697d4b9908

Disposition: FIXED
Commit: 24f3b4f0c35f6aa9ef356e8915a6b74861a8a0d8
Evidence: tests/test_application_ownership.py:2519–2535 cover argument binding, formatting, levels, conditional branches and CLI diagnostics.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#pullrequestreview-6403187276 -> 24f3b4f0c35f6aa9ef356e8915a6b74861a8a0d8

Disposition: FIXED
Commit: 81f7a5a1cb450aba6871ccd1637637f4e52982bd
Evidence: tests/test_application_ownership.py:2716 adds the requested allowed controls alongside the earlier binding and diagnostic regressions at :2544–2623.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#pullrequestreview-6403927207 -> 81f7a5a1cb450aba6871ccd1637637f4e52982bd

Disposition: FIXED
Commit: 81f7a5a1cb450aba6871ccd1637637f4e52982bd
Evidence: tests/test_application_ownership.py:2736 verifies current and saved loader identities after reassignment. Earlier inline fixes cover expression order, ordinary calls and shadowing.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#pullrequestreview-6404637646 -> 81f7a5a1cb450aba6871ccd1637637f4e52982bd

Disposition: FIXED
Commit: 07e1ce8b6a630ab657a1d905b9c5f797ee342172
Evidence: tests/test_python_import_semantics.py:247 verifies both outcomes of overwritten keyword evaluation.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#pullrequestreview-6407982331 -> 07e1ce8b6a630ab657a1d905b9c5f797ee342172

Disposition: FIXED
Commit: 20e604868f078d8c17799af0683a9c10d24cba2a
Evidence: tests/test_app_public_surface.py:120 and tests/test_python_import_semantics.py:143–178 address the entrypoint and type annotations. The isolated lookup question is separately dispositioned.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#pullrequestreview-6441822236 -> 20e604868f078d8c17799af0683a9c10d24cba2a

Disposition: FIXED
Commit: 21a555d4b59ec4fd6c0c2cc542542b76efe4cac8
Evidence: docs/architecture/LEGACY_COMPATIBILITY_SEAM.md:526 and tests/test_python_import_semantics.py:273–284 cover the markdown and both import corrections.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#pullrequestreview-6492333146 -> 21a555d4b59ec4fd6c0c2cc542542b76efe4cac8

Disposition: FIXED
Commit: 24236c85600461a6b6eb31eda1d8d7bfe1eab26f
Evidence: tests/test_python_import_semantics.py:261–272 cover condition writes and unresolved import levels.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#pullrequestreview-6493180334 -> 24236c85600461a6b6eb31eda1d8d7bfe1eab26f

Disposition: FIXED
Commit: 2a79495f258ca6c85236762e1ebaafdcc4743bba
Evidence: tests/test_python_import_semantics.py:219 verifies uncertainty survives every supported string composition.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#pullrequestreview-6494646919 -> 2a79495f258ca6c85236762e1ebaafdcc4743bba

Disposition: FIXED
Commit: d3b63cb2fac3820e73e5179aa6c182e772081482
Evidence: tests/test_python_import_semantics.py:214 checks noncontributing separators in all four empty and singleton forms.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#pullrequestreview-6495607399 -> d3b63cb2fac3820e73e5179aa6c182e772081482

Disposition: NOT-A-BUG
Evidence: tests/AGENTS.md:754, tests/test_repo_policy_guards.py:366 and tests/test_python_import_semantics.py:149–178 verify the boundary. Both child cache assertions and the repository hygiene guard passed.
Reason: The approved PS1–PS6 reference observes a name lookup in an isolated CPython child. The finder rejects every probe root before execution. It neither loads modules by file nor changes the parent module table or search path. No allowlist entry is needed.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2514#discussion_r5002456413

## Review Material Seal
<!-- PULSEPLATE_PR_REVIEW_SEAL_V1_BEGIN -->
<!-- pragma: allowlist nextline secret -->
{"authority":"human_asserted_content_receipt","code_review":{"blocking":false,"material_digest":"sha256:0b5f077c87876fe2faad37872b7d3080619184dba68640298f5b43b211ab79e9","material_head_sha":"81f7a5a1cb450aba6871ccd1637637f4e52982bd","output_required":false,"review_claim":"none"},"codex_security":{"base_revision":"c448ad0a9e89d2b2a0bcec98b3afab0d5a0e0d21","blocking":false,"head_revision":"81f7a5a1cb450aba6871ccd1637637f4e52982bd","material_digest":"sha256:0b5f077c87876fe2faad37872b7d3080619184dba68640298f5b43b211ab79e9","no_findings_claim":false,"output_required":false,"scan_claim":"none"},"material":{"base_ref_oid":"c448ad0a9e89d2b2a0bcec98b3afab0d5a0e0d21","digest":"sha256:0b5f077c87876fe2faad37872b7d3080619184dba68640298f5b43b211ab79e9","material_head_sha":"81f7a5a1cb450aba6871ccd1637637f4e52982bd","merge_base_sha":"c448ad0a9e89d2b2a0bcec98b3afab0d5a0e0d21","policy_version":"pulseplate.material-classification/v1"},"pr_number":2514,"repository":"Katsiarynakavaleuskaya/PulsePlate","schema_version":"pulseplate.pr-review-seal/v1","self_review":{"actionable_findings_count":0,"authority":"repo_native_pulseplate_pr_review_advisory","blocking":false,"findings_count":1,"material_digest":"sha256:0b5f077c87876fe2faad37872b7d3080619184dba68640298f5b43b211ab79e9","material_head_sha":"81f7a5a1cb450aba6871ccd1637637f4e52982bd","report_payload":{"actionable_findings_count":0,"base_ref_oid":"c448ad0a9e89d2b2a0bcec98b3afab0d5a0e0d21","calibration":{"case_labels":["review-source-degraded","large-diff-risk"],"false_positive_controls":["clean context must produce zero findings","benign fixed-mapping presence must not become a governance finding","warnings and governance uncertainty remain actionable findings, not diagnostic notes","review-source degradation is status/warning only unless an explicit blocking source finding exists","large diff risk is review-planning evidence, not a merge-readiness claim"],"posting_eligible":false,"posting_gate":"GitHub posting remains out of scope until a dedicated calibrated posting PR.","rubric_version":"pr4-2026-04-28"},"coordinator_packet":{"path":"artifacts/orchestration/task_packets/1346dfba06cb.json","role_order":["agent-coordinator","architecture-specialist","security-auditor","qa-engineer-agent","bug-hunter","data-scientist-agent"],"task_packet_id":"1346dfba06cb"},"decision_log":["This report is advisory and side-effect free.","This report does not post GitHub comments, resolve review threads, merge PRs, or claim merge readiness.","External CodeRabbit, Sourcery, and Cubic statuses remain separate PR governance signals."],"deferred_followups":[],"findings":[{"category":"tests","diagnostic_code":"large_diff_review_risk","disposition_candidate":"NOT-A-BUG","evidence":"Diff contains 37669 changed lines, above review-risk threshold 800.","file":"docs/roadmap/BACKLOG_LEDGER.md","gate_to_run":"make validate-changed","line":null,"role_agent":"bug-hunter","severity":"note","suggested_fix":"Confirm PR split rationale and targeted deterministic gates before opening review."}],"findings_count":1,"gate_plan":["python3 scripts/orchestration/check_preflight.py","python3 scripts/orchestration/check_agent_consistency.py","python3 -m pytest tests/test_pr_review_report.py tests/test_pr_review_context.py -q","Add and fill docs/review/PR_<N>_FIXED_MAPPING.md before merge-ready loop","make test-fast","make validate-changed"],"generated_at_utc":"2026-12-24T19:54:13Z","material_digest":"sha256:0b5f077c87876fe2faad37872b7d3080619184dba68640298f5b43b211ab79e9","material_head_sha":"81f7a5a1cb450aba6871ccd1637637f4e52982bd","merge_base_sha":"c448ad0a9e89d2b2a0bcec98b3afab0d5a0e0d21","mode":"dry-run-report","review_source_status":[{"blocking":false,"evidence":"gh api repos/<repo>/pulls/<pr>","fallback_required":false,"reason":"","source":"github_pr_metadata","source_degraded":false,"status":"available"},{"blocking":false,"evidence":"c448ad0a9e89d2b2a0bcec98b3afab0d5a0e0d21..81f7a5a1cb450aba6871ccd1637637f4e52982bd","fallback_required":false,"reason":"","source":"git_diff","source_degraded":false,"status":"available"},{"blocking":false,"evidence":"docs/review/PR_2514_FIXED_MAPPING.md","fallback_required":true,"reason":"Fixed-mapping artifact unavailable","source":"fixed_mapping_artifact","source_degraded":true,"status":"unavailable"}],"role_review":[{"role_agent":"agent-coordinator","summary":"agent-coordinator has no deterministic findings from the supplied context."},{"role_agent":"architecture-specialist","summary":"architecture-specialist has no deterministic findings from the supplied context."},{"role_agent":"security-auditor","summary":"security-auditor has no deterministic findings from the supplied context."},{"role_agent":"qa-engineer-agent","summary":"qa-engineer-agent has no deterministic findings from the supplied context."},{"role_agent":"bug-hunter","summary":"bug-hunter flagged 1 advisory finding(s) for human review."},{"role_agent":"data-scientist-agent","summary":"data-scientist-agent has no scoring calibration changes in this dry-run report."}],"schema_version":"2.0.0","scope_reviewed":{"changed_files":[".dockerignore",".github/workflows/ci.yml",".secrets.baseline","AGENTS.md","Dockerfile","RUNBOOK_AGENT.md","app/AGENTS.md","app/main.py","docs/architecture/LEGACY_COMPATIBILITY_SEAM.md","docs/contracts/API_CANONICAL_MAP.md","docs/roadmap/BACKLOG_LEDGER.md","legacy_app.py","scripts/AGENTS.md","scripts/ci/check_application_ownership.py","scripts/ci/check_artifact_reader_contracts.py","scripts/ci/check_httpx_testclient_compat.py","scripts/ci/check_legacy_growth_guard.py","tests/AGENTS.md","tests/edges/test_pro_targets_gaps_diff_coverage.py","tests/helpers/module_resolve.py","tests/test_admin_scheduler_access.py","tests/test_api_key_dependency_ownership.py","tests/test_app_basic_combined.py","tests/test_app_missing_lines_extra.py","tests/test_app_public_surface.py","tests/test_application_instance_ownership.py","tests/test_application_metadata.py","tests/test_application_ownership.py","tests/test_artifact_validation_boundary.py","tests/test_bmi_compat_router.py","tests/test_canonical_application_lifespan.py","tests/test_ci_workflow_pr_size_governance_contract.py","tests/test_coaching_markov_orchestration_adapter.py","tests/test_env_guards.py","tests/test_experiment_bootstrap.py","tests/test_final_coverage_97_boost.py","tests/test_health_db.py","tests/test_httpx_testclient_compat_guard.py","tests/test_insight_ownership.py","tests/test_legacy_app_diff_coverage.py","tests/test_legacy_bmi_shims.py","tests/test_legacy_export_aliases.py","tests/test_legacy_growth_guard.py","tests/test_legacy_runtime_env_canonicalization.py","tests/test_legacy_weekly_menu_builder_access.py","tests/test_legacy_weekly_plan_alias_api.py","tests/test_missing_coverage.py","tests/test_module_purge.py","tests/test_module_purge_runtime_resolve_guard.py","tests/test_no_legacy_bmi_helpers_request_path.py","tests/test_premium_bmr_api.py","tests/test_production_runtime_invariants.py","tests/test_python_import_semantics.py","tests/test_repo_policy_guards.py","tests/test_semantic_cache_bounded_insight_experiment_contract.py","tests/test_targeted_coverage_boost.py"],"diff_summary":{"additions":12470,"changed_lines":37669,"deletions":25199,"files":56},"fixed_mapping_errors":[],"omitted_surfaces":["GitHub posting","PR thread resolution","merge readiness claims"],"pr_metadata_available":true,"scoped_agents_md":["AGENTS.md","app/AGENTS.md","scripts/AGENTS.md","tests/AGENTS.md"]},"warnings":[]},"report_sha256":"sha256:d69fafe938f1d9f3c162e4f4e366b2363dfa41878be8f972018d3bc5106270a6","review_claim":"none","review_tool":"pulseplate-pr-review","schema_version":"pulseplate.self-review-advisory/v1","status":"advisory_report_attached"}}
<!-- PULSEPLATE_PR_REVIEW_SEAL_V1_END -->
