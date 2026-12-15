# PR 2513 — Review Governance

Review-Seal-Version: v1

## Lane Start Provenance
Packet: `artifacts/orchestration/task_packets/509d20bffffe.json`

## Experiment Runner Evidence
Artifact: `artifacts/orchestration/experiments/results/oracle_attachments/ba063fc4424350c4c23b3051a841e93091fdd8cde36424271586d7d907078a10/result.json`

## Discussion Thread Pass
- [x] Discussion-thread pass completed
- [x] Fixed in commit mapping completed

## Fixed in Commit Mapping

Disposition: FIXED
Commit: 27f3ca03e3872aa1029e3898579ea705f301a042
Evidence: scripts/ci/check_pr_merge_readiness.py revalidates the authenticated raw Sourcery group after final reads, including ordinary mapped parent coverage.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4805937707 -> 27f3ca03e3872aa1029e3898579ea705f301a042

Disposition: FIXED
Commit: 27f3ca03e3872aa1029e3898579ea705f301a042
Evidence: scripts/orchestration/pr_review_evidence.py requires independent ordinary parent proof for an inspected nonempty aggregate. tests/test_pr_review_material_seal.py exercises omission in both phases.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4805937718 -> 27f3ca03e3872aa1029e3898579ea705f301a042

Disposition: FIXED
Commit: 89da3e4867104f8cc2d9f44a612b8683321458ef
Evidence: tests/test_docker_runtime_dependency_surface.py adds the digest and baseline assertions for the reviewed inventory.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4805937731 -> 89da3e4867104f8cc2d9f44a612b8683321458ef

Disposition: FIXED
Commit: 89da3e4867104f8cc2d9f44a612b8683321458ef
Evidence: docs/security/CVE-2026-sqlite-runtime-removal.md records SQLite 3.54.1 and binds the documentation evidence.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4805937743 -> 89da3e4867104f8cc2d9f44a612b8683321458ef

Disposition: FIXED
Commit: 89da3e4867104f8cc2d9f44a612b8683321458ef
Evidence: scripts/ci/check_pr_merge_readiness.py corrects terminal ordering. Commit 27f3ca03 strengthens authenticated group revalidation after the wait.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4805975175 -> 89da3e4867104f8cc2d9f44a612b8683321458ef

Disposition: FIXED
Commit: 89da3e4867104f8cc2d9f44a612b8683321458ef
Evidence: scripts/orchestration/pr_review_evidence.py proves full-width native GitHub identifiers.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4805975186 -> 89da3e4867104f8cc2d9f44a612b8683321458ef

Disposition: FIXED
Commit: 89da3e4867104f8cc2d9f44a612b8683321458ef
Evidence: tests/test_docker_workflow_build_path_contract.py corrects the OpenSSL identity negative fixture.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4805975193 -> 89da3e4867104f8cc2d9f44a612b8683321458ef

Disposition: FIXED
Commit: 89da3e4867104f8cc2d9f44a612b8683321458ef
Evidence: tests/test_pr_merge_readiness_gate.py isolates the terminal proof fixture.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4805975210 -> 89da3e4867104f8cc2d9f44a612b8683321458ef

Disposition: FIXED
Commit: 89da3e4867104f8cc2d9f44a612b8683321458ef
Evidence: tests/test_pr_review_material_seal.py checks the exact Sourcery mutation diagnostics.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4805975225 -> 89da3e4867104f8cc2d9f44a612b8683321458ef

Disposition: FIXED
Commit: 62620a7f1d13de338b0d075ee33a48e18fb5a26f
Evidence: .github/workflows/build.yml reserves the producer job names for eligible owner-dispatch conditions.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4811760874 -> 62620a7f1d13de338b0d075ee33a48e18fb5a26f

Disposition: FIXED
Commit: 62620a7f1d13de338b0d075ee33a48e18fb5a26f
Evidence: docs/roadmap/BACKLOG_LEDGER.md links the December 2 evidence for the exact Playwright B603 installer and states the governing dates.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4811760877 -> 62620a7f1d13de338b0d075ee33a48e18fb5a26f

Disposition: FIXED
Commit: e6520acc653d933c30756b7e59565fa60f3cf442
Evidence: scripts/ci/check_docker_runtime_dependency_surface.py pins the actual reviewed P2 inventory and tests/test_docker_runtime_dependency_surface.py verifies it. The later fourth-generation selection keeps its separate pinned lineage.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4811760882 -> e6520acc653d933c30756b7e59565fa60f3cf442

Disposition: FIXED
Commit: 62620a7f1d13de338b0d075ee33a48e18fb5a26f
Evidence: scripts/ci/check_pr_merge_readiness.py rebinds the exact native OWNER revision and terminal inventory. Commit bb1791b7d adds the parent-only regression.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4811760884 -> 62620a7f1d13de338b0d075ee33a48e18fb5a26f

Disposition: FIXED
Commit: 62620a7f1d13de338b0d075ee33a48e18fb5a26f
Evidence: scripts/ci/prometheus_source_image.py aligns the live source-ref grammar with the value recorded in P2.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4811760889 -> 62620a7f1d13de338b0d075ee33a48e18fb5a26f

Disposition: FIXED
Commit: 7d08649d5774ac5879e88773c1065f8e9baddbca
Evidence: scripts/AGENTS.md requires a later UTC second on each release transition. Commit 7e0e3f886 enforces the pre-send rule in code.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4811760892 -> 7d08649d5774ac5879e88773c1065f8e9baddbca

Disposition: FIXED
Commit: 62620a7f1d13de338b0d075ee33a48e18fb5a26f
Evidence: scripts/orchestration/pr_review_evidence.py uses the native submitted or created timestamp for the ordinary FIX lower bound and keeps the revision binding.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4811760894 -> 62620a7f1d13de338b0d075ee33a48e18fb5a26f

Disposition: FIXED
Commit: 62620a7f1d13de338b0d075ee33a48e18fb5a26f
Evidence: scripts/orchestration/pr_review_evidence.py proves a first-parent tree change or compares a genuine root with the empty tree.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4811760900 -> 62620a7f1d13de338b0d075ee33a48e18fb5a26f

Disposition: FIXED
Commit: 62620a7f1d13de338b0d075ee33a48e18fb5a26f
Evidence: tests/test_pr_review_material_seal.py supplies the valid reply node identifier in the numeric-ID fixture.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4811760905 -> 62620a7f1d13de338b0d075ee33a48e18fb5a26f

Disposition: FIXED
Commit: bb1791b7d3c8fa13c79bb99c15c0c9e9e03e9cf5
Evidence: The ledger and security evidence synchronize the ORAS scope. Commit 7e0e3f886 preserves both original successes and the exact next authorization.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4813102732 -> bb1791b7d3c8fa13c79bb99c15c0c9e9e03e9cf5

Disposition: FIXED
Commit: bb1791b7d3c8fa13c79bb99c15c0c9e9e03e9cf5
Evidence: The merge-readiness gate and tests bind native OWNER evidence when the aggregate is the sole covered URL.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4813102735 -> bb1791b7d3c8fa13c79bb99c15c0c9e9e03e9cf5

Disposition: FIXED
Commit: bb1791b7d3c8fa13c79bb99c15c0c9e9e03e9cf5
Evidence: scripts/ci/prometheus_source_image.py proves the real owner and ref before T. Commit 0dacf4e45 documents the operator step.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4813102739 -> bb1791b7d3c8fa13c79bb99c15c0c9e9e03e9cf5

Disposition: FIXED
Commit: bb1791b7d3c8fa13c79bb99c15c0c9e9e03e9cf5
Evidence: scripts/ci/prometheus_source_image.py relies on actual completed jobs and terminal run success for chronology.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4813102741 -> bb1791b7d3c8fa13c79bb99c15c0c9e9e03e9cf5

Disposition: FIXED
Commit: bb1791b7d3c8fa13c79bb99c15c0c9e9e03e9cf5
Evidence: tests/test_pr_review_material_seal.py exercises the native REST reply-ID mutation.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4813102743 -> bb1791b7d3c8fa13c79bb99c15c0c9e9e03e9cf5

Disposition: FIXED
Commit: c74b32e6b70a776a37d06357ed53ca752d8a54c1
Evidence: scripts/AGENTS.md establishes the complete baseline and its one bounded filelock owner alongside the two main additions.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4814227939 -> c74b32e6b70a776a37d06357ed53ca752d8a54c1

Disposition: FIXED
Commit: 7e0e3f88652e153b18d9ba58921bc37daa1aa1d4
Evidence: The merge-readiness gate and regression tests exclude ordinarily dispositioned siblings from the special inspected-root witness selection.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4814227942 -> 7e0e3f88652e153b18d9ba58921bc37daa1aa1d4

Disposition: FIXED
Commit: e6520acc653d933c30756b7e59565fa60f3cf442
Evidence: docs/security/MAIN_RECOVERY_1_CONTAINER_PUBLICATION.md points to the actual selection validator.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4818118434 -> e6520acc653d933c30756b7e59565fa60f3cf442

Disposition: FIXED
Commit: e6520acc653d933c30756b7e59565fa60f3cf442
Evidence: scripts/AGENTS.md requires the verified control checkout as the import root and an explicit trusted interpreter.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4818118439 -> e6520acc653d933c30756b7e59565fa60f3cf442

Disposition: FIXED
Commit: e6520acc653d933c30756b7e59565fa60f3cf442
Evidence: scripts/ci/check_docker_runtime_dependency_surface.py rereads the protected main after comparing both predecessor observations.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4818118444 -> e6520acc653d933c30756b7e59565fa60f3cf442

Disposition: FIXED
Commit: e6520acc653d933c30756b7e59565fa60f3cf442
Evidence: tests/test_docker_runtime_dependency_surface.py changes a real valid predecessor fact between observations and proves refusal before dispatch.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4818118447 -> e6520acc653d933c30756b7e59565fa60f3cf442

Disposition: FIXED
Commit: e6520acc653d933c30756b7e59565fa60f3cf442
Evidence: tests/test_prometheus_source_image.py changes the compared baseline config at its admitted version while separately preserving the unsupported-version case.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4818118451 -> e6520acc653d933c30756b7e59565fa60f3cf442

Disposition: FIXED
Commit: fc9b0bfc41f278fd87e96599518a1d2f61524fad
Evidence: scripts/ci/caddy_compiler/promote.py:251 and .github/workflows/cd.yml:5208 bind the original compiler and merged squash, verify prior skipped write opportunities and gate the sole serialized copy. Native protected recovery, OCI readback and historical workflow drift regressions passed on the VPS.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4899410159 -> fc9b0bfc41f278fd87e96599518a1d2f61524fad

Disposition: FIXED
Commit: 9ba06d88bf32c2070dac501ba52d070967eaaff4
Evidence: Frontend CI documents and uses the shared compiler phase ceiling. Preparation, scanner setup and metadata remain charged against the same ledger.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4899410166 -> 9ba06d88bf32c2070dac501ba52d070967eaaff4

Disposition: FIXED
Commit: 9ba06d88bf32c2070dac501ba52d070967eaaff4
Evidence: Frontend CI retains the uninspected container identity until the single native observation parses and custody is accepted. Deterministic malformed output and unsafe recovery negatives passed.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4899410167 -> 9ba06d88bf32c2070dac501ba52d070967eaaff4

Disposition: FIXED
Commit: fc9b0bfc41f278fd87e96599518a1d2f61524fad
Evidence: scripts/ci/caddy_compiler/promote.py:251 and .github/workflows/cd.yml:5208 bind the original compiler and merged squash, verify prior skipped write opportunities and gate the sole serialized copy. Native protected recovery, OCI readback and historical workflow drift regressions passed on the VPS.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4899410170 -> fc9b0bfc41f278fd87e96599518a1d2f61524fad

Disposition: FIXED
Commit: 9ba06d88bf32c2070dac501ba52d070967eaaff4
Evidence: scripts/AGENTS.md documents the first registry attempt, tag, manifest and config/layer readback and requires separately reviewed recovery after uncertain writes. The one-copy rejection remains.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4899410173 -> 9ba06d88bf32c2070dac501ba52d070967eaaff4

Disposition: FIXED
Commit: 9ba06d88bf32c2070dac501ba52d070967eaaff4
Evidence: The publication custody test holds the child on an explicit pipe and releases it through defined cleanup.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4899410176 -> 9ba06d88bf32c2070dac501ba52d070967eaaff4

Disposition: FIXED
Commit: 9ba06d88bf32c2070dac501ba52d070967eaaff4
Evidence: The compiler-construction workflow test runs in the checked-in repository root.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4899410187 -> 9ba06d88bf32c2070dac501ba52d070967eaaff4

Disposition: FIXED
Commit: 9ba06d88bf32c2070dac501ba52d070967eaaff4
Evidence: The missing owner-file test starts with the complete source inventory and checks the exact owner inventory diagnostic.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4899410191 -> 9ba06d88bf32c2070dac501ba52d070967eaaff4

Disposition: FIXED
Commit: 9ba06d88bf32c2070dac501ba52d070967eaaff4
Evidence: The prebuild test supplies the actual historical Dockerfile and matching compiler digest in a positive case.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4899410195 -> 9ba06d88bf32c2070dac501ba52d070967eaaff4

Disposition: FIXED
Commit: 9ba06d88bf32c2070dac501ba52d070967eaaff4
Evidence: The Bookworm loader regression uses the same resolved md5sum operand in its isolated path.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4899410199 -> 9ba06d88bf32c2070dac501ba52d070967eaaff4

Disposition: FIXED
Commit: 9ba06d88bf32c2070dac501ba52d070967eaaff4
Evidence: The Ruby Excon case asserts the retained dependency floor diagnostic under Ruby 3.4.10 and Bundler 2.4.22.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4899410203 -> 9ba06d88bf32c2070dac501ba52d070967eaaff4

Disposition: FIXED
Commit: 27f3ca03e3872aa1029e3898579ea705f301a042
Evidence: The authenticated Sourcery parent and four ordinary child dispositions are checked independently. The component TLS and rollback evidence remains attached to its actual subjects.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#pullrequestreview-6196781813 -> 27f3ca03e3872aa1029e3898579ea705f301a042

Disposition: FIXED
Commit: 89da3e4867104f8cc2d9f44a612b8683321458ef
Evidence: The five child proofs cover terminal ordering, native identifiers, OpenSSL identity and both test fixture findings.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#pullrequestreview-6196830939 -> 89da3e4867104f8cc2d9f44a612b8683321458ef

Disposition: FIXED
Commit: 27f3ca03e3872aa1029e3898579ea705f301a042
Evidence: scripts/ci/check_pr_merge_readiness.py rechecks the raw terminal parent. The current CI and CD callers at 0922bdb01 select the reviewed controller 5fb99b5f9.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#pullrequestreview-6204043688 -> 27f3ca03e3872aa1029e3898579ea705f301a042

Disposition: FIXED
Commit: 0dacf4e45b71f55bbcb98d4ced4d39dafc598d1c
Evidence: scripts/AGENTS.md terminates this nomination on a protected-main advance. e6520acc enforces the late authentic reread after both observations.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#pullrequestreview-6205659681 -> 0dacf4e45b71f55bbcb98d4ced4d39dafc598d1c

Disposition: FIXED
Commit: 7e0e3f88652e153b18d9ba58921bc37daa1aa1d4
Evidence: The pre-send contract checks the whole prerequisite run and required native jobs, including the nonterminal-run regression.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#pullrequestreview-6207187362 -> 7e0e3f88652e153b18d9ba58921bc37daa1aa1d4

Disposition: FIXED
Commit: e6520acc653d933c30756b7e59565fa60f3cf442
Evidence: The substantive correction includes all five independently mapped child findings and keeps the separate requirement that the whole predecessor completed before release.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#pullrequestreview-6212332410 -> e6520acc653d933c30756b7e59565fa60f3cf442

Disposition: FIXED
Commit: fc9b0bfc41f278fd87e96599518a1d2f61524fad
Evidence: The recovery closes the distinct first-copy and main-advance findings. 9ba06d88bf32c2070dac501ba52d070967eaaff4 corrects the separate outside-diff native Sourcery revision binding and the existing Caddy budget description. The CodeRabbit inline findings retain separate dispositions.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#pullrequestreview-6314024402 -> fc9b0bfc41f278fd87e96599518a1d2f61524fad

Disposition: NOT-A-BUG
Evidence: .github/workflows/frontend-ci.yml:766 sets a 265-minute default. The authenticated variable inventory and budget initialization in run 49407261960 job 152072906320 confirm that limit on 0922bdb01.
Reason: The workflow default covers all phases and the repository has no smaller override.
- https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513#discussion_r4899410163

## Review Material Seal
<!-- PULSEPLATE_PR_REVIEW_SEAL_V1_BEGIN -->
<!-- pragma: allowlist nextline secret -->
{"authority":"human_asserted_content_receipt","code_review":{"blocking":false,"material_digest":"sha256:d1fea7c04a58a9af21f32dbc89a75ecdd1553c58cc2d6502932669b577aa0a39","material_head_sha":"0922bdb01a389e7847e1f72a33a6d16aafa934e9","output_required":false,"review_claim":"none"},"codex_security":{"base_revision":"828b282673a6ecb12c64c7bbc02881f38c8d7453","blocking":false,"head_revision":"0922bdb01a389e7847e1f72a33a6d16aafa934e9","material_digest":"sha256:d1fea7c04a58a9af21f32dbc89a75ecdd1553c58cc2d6502932669b577aa0a39","no_findings_claim":false,"output_required":false,"scan_claim":"none"},"material":{"base_ref_oid":"828b282673a6ecb12c64c7bbc02881f38c8d7453","digest":"sha256:d1fea7c04a58a9af21f32dbc89a75ecdd1553c58cc2d6502932669b577aa0a39","material_head_sha":"0922bdb01a389e7847e1f72a33a6d16aafa934e9","merge_base_sha":"828b282673a6ecb12c64c7bbc02881f38c8d7453","policy_version":"pulseplate.material-classification/v1"},"pr_number":2513,"repository":"Katsiarynakavaleuskaya/PulsePlate","schema_version":"pulseplate.pr-review-seal/v1","self_review":{"actionable_findings_count":0,"authority":"repo_native_pulseplate_pr_review_advisory","blocking":false,"findings_count":1,"material_digest":"sha256:d1fea7c04a58a9af21f32dbc89a75ecdd1553c58cc2d6502932669b577aa0a39","material_head_sha":"0922bdb01a389e7847e1f72a33a6d16aafa934e9","report_payload":{"actionable_findings_count":0,"base_ref_oid":"828b282673a6ecb12c64c7bbc02881f38c8d7453","calibration":{"case_labels":["review-source-degraded","large-diff-risk"],"false_positive_controls":["clean context must produce zero findings","benign fixed-mapping presence must not become a governance finding","warnings and governance uncertainty remain actionable findings, not diagnostic notes","review-source degradation is status/warning only unless an explicit blocking source finding exists","large diff risk is review-planning evidence, not a merge-readiness claim"],"posting_eligible":false,"posting_gate":"GitHub posting remains out of scope until a dedicated calibrated posting PR.","rubric_version":"pr4-2026-04-28"},"coordinator_packet":{"path":"artifacts/orchestration/task_packets/509d20bffffe.json","role_order":["agent-coordinator","architecture-specialist","security-auditor","qa-engineer-agent","bug-hunter","data-scientist-agent"],"task_packet_id":"509d20bffffe"},"decision_log":["This report is advisory and side-effect free.","This report does not post GitHub comments, resolve review threads, merge PRs, or claim merge readiness.","External CodeRabbit, Sourcery, and Cubic statuses remain separate PR governance signals."],"deferred_followups":[],"findings":[{"category":"tests","diagnostic_code":"large_diff_review_risk","disposition_candidate":"NOT-A-BUG","evidence":"Diff contains 25878 changed lines, above review-risk threshold 800.","file":"docs/roadmap/BACKLOG_LEDGER.md","gate_to_run":"make validate-changed","line":null,"role_agent":"bug-hunter","severity":"note","suggested_fix":"Confirm PR split rationale and targeted deterministic gates before opening review."}],"findings_count":1,"gate_plan":["python3 scripts/orchestration/check_preflight.py","python3 scripts/orchestration/check_agent_consistency.py","python3 -m pytest tests/test_pr_review_report.py tests/test_pr_review_context.py -q","Add and fill docs/review/PR_<N>_FIXED_MAPPING.md before merge-ready loop","make test-fast","make validate-changed"],"generated_at_utc":"2026-12-15T02:13:20Z","material_digest":"sha256:d1fea7c04a58a9af21f32dbc89a75ecdd1553c58cc2d6502932669b577aa0a39","material_head_sha":"0922bdb01a389e7847e1f72a33a6d16aafa934e9","merge_base_sha":"828b282673a6ecb12c64c7bbc02881f38c8d7453","mode":"dry-run-report","review_source_status":[{"blocking":false,"evidence":"gh api repos/<repo>/pulls/<pr>","fallback_required":false,"reason":"","source":"github_pr_metadata","source_degraded":false,"status":"available"},{"blocking":false,"evidence":"828b282673a6ecb12c64c7bbc02881f38c8d7453..0922bdb01a389e7847e1f72a33a6d16aafa934e9","fallback_required":false,"reason":"","source":"git_diff","source_degraded":false,"status":"available"},{"blocking":false,"evidence":"docs/review/PR_2513_FIXED_MAPPING.md","fallback_required":true,"reason":"Fixed-mapping artifact unavailable","source":"fixed_mapping_artifact","source_degraded":true,"status":"unavailable"}],"role_review":[{"role_agent":"agent-coordinator","summary":"agent-coordinator has no deterministic findings from the supplied context."},{"role_agent":"architecture-specialist","summary":"architecture-specialist has no deterministic findings from the supplied context."},{"role_agent":"security-auditor","summary":"security-auditor has no deterministic findings from the supplied context."},{"role_agent":"qa-engineer-agent","summary":"qa-engineer-agent has no deterministic findings from the supplied context."},{"role_agent":"bug-hunter","summary":"bug-hunter flagged 1 advisory finding(s) for human review."},{"role_agent":"data-scientist-agent","summary":"data-scientist-agent has no scoring calibration changes in this dry-run report."}],"schema_version":"2.0.0","scope_reviewed":{"changed_files":[".dockerignore",".github/workflows/build.yml",".github/workflows/cd.yml",".github/workflows/ci.yml",".github/workflows/frontend-ci.yml",".github/workflows/nightly-tests.yml",".secrets.baseline","AGENTS.md","Dockerfile","RUNBOOK_AGENT.md","constraints.txt","deploy/docker-compose.production.selfhosted.yaml","deploy/docker-compose.production.yaml","deploy/docker-compose.staging.yaml","deploy/prometheus/image-manifest.json","docs/deploy/STAGING.md","docs/orchestration/PR_ORCHESTRATION_CONTRACT_MATRIX.md","docs/roadmap/BACKLOG_LEDGER.md","docs/security/CVE-2026-116587-caddy-go-jose.md","docs/security/CVE-2026-124851-libzstd.md","docs/security/CVE-2026-84445-alertmanager.md","docs/security/CVE-2026-sqlite-runtime-removal.md","docs/security/MAIN_RECOVERY_1_CONTAINER_PUBLICATION.md","docs/security/PR_2513_EXCON_REMEDIATION.md","docs/security/PR_2513_FILELOCK_REMEDIATION.md","docs/security/PR_2513_NPM_TRIVY_REMEDIATION.md","frontend/Dockerfile.caddy-spa","frontend/package-lock.json","frontend/package.json","ios/Gemfile.lock","requirements-ci-lite.in","requirements-ci-lite.txt","requirements-dev.in","requirements-dev.txt","requirements-lock.txt","requirements-rag-vector-cpu.in","requirements-rag-vector-cpu.txt","requirements-rag-vector.in","requirements-rag-vector.txt","scripts/AGENTS.md","scripts/QUICK_FIX_PRODUCTION.sh","scripts/ci/build_bookworm_libzstd.sh","scripts/ci/caddy_compiler/Dockerfile","scripts/ci/caddy_compiler/payload.pinned","scripts/ci/caddy_compiler/produce.sh","scripts/ci/caddy_compiler/promote.py","scripts/ci/caddy_compiler/repair.sh","scripts/ci/caddy_compiler/retained.py","scripts/ci/check_docker_runtime_dependency_surface.py","scripts/ci/check_jwt_fastlane_unblock.py","scripts/ci/check_pr_merge_readiness.py","scripts/ci/check_private_python_proxy_health.py","scripts/ci/check_rubyzip_fastlane.rb","scripts/ci/docker_source_artifacts.json","scripts/ci/fetch_docker_source_artifacts.py","scripts/ci/prometheus_source_image.py","scripts/deploy.sh","scripts/deploy_production.sh","scripts/ops/staging_runtime_diagnostics.py","scripts/orchestration/pr_review_evidence.py","scripts/orchestration/review_mapping_artifact.py","scripts/playwright_mcp.py","tests/fixtures/dependency_security_schema.json","tests/guards/fixtures/nosec_policy_allowlist.txt","tests/helpers/prometheus_control.py","tests/test_alertmanager_compress_admission.py","tests/test_alertmanager_compress_controls.py","tests/test_alertmanager_compress_publication.py","tests/test_alertmanager_compress_qualification.py","tests/test_alertmanager_compress_reader.py","tests/test_caddy_compiler_promotion.py","tests/test_caddy_deploy_provenance.py","tests/test_cd_workflow_production_deploy_gate.py","tests/test_ci_workflow_pr_size_governance_contract.py","tests/test_dependency_security_guard.py","tests/test_deploy_contract_scripts.py","tests/test_docker_runtime_dependency_surface.py","tests/test_docker_workflow_build_path_contract.py","tests/test_frontend_dependency_guards.py","tests/test_jwt_fastlane_unblock_guard.py","tests/test_notify_premium_alias_checkpoint_failure.py","tests/test_pr_merge_readiness_gate.py","tests/test_pr_review_material_seal.py","tests/test_private_python_proxy_health.py","tests/test_prometheus_source_image.py","tests/test_review_mapping_artifact.py","tests/test_root_npm_dependency_guards.py","tests/test_rubyzip_fastlane.rb","tests/test_staging_runtime_diagnostics.py","tests/test_trivy_ignore_policy_expiry.py","trivy/ignore-policy.rego"],"diff_summary":{"additions":23512,"changed_lines":25878,"deletions":2366,"files":91},"fixed_mapping_errors":[],"omitted_surfaces":["GitHub posting","PR thread resolution","merge readiness claims"],"pr_metadata_available":true,"scoped_agents_md":["AGENTS.md","deploy/AGENTS.md","docs/orchestration/AGENTS.md","frontend/AGENTS.md","ios/AGENTS.md","scripts/AGENTS.md","tests/AGENTS.md"]},"warnings":[]},"report_sha256":"sha256:ca82ca11fb2e21ec45c64db3967c5a31984e646346bf99479703a18743ee80fa","review_claim":"none","review_tool":"pulseplate-pr-review","schema_version":"pulseplate.self-review-advisory/v1","status":"advisory_report_attached"}}
<!-- PULSEPLATE_PR_REVIEW_SEAL_V1_END -->
