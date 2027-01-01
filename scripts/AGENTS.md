# Agent instructions (scope: scripts/ and subdirectories)

## Scope and layout

- This AGENTS.md applies to: `scripts/` and below.
- Scripts are repo automation utilities; run from repo root.

## Application ownership checks

Keep canonical API-key, lifecycle, metadata, OpenAPI and package checks
independent of the removed module. Require direct synchronous declarations
of `get_api_key`, `_get_api_key_dynamic`, `validate_app_api_key` and
`require_app_api_key`, plus a direct valued assignment for `api_key_header`.
Scan the owner itself for reverse lookups. Keep the CLI and both CI route
contract groups covered by executable tests.

## Conventions

- Treat scripts as production automation: avoid breaking flags or outputs.
- Prefer small, focused edits; update any dependent docs or Make targets if needed.
- Avoid adding network calls to scripts used in CI unless explicitly required.

- The backend Dockerfile installs official Bookworm security `libzstd1` and
  enforces Debian's fixed package floor. The production build verifies that
  retained `dpkg-deb` loads its package-owned library and passes an offline
  zstd package roundtrip. The historical backport and strict scan evidence
  remain in the existing recovery record. The standalone Trivy controls
  exercise the retired exception with the original finding still visible.
  [Scope and replacement](../docs/security/CVE-2026-124851-libzstd.md)

- Before freezing changed CI/security Python helper controllers or starting their
  long validation, run the configured mypy hook with `--hook-stage pre-push` on the
  changed Python paths. Default-stage `--all-files` does not execute pre-push-only
  hooks. This early check supplements, and never replaces, the required all-files
  and ordinary pre-push gates.

- Before an expensive validation or producer operation on a path with a known
  dated exception, run its existing owning cheap guard on the actual current
  date. Preserve a failure and fix or explicitly disposition its cause before
  dependent work; selected branch tests do not establish that this guard ran.
  This ordering supplements the required gates and grants no expiry renewal
  or additional native attempt.

- Keep protected-helper commit, regular path/mode, byte length, SHA-256 and Git
  blob pins synchronized. Before synthetic rebinding, regression tests must
  derive byte/object identities from the actual helper bytes and reject a stale
  object with the other pins valid; copied literals are not an independent oracle.
  Current compiler acquisition and extraction guards must use the same owning
  artifact size/digest fields; historical compiler identities stay explicit.

- The installer project-page reader always verifies HTTPS certificates and hostnames;
  a matching trusted-host does not disable verification or relax default-netrc
  admission. Terminal typed TLS failures must reach both health/version consumers
  and bypass the generic dependency-floor emergency fallback. Keep HTTP and pip's
  separately owned transport policies unchanged. Qualify standard SSL trust in
  the actual owned environment; synthetic CA tests are not private-proxy proof.
  PR-size Git queries use their 30-second bound; preflight Git uses 30 seconds
  and its consistency child explicitly uses 120; lab Compose config uses 30 per
  profile. Timeout remains nonzero, never empty inventory or permissive admission.
  These bounds do not establish descendant cleanup or renew any nosec exception.

- Locked-install settings and the installer-owned direct project-page reader share default
  `.netrc`/`_netrc` admission in `install_locked_python_requirements.py` only,
  before its CLI dispatch or its own connection/context creation.
  Preserve native first-existing default candidate order (`.netrc`, then `_netrc`),
  including primary-file permission checks; never infer source absence from a
  selected-file read failure. Delegate parsing/named-default selection to stdlib,
  preserve effective login/account
  and root rejection, and fail closed for indeterminate credentials or malformed
  trusted authority. Applicable credentials require verified HTTPS; this does
  not cover every pip authentication source. Each installer-owned pip child
  loads its native send guard before CLI and retains that common boundary
  through process termination. Final case-insensitive
  Authorization membership requires verified HTTPS on the supported native
  graph; header values and credential sources are not transport predicates.
  This current native-client correction does not recognize arbitrary plugins,
  monkeypatched clients or future implementations. The separate proxy
  health checker is outside this installer contract. Probe failures, including connection
  creation and cleanup, must expose constant/class-only diagnostics with bounded
  retries. Docker source downloads must reuse the existing URL validator at the
  network boundary and reject all redirects through the installed opener; tests
  replace transport, preserving real handler dispatch. See
  `docs/security/INLINE_NOSEC_TTL_20260930_REASSESSMENT.md` for the bounded proof.

- For inline annotation reviews, verify Bandit's JSON errors and expected
  scanned-file inventory alongside its exit status. Prove AST equality for
  comment-only edits against the admitted base; repair any parse omission or
  executable delta before claiming that the bounded review is complete.
  For Git-backed scanner evidence, verify the actual scanned file inventory includes
  every new candidate path after index admission; explicit path arguments alone do not prove inclusion.

- Before mocking a pinned external CLI or workflow adapter, verify its real
  flags, serialization fields and permitted Actions contexts through native
  help, pinned primary source and actionlint. A fixture accepting an invented
  flag, output field or expression context is not execution evidence.
  For systemd dependencies, use the existing typed D-Bus property reader and
  bind the exact unit object/interface/property; human display text is not a
  unit-identity format. Render all declared Compose profiles only for security
  configuration validation, keeping runtime profile activation separate.
  Fixtures must distinguish default/all-profile models and reject incorrect
  native argv, with a real read-only native observation before claiming parity.

- CI Contract/Risk suites retain their complete sorted target inventory and batches of 24.
  Run at most two isolated batch processes with separate coverage, JUnit, basetemp and
  SQLite identities. Wait for every declared exit status and combine only complete data
  after all batches pass; preserve existing producers, thresholds and job budgets.
  After direct leaders are reaped, use the bounded canonical registered-group census
  to distinguish an observed empty group from zombie-only inactivity. Failed or uncertain
  snapshots and live/mixed members block cleanup. Preserve direct waits/signals and the
  separate post-wait observation budget. Inactivity does not prove physical absence;
  retain separate reaping/absence evidence wherever required.

- Correlate interleaved CI timeout stacks with the actual shard plan and JUnit
  before attributing a hung test. Tune existing parallelism or bounded shard
  budgets from same-head evidence while preserving outer job caps, test inventory
  and coverage gates. Record the remaining budget and require current-head CI
  confirmation.

The canonical test-main matrix uses 180 minutes for each Python 3.11, 3.12
and 3.13 job. Propagate those exact display names to the existing finite
current-head consumer. Keep all 32 shards, max-parallel 4, the 5400-second
shard watchdog, lint/check budgets and every unrelated job timeout unchanged.

For main-test shard cleanup, distinguish a census that never started because its
whole signal-phase deadline elapsed from an attempted observation that failed.
Only the group-census caller may take its existing phase transition for that
exact pre-start expiry; never clear an earlier observation failure or treat expiry
as a positive census. Missing tools, started query timeouts, short point probes
and watchdog observations retain their failure semantics. Preserve the existing
TERM/KILL limits, custody checks and final positive observation/direct wait.
After a TERM census observes a live member, start a repeat group query only
when a full polling interval remains after resolving the tool. Wait out any
fractional slot before escalation. A query that starts receives the remaining
phase budget, and its failure still blocks a successful cleanup result.

## Premium alias checkpoint adapter

- Deliver the OBS2A checkpoint units disabled; supported manual invocation uses
  the same service and preserved protected flock inode as the timer.
- Only a staging checkpoint with a valid matching baseline, canonical staging
  Compose selection and one exact staging environment marker on the inspected
  Prometheus container may roll forward. Check staging file selection and
  protection before native use in both censuses. Suppress range queries for an
  untrusted or contradictory contour. Use the later of the baseline and 30 days
  before the live anchor for every range, sample
  threshold and receipt. Preserve production's baseline window, human final T0,
  and the existing new-only v1 receipt contract.
- Keep the existing verifier as receipt/decision owner. Failed exit 1/2, missing
  baseline and timeout must remain native failed invocations with OnFailure.
  Queries use the existing bound-app raw HTTP relay with an internal 8-second
  bound through flush inside the existing verifier host bound; no unbounded
  query fallback is allowed. Actual native owned-task observations prove exit.
- The failure helper uses only explicit Compose/contour arguments and native
  amtool with --no-version-check and --timeout=8s inside the unchanged 10-second
  host command ceiling as an internal margin. A native CLI's command timeout may
  not cover its pre-action requests; verify actual pinned behavior.
- Both Python checkpoint callers read the selected Compose directory's
  `prometheus/image-manifest.json` through the fixed installed canonical reader
  before their first Compose call, and pass its reference in the child environment.
  A missing/invalid selection stops the invocation; ambient references are not
  a fallback. Reader setup keeps its existing command bound and does not renew
  the notifier event window. Repository wiring is separate from installed-host,
  schedule and mail-delivery evidence.
- Keep the fixed 15 min event, 60-second absolute cadence, max 15 attempts and 16 min unit
  bound. Never forward native error text or treat event expiry as recovery.
- Native Linux checks in the owning notifier test module include actual owned
  Docker task observations; host process termination alone is insufficient.
  Preserve a survivor as HOLD and obtain bounded prerequisite scope.
  Native fixtures render all profiles only for configuration checks and use the
  single owned PID/COMMAND census with the unchanged stop deadline. Reset only a
  positively observed failed invocation; preserve independent owned cleanup and
  primary errors. The main CD native admission job has its own vars-defined
  budget, explicit read-only permissions and successful image-scan prerequisite;
  main build also requires that native job to succeed.
- Check the outer CI job admission and inner native Git selector together:
  checkpoint-only changes must reach the required PR native lane without a
  workflow-file change. Keep its explicit PR guard and raw failure-log retention
  on the same runner. Validate the owning module in its declared ci-lite profile
  before relocating native checks, and bound lint/pre-commit/native phases through
  their named timeout sources; selected execution or expiry is not native PASS.

## Apple locale coverage

Keep the offline target inventory separate from default v1 reviewer hashes.
See the [runbook](../docs/runbooks/IOS_APPSTORE_ASSETS_ROLLOUT.md#offline-apple-locale-inventory).
For mapping changes, verify both platforms against an independently authored
fixture and retain the historical hash contract tests. Keep draft translations
outside upload directories.

## Native RubyZip/Fastlane guard

- `ruby scripts/ci/check_rubyzip_fastlane.rb` is the read-only source, lock and
  advisory guard in the existing Ruby-enabled JWT/Fastlane CI job; that job
  uses Ruby 3.4.10 and Bundler 2.4.22 and retains the independent JWT guard.
  Its stdlib behavioral fixtures run as `ruby tests/test_rubyzip_fastlane.rb`
  in that same job; Python CI/pre-commit tests retain static contracts only and
  must not install or require a Ruby toolchain.
- The tracked Ruby dependency inventory is exactly `ios/Gemfile` and its lock.
  New/aliased surfaces, nonliteral Gemfile code, duplicate declarations or lock
  rows, and unreconciled sources fail closed. Native Ripper recognizes only
  literal `source`/`gem` calls; never evaluate the Gemfile or introduce a Python
  Ruby/version parser. Bundler's lock parser and Gem version/requirement types
  own dependency semantics.
- The guard binds the approved immutable maintained Fastlane fork and genuine
  version, checks compatible dependencies and retained floors, and requires
  every selected RubyZip occurrence to satisfy all frozen advisory records.
  It must permit future authorized compatible RubyZip versions, not freeze an
  entire historical dependency graph. It performs no resolution, installation,
  network request, lock write or release action; native solver replay and IPA
  compatibility evidence remain separate requirements.
- Keep the direct Fastlane dependency on Addressable and at least one compatible
  registry specification for each locked platform. Check all platform variants
  against every frozen advisory with native Ruby requirements. Refresh the
  boundary fixtures together with the ranges and keep future safe upgrades possible.

## Alertmanager source preparation

- The existing Docker source catalog/fetch owner admits only the exact acquired
  Alertmanager source and matching UI through `--artifact alertmanager`.
  Validate all ten records before selecting the eight default inputs or the
  separate pair. The pair shares one 300-second acquisition and member
  validation budget with zero retries. Private HTTP captures
  stay outside build contexts and uploaded source/evidence bundles.
- Existing CD `alertmanager_mode` defaults to `disabled`. Only authenticated
  same-repository, exact-full-SHA, first-attempt manual `module-qualify` can run
  the fixed 825-second metadata replay. `build` is explicitly held until actual
  qualification, full finding/support review and separate build admission.
- The qualification checkout selects the workflow event's `github.sha`; supplied
  `source_sha` must equal that revision and the Commit API result. Require the API
  and native Git commands to succeed before comparing their output; matching
  stdout cannot excuse a nonzero exit. Verify actual checkout `HEAD` against
  `GITHUB_SHA` before executing repository qualification code. The supplied value
  is an identity check, not an executable ref selector.
- Qualification uses two independent original trees/caches, the one fixed
  x/net 0.60.0 + gRPC 1.83.2 replacement command, both command graphs online,
  then actual network-none/read-only offline queries. It starts no compiler.
  The same 825-second clock starts before the exact admitted source/UI, current Go
  and public immutable base acquisition, with a fixed SIGALRM owner covering
  blocking calls; the source child restores the same remaining parent timer.
  Go uses unchanged acquire/extract for
  its own qualified identity; every Docker operation uses one owned empty config
  and offline queries bind the observed base ID with pull disabled. Bad cached
  bytes are rejected before reading or replacement, with no retry/fallback.
  Compare complete explicit GOMODCACHE payloads between replays; retain each
  whole GOPATH/GOCACHE inventory and its individual offline stability. Original
  and derived locks/projections plus bounded frozen inputs remain in the existing
  module-evidence upload. The complete artifact, including final inventory bytes,
  keeps the existing 2 GiB/250000-member bounds. Metadata finalization shares the
  separate owned cleanup allowance. Docker-save base bytes are a derived export
  of the observed ID, not a claim of original OCI compressed-blob preservation.
  Private HTTP captures and HOME stay excluded.
  The freshly validated Go extraction is frozen with searchable 0555 directories,
  executable 0555 files and data 0444 files before UID65534 offline queries, with
  unchanged-byte bindings and after-query snapshots.
  Offline metadata containers have exact owned names/labels and retained IDs,
  with a separate 45-second cleanup/absence phase preserving primary failures.
  The zero-compiler count describes the fixed command list, not unobserved
  descendants or external compiler absence. Future context generation must bind
  an empty `storage-dir` copied with UID/GID 65534 into the final recipe.
- The new Alertmanager Containerfile is COPY-only prepared data. No image
  coordinates, consumer references or ignore retirement follow from source
  preparation. Frozen Prometheus inputs stay unchanged; their projection does
  not establish SDK nonimpact for catalog/fetcher changes.

### Native preparation and fixture boundaries

- Before native effects, observe AM host capability with bounded read-only
  commands; a permission observation is not installation/start evidence. Keep
  the guarded private venv bootstrap, aggregate phase ownership and cleanup.
- Compare complete raw GOMODCACHE rows between independent replays. Only exact
  canonical descendants of `cache/download/sumdb/` owned by the qualified Go
  checksum client may differ online; retain all raw rows and require each full
  cache, including sumdb, to remain stable offline. Another unexplained carrier
  requires coordinator rescope.
- Keep historical Q/S recipe identities separate from the current numeric
  chown/chmod assembly COPY. Set umask only in the isolated assembly child;
  retain the parent evidence permissions and complete fixed argv.
- Current `support-inspect` is compiler-free and runs after credential cleanup.
  Bind exact probe origin, copied scanner/Buildx bytes, frozen DB, complete raw
  reports and bounded command/exit evidence. An empty supported BusyBox package
  inventory is a scanner-domain limit, not absence or acceptance. Historical
  `input-inspect` does not provide another current entrypoint.
- Preserve full-size binary evidence, held helper descriptors, incoming versus
  installed project contexts and actual wait/process ownership through cleanup.
  Synthetic fixtures must accept the real explicit keyword arguments and keep
  current producer/CA epochs separate from historical data.

## Publisher repair designation

Before changing a path in `_ALERT_PROTECTED_INPUT_PATHS`, check the
Alertmanager reader. Ordinary PRs before registry login and authenticated
squash history use the same rule for CI-only test selectors. Edit both
copies of each affected `add_suite` list in the same order. Keep all seven
groups nonempty with at most 128 distinct regular `tests/**/test_*.py`
paths per group. Remove a path from a group only when the file disappears
from the head tree. Preserve indentation, continuations, shell commands,
the incumbent controller pin and every other protected input and mode.
Keep the same reviewed workflow skeleton on both sides for selector edits.
The sole separate iOS transition requires the full reviewed 27.2 and 27.3
CI files in that order and the exact reviewed CD file after normalization
of one verified controller reference. All selector lists must stay identical
across this transition. Never combine the transition with selector edits.
Any other change of skeleton requires a designated repair. Required
lint must select every protected input independently, even if advisory
CD covers it. Verify the real lint selector and both reader paths with
`tests/test_deploy_contract_scripts.py` and
`tests/test_docker_workflow_build_path_contract.py`.

For `codex/obs2a-am-history-2514` on the #2514 squash, K retains the
accepted #2507 producer, both incumbent pins and every CD byte. The sole
CI change in K adds the four missing paths in one continuation line of
the native OBS2A selector, exactly as checked by
`_am_history_controller_delta`. Bind the new helper digest in both
deployment wrappers. Replace only the staging wrapper and
helper digests in `scripts/ops/verify_staging_dispatch.py`. Verify the
installed release checksums separately with
`tests/test_manual_staging_dispatch.py`. The original installed files
remain bound to the release source. W changes only the two caller pins.

For the iOS transition controller on `codex/ac02-alertmanager-ios-ci-transition`,
independently verify the protected base and the nine controller paths.
Verify both sides of the five pinned blobs, including both deploy wrappers
and the staging verifier. Preserve the installed release checksums.
Keep CI and CD byte-identical to the base in K. After independent designation,
W changes only their two controller references. Verify both the ordinary
and historical reader, direct child, full squash tree and 9/11 path sets.
The generated baseline may change only its timestamp and finding positions.
Compare both native projections before accepting the update.
The Apple PR follows this repair and carries the actual iOS workflow change.
Neither a source match nor a local test authorizes a protected dispatch.

For DEP-SOURCE-01 on `codex/dep-source-01-december-native-review`, bind the
authenticated PR to base B `e48e8dfd9a0a0505c9f0c2654e5157c0e1694008`.
Select this rule by PR identity even when the local file list is incomplete.
Verify the exact 20 regular changes from B to K in
`_dep_source_controller_delta`, including both Git blobs for each of the nine
pinned files and the two reviewed native scanner projections. The pins
include the shared Trivy policy and its native checker. Keep both
workflow files byte-identical to B in K. Limit the deployment changes to
the helper digest in both wrappers and the two controller-only staging
digests. Preserve the installed release, original #2507 Alertmanager image,
Q/S/C grants, Prometheus inputs and positive publication predecessor.

Independently inspect and designate K before preparing its direct child W.
Replace only the incumbent Alertmanager controller pin in each caller.
Compare the complete live B-to-K inventory and the 22-file B-to-W inventory
for the authenticated squash, excluding only a verified mapping successor.
Exercise both readers and the manual staging contract. An updated base,
changed scanner findings or different source bytes require renewed review.
The normal maintenance allowlist stays unchanged. No source review or
passing check authorizes a protected dispatch, publication or deployment.

When a repair changes `deploy/docker-compose.staging.yaml`, review its
complete diff and run `python -m pytest -q tests/test_staging_runtime_diagnostics.py`
before the long branch checks or any image qualification. Include this
suite even when the changed-file selector omits it. Keep the observer's
single source digest, independent test literal and `docs/deploy/STAGING.md`
aligned with the reviewed bytes. A source update grants no deployment
authority.

Freeze the current main base B and commit the reviewed controller as K with
the incumbent pins from B. Create its direct child W by replacing only the
controller pin in each of the CI and CD callers. Before dispatch, inspect
the published Git objects, both complete callers, the Frontend CI workflow
and the executable code they run with credentials. Check the accepted
Alertmanager image in all three base Compose files and the original
qualification (Q), support (S) and candidate (C) sources and artifact IDs.

When diagnosing an Alertmanager preparation timeout, count distinct
immutable Git endpoints and their raw response bytes in the retained
GitHub read evidence. Check both cache limits against that inventory.
The repair reader may reuse only verified commits, trees and blobs by
exact object ID within one reader. Recheck the deadline on every hit and
read PR state, refs, run attempts, jobs and artifacts live.

Use one reader across the protected first-parent interval. Keep at most
1,536 entries and 128 MiB of verified raw payloads. Fetch overflow live.
Measure the next ordinary PR after a protected squash in both CI lint and
shared CD. Reconcile each history budget with its cleanup, selector reserve,
step timeout and job total, including the trusted and checkpoint jobs on main.
Keep the standalone candidate and the producer and publication budgets fixed.

For changes in the old Alertmanager negative control, replay the verified
native report against the pinned image. Compare complete per-binary and
per-package findings, including severity and multiplicity. Keep live Docker
and retained archive profiles separate. Never apply a control reclassification
to the candidate or infer a clean scan from missing findings.

For the manual staging repair on `codex/ops03a-staging-dispatch`, verify
the unchanged #2507 producer, original jobs, archives and image selection.
Review the complete Git delta from the #2507 squash. Its technical commit
retains the previous pins and an empty `_OPS_REPAIR_TECHNICAL` declaration.
The direct controller child fills only that declaration with its parent SHA.
The next child changes only the two caller pins. Verify the authenticated PR
and independently designate those published objects before candidate-D.

For the Alertmanager compress control, verify Trivy 0.74.0's live Docker
report against the inspected old config and exact repository digest. Its
[artifact ID](https://github.com/aquasecurity/trivy/blob/v0.74.0/pkg/scan/service.go#L116-L143)
also binds the canonical repository context. Keep archive checks bound to
the config ID, even on a fresh scan. Exercise both transports before
qualifying another controller.

Ordinary publisher repairs use the maintenance files listed by
`_PUBLISHER_REPAIR_FILES`. At least one controller file must change.
For #2508 on `codex/caddy-retained-ordinary-consumer`, bind the one reviewed
publication-test query replacement to its regular Git blob pair and the changed
Alertmanager helper. Compare the complete live B-to-K and historical B-to-W
path sets at their respective checks. Reject a CD recovery change without both
reviewed compiler files. An older W may differ only by the verified controller
pin when its K retained the original CD caller. For the #2513 publication, enumerate
main CD dispatches at its authenticated squash without a status filter.
Require the original successful native run, publication job and retained evidence.
Earlier generations keep their existing lookup.
The post-CAB Prometheus repair has a separate exact path set. Its history
check binds the previously published controller, caller and native harness
before accepting corrected material. A change confined to documentation or
the generated baseline cannot establish a distinct correction.
Account for both endpoints of a rename and preserve regular file modes.
For `.secrets.baseline`, preserve configuration, verification state,
fingerprints and multiplicity. The hook can update line positions and its
timestamp. It can retire the two old public deploy checksum fingerprints
when the checked wrappers replace exactly those base-helper pins.

For `codex/stabilize-main-docker-proxy-20261204`, the initial Prometheus
controller C directly follows the published callers `9b0a3e9d`. Its reviewed
P0, P1 and selected P2 precede the final technical commit. Verify the
whole change from base `828b2826`, the exact corrections from the published
callers, and the reviewed blob inventory. Compare the complete build, CI and
CD workflows with the nine reviewed ShellCheck corrections. The technical
source preserves the base Alertmanager controller pin in CI and CD. The next controller
commit only fills the single empty `_STABILIZATION_TECHNICAL` declaration
with the technical commit SHA. Its direct child replaces the base pin once in
each of CI and CD. Recheck the original Q/S/C artifacts, image and base Compose
files. Inspect the complete corrected material and obtain its independent
owner designation before publication. The original preparation added the npm
batch record. In the current main-to-technical inventory the npm and filelock
security records are the two added regular files. Only the filelock record is
added from the first prepared source to corrected K. Other governed paths keep
their original file modes.
The Alertmanager path check uses the authenticated PR number to select #2513
before requesting its frozen branch and base. Other PRs on the same base keep
their existing validation and API requests. The shared Caddy and Alertmanager
material check requires the designated number and branch together.
The native jobs check their actual
published inputs. A later integration with #2491 needs its own base, source,
caller and publication checks.

For the #2513 corrections after callers `66bb4cf2`, verify the original
qualified Prometheus selection and the original Alertmanager material at
those historical callers. Check the intervening glibc, Sourcery and official
Bookworm package changes against their individually reviewed commits and
complete trees. Retain the successful image qualification and review
evidence for the new material. Restore both complete CI/CD templates from
the historical controller in the dedicated two-file preparation commit.
Record the final reviewed technical commit in its direct controller child,
then render both callers from that controller. Independently inspect the
actual Git objects and designate the new controller and both callers before
protected publication. Verify current evidence and artifact expiry before
the first candidate-D dispatch on the published callers.

The Caddy contract uses 3,000 shared admission seconds within the 265-minute
default job budget. Admission pays for the initial history check, the
delegated projection and both late source rereads in the build path.
The other phases retain their individual limits.
An explicit `CADDY_CONTRACT_TIMEOUT_MINUTES` must cover the complete
phase ledger. Check the actual run's setting before the first release.

For the #2513 change after `bcb09710`, validate that historical caller
pair through its original controller. Bind the next technical commit to
the reviewed Excon update, admission budget and exact corresponding
checks. Verify both caller templates and designate their new controller
under the existing publisher procedure. The original #2513 Caddy run
`48777370305` reached its admission deadline before the build step.
The subsequent source uses its own initial candidate-D dispatch and
retained result.

The maintained Caddy compiler in #2513 carries five signed Alpine packages
from the existing offline producer. Verify the exact OCI archive on the
runner before executing the compiler, then pass the same verified OCI layout
to BuildKit. With the shared Prometheus helper changed, qualify the new exact
source through T, P1, source and package checks, and the image pair before P2.
Retain the prior native runs with their own completed source identities.
After the first trusted-main push, the CD compiler step verifies the
introducing squash, the original successful Caddy candidate and selected
Prometheus evidence. Verify the compiler's immutable digest by pulling it
back before building the Caddy runtime image.

The first maintained Caddy dispatch `48953163173` qualified the compiler,
then stopped before the build. The nested Trivy installer deleted the
tracked scanner policy by checking out into `trivy/`. Install the same
digest-verified Trivy release under `RUNNER_TEMP`, and set both Caddy scan
actions to use it. Preserve the checked-out policy and clean-source gate.
Review the exact scanner correction and its caller reset as a direct
successor of the published W3. Retain the verified P24 Prometheus inputs
and original artifacts. A new candidate-D uses the corrected caller
identity and repeats native Caddy qualification.

The isolated scanner dispatch `48976215907` qualified the compiler and
stopped before the build when the authenticated prebuild reread exhausted
the shared admission budget. Review the exact budget correction against
the published scanner successor. Use the same scanner, verified image
selection and original Prometheus artifacts. The corrected caller
identity runs its own candidate-D using the existing protected flow.

The original W6 candidate `48993046020` built the exact image and failed
the strict runtime decision on eight HIGH records. The operator admitted
those exact occurrences from artifact `16625951801`. Keep the W6 result
and compiler bytes. The next Caddy source uses the same maintained compiler,
the existing separate x/net observations, the terminal compress 1.20.2
replays, and the five Alpine runtime package floors. Use the original
provenance and actual native observation requirements on the new source.
The [Caddy runtime repair](../docs/security/MAIN_RECOVERY_1_CONTAINER_PUBLICATION.md#december-12-caddy-runtime-security-repair-for-pr-2513)
owns the exact fixes and source proof. Retain the selected P24 Prometheus
producer bytes and their prior verification.

The #2513 Alertmanager readers after callers `a9c1bce5` share bounded
transport reads of same-repository Git commits, trees and blobs by full
object ID only within each preparation. Run the complete route and path
checks twice under the same 600-second budget. Re-read live refs, PRs,
comparisons, Actions records and retained artifacts during the later
checks. For that historical reader generation, keep the original Alertmanager image
and Q/S/C inputs and the selected P24 Prometheus inputs. Verify both readers against the newly
designated callers and keep the earlier timeout and Caddy results with
their original callers.

For the Prometheus image security successor of `cbc3f50d`, preserve
the reviewed 0.60 and 0.62 x/net lock sets as historical inputs. Replay
them before the sole new `github.com/klauspost/compress@v1.20.2` action.
Require the complete exact terminal module transition and the bound
build information for both commands in both images.
Keep the original fourth-generation tool, source, package and image
results in the protected history. Use one new ORAS qualification, the
ordinary exact source and package checks, and one new image pair before
selecting the new output. Qualify Caddy once after the final controller
and caller selection. The original Alertmanager subject and Q/S/C
artifacts identify the preceding selection through `5fd5c2cf`.

### Monitoring image and checkpoint verification

For the protected staging controller, run the installed Prometheus reader
with the absolute manifest under the verified deploy root. Bind all six
service names to their exact five references. Before recording an attempt,
check the PostgreSQL tag's single supported platform descriptor and hash
the raw selected child bytes against its size and digest. Verify the
config descriptor separately. Keep registry authentication in the apply
phase only and repeat the timer-window check after the network reads.
Exercise this path with isolated fixtures in
`tests/test_staging_manual_workflow.py`. A consumed receipt stays consumed.

Before a long check on a fresh VPS receiver, follow the
[remote preparation procedure](../docs/dev/REMOTE_DEVELOPMENT.md#agentoperator-quick-path).
Check the selected controller in that receiver and use the development
wheelhouse built with the runtime, test and development locks. A squash
can omit the controller from the main history. A production client or the
server's vector extension cannot supply the Python test binding.

For the nightly full test suite, check the effective
`NIGHTLY_FULL_TESTS_TIMEOUT_MINUTES` Actions variable before diagnosing
a cutoff. Its default matches the main Python matrix. Compare job time,
setup time and native shard exits separately. The outer job includes
multiple waves, coverage and uploads. Keep the internal timeouts and
original test outcome when increasing the outer allowance. A larger
budget cannot establish that a run completed.

For a repair that changes monitoring inputs, reconcile Caddy, Prometheus,
Alertmanager and the pinned database in the same source inventory. Check
the actual command dependency lists and embedded versions, both users of
the telemetry verifier, all three Prometheus wrappers and the CI, CD and
Nightly callers. Keep every earlier attempt and original candidate bound
to its own generation.

For the OpenTelemetry repair on `codex/obs2a-rolling-staging-30d`, use
the [reviewed dependency changes](../docs/security/CVE-2026-128085-otel.md)
after the existing x/net and compress checks. Freeze the material with
no selected outputs. The direct control child fills only
`OWNER_2507_MATERIAL` with its real parent. Its direct child updates only
the Prometheus operands in the six callers. Use the existing tool stage,
select its actual output, then run `otel147-replay` and the read-only
package check before releasing the pair on the same source. Select only
the proven pair. Check the exact source and caller identities at each step.
Use the Docker ID admitted by the Prometheus consumer for the full native
scan. Preserve the HIGH/CRITICAL decision and reject the targeted advisory
at every severity across all three images. A severity-only pass missed it
in both Prometheus commands.

Before preparing a new controller, exercise the unmodified scanner output
and a valid finding for each distinct version format. For Trivy 0.74.0 on
Debian, join the binary epoch, upstream version and revision to match the
installed version. Keep the Go comparison exact. Check both the native
decision and the complete report. A control with only a synthetic advisory
cannot establish that an image contains that finding.

For the corrected #2507 generation, preserve the
[original tool and selection](../docs/security/CVE-2026-128085-otel.md#original-tool-history).
Verify the complete original attempt including skipped jobs twice.
Only executed jobs set the lower bound for the next release. Keep the
original selection in the Git history. Bind a new empty selection, the
direct controller designation and its six callers before releasing a
fresh tool. Only that tool can feed the new source and pair.

Alertmanager preparation on that branch requires the exact open #2507
head and the reviewed #2508 squash as base. The qualification, support
inspection and candidate builds are read-only with respect to the registry.
Keep the prior candidate and merged rebuild in the history. Publication
requires the independent protected-main trio, complete native controls
and immutable pullback. Budget all four publisher input reads and the
registry operations within the original deadline.

Before dispatching the publisher, check the effective Actions variable
`ALERTMANAGER_PUBLISHER_JOB_MINUTES`. Leave it unset for the 340-minute
default or use an integer from 340 through 360 inclusive. Stop before
dispatch on an unknown, nonnumeric or out-of-range override. Verify any
authorized correction at its source. Each of the two reads inside
publication has its own 1,800-second ceiling. Retain the registry budget
through the final package, tag and main checks. Never repeat a copy after
an uncertain result without reconciling the actual registry state.

Serialize protected CD dispatches. A skipped compiler job in an unfinished
run does not close its attempt. Check the terminal run, job and writer
step for every predecessor before compiler recovery. A new Frontend CI
run can shift a page during the Caddy history read. Only the bounded
prepend with matching prior rows permits a restart. Require two identical
complete inventories and reject missing, reordered or changed evidence.

### Go toolchain and module repair on PR 2508

Keep the authenticated Prometheus PR evidence selector aligned in CI and CD.
Its four-minute step reserves 100 seconds for GitHub reads, 120 seconds for
cleanup and 20 seconds for startup and exit. Check both callers against their
enclosing budgets and reject stale or oversized limits before creating output.

Use the [four retained inputs](../docs/security/CVE-2026-97044-go.md#frozen-scanner-inputs)
to reproduce all six HIGH findings. Preserve the failed compiler admission
on `a9a3dd441`. Retain #2513 as historical evidence. Its Alpine 3.23 overlay
cannot qualify the new Alpine 3.25 supplier. Use the [BusyBox correction](../docs/security/CVE-2026-124747-busybox.md)
for the three Alpine 3.25 compiler inputs and the separate Alpine 3.24
runtime floors. Only the build mode can download the three digest-pinned
APKs before the offline Docker build. Verify signatures with the pinned
supplier keys, preserve the APK world and normalize the klogd account date.
Use `scripts/ci/caddy_compiler/retained.py` for the current archive, manifest,
native image, container and publication checks. Reject an ordinary compiler
pin outside that profile. Keep the previous Caddy profile inside the signed
Prometheus producer unchanged for historical verification.

Verify the pinned amd64 image, package inventory and payload offline,
compare two fresh compiler exports,
and check the patched Go 1.26.12 tree, module locks and actual Caddy binary.
Reproduce the x/net 0.62.0 and compress 1.20.2 stages before selecting x/net
0.64.0 for each runtime. Both monitoring pairs require Go 1.27.5.

Keep qualification on `codex/caddy-retained-ordinary-consumer` at base
`81500b69`. Freeze the reviewed material with an empty Prometheus designation
and a prepared manifest with no selected outputs. The direct control commit
fills only `OWNER_2508_MATERIAL` with that real parent. Its preparation child
binds the CI, CD and Nightly callers and the three deployment wrappers.
Verify those exact edges and the independent owner designation before tool
dispatch. Select only the observed tool, then prove `xnet064-replay` and
the read-only package check on the same source before the pair build.
Select only the verified pair in the resulting manifest.

For the corrected Prometheus controller, keep the original tool run
`50035396882`, qualification `50068988606` and failed pair admission
`50073879673` in the census. The skipped pair produced no build.
Start from the published source `436aab93c` and repeat the designation
sequence above with fresh inputs and no inherited output selections.
For this generation verify that the preceding jobs all finished strictly
before the run creation, attempt creation and shared run start reported
by GitHub. Each clock must be no later than the relevant native job start.
The two creation fields can differ. Never infer a grace interval or use
a rerun to replace the original attempt.

For Alertmanager, bind `module-qualify`, `support-inspect` and `build`
to a single reviewed source. Verify each successful original run and its
artifacts before the next step. Keep Compose unchanged until the owner
accepts the actual candidate. Reconcile the three producers before fixing
the final controller and both caller pins. Qualify Caddy on the resulting
source and verify both PR readers. No preparation, candidate or historical
receipt authorizes registry writes. Apply the separate protected-main
publication and immutable readback checks before ordinary consumption.

For the selected #2508 candidate, verify the three original run and archive
pairs against the six source files, the OCI manifest and both executable
hashes. Preserve #2513 as the previous generation. Use the protected main
jobs only after confirming the #2508 squash, its single parent and the
tree of the merged PR. Keep all 22 prior build attempts and the #2508
candidate in the history for the next main build. The new main observations
must come from that squash before the publisher can use them.

The final technical commit binds the complete base-to-technical Git delta
by path, mode and blob, excluding only the checker that carries that digest.
The independently reviewed controller changes only the checker designation
to that technical commit. Its direct child replaces only the Alertmanager
controller pins in the two caller workflows. Verify the resulting paths,
including the generated baseline and tests, before candidate qualification.
The later review mapping has its own single-file validation.

For Python 3.12 diagnostics, compare the exact shard, exit code, time of
the traceback, JUnit and dependency identity before attributing a failure
to an adjacent test in concurrent output. Keep the complete legacy scan
and each independent restoration as separately timed cases. Run every
part of the absolute-binary scan against the same sorted inventory within
each worker. Keep the 300-second diagnostic and the parent watchdog.

### Alertmanager compress correction on PR 2513

The new generation keeps upstream 0.34.2. On the exact reviewed branch
`codex/stabilize-main-docker-proxy-20261204` and base `828b2826`, first
publish the preparation with the incumbent Compose files. Use only the
existing CD manual operations with the repository owner and the same
source SHA. Run `module-qualify` first. Verify the unique successful
qualification before passing its run, artifact and source to
`support-inspect`. Verify both original operations and their complete
artifacts before passing both triples to `build`. Reconcile the existing
build history and retain any failure before another decision.

Replay the original x/net 0.62 transition before updating only
`github.com/klauspost/compress` to `v1.20.2`. Verify the full 316-module
selection, immediate locks, online and offline inputs, and both binaries.
Keep negative control observations separate from candidate policy.
The December 13 negative control contains 16 HIGH findings, including
the two vulnerable compress occurrences, plus two MEDIUM CVE-2026-97054
records. Require the complete expected inventory. Reject every HIGH,
CRITICAL or secret finding in the candidate.

Select the actual candidate only after verifying its archive, reproducibility
and native evidence. Preserve the original producer's source identity and
the earlier publication history. Verify all three Compose references,
both deployment helper pins and the reviewed controller and caller commits.
Requalify Caddy against the newly designated source and verify both PR
readers. Keep the qualified Prometheus selection and its producer inputs
byte-identical. After squash, verify the first trusted main event against
its single parent and merged tree. Independently qualify, inspect and
rebuild on that exact main before the separately authorized `publish`
operation. Require immutable pullback and native verification before
ordinary readers rely on the publication.

On later trusted main pushes, the CD compiler check reads the raw immutable
manifest before the dependent Caddy build while the tracked recipe selects it.
If it cannot verify that manifest, stop staging and preserve the exact main
SHA, CD run and attempt, and native diagnostic.

The repository owner inspects the original introducing CD run and all known
attempts, the package and tag inventory, and the original compiler artifact.
For a separately designated incident, the owner can dispatch the existing CD
workflow on protected main with `caddy_compiler_recovery` set to
`v1:<squash SHA of PR 2513>:<original CD run ID>` and other operation modes
disabled. The introducing #2513 squash and original CD run remain the source of
the compiler, qualifications and writer history. Authenticate the merged #2508
repair and its exact final tree before checkout. Execute only that clean squash
in isolated Python. Revalidate the historical B/K/W grant, reviewed file pairs
and the exact recovery and staging scan changes. Protected inputs must match from the introducing
squash M (#2513) to the repair base and from the repair squash R (#2508) to
current main. Bind R's changed Rego policy and Prometheus helper to the reviewed
repair. Keep the original recipe and manifest unchanged. For both preparation
and verification, authenticate M's four producer files as private data. Use
those bytes for the original selection and copier payload. Never import the
historical helper. Refresh the helper digests in all three deployment scripts
when the current helper changes. Preserve the independent trusted CI/CD pins.
For prior skipped writers, require the original CD caller or the verified
repair caller on its authenticated lineage. Any uncertain writer start blocks
the first copy. Recovery has no staging or deployment steps.

The recovery job defaults to 75 minutes. An override must be an integer from
75 through 360. Its three 63-minute work steps share one 3600-second deadline
from preparation, bounded by both the monotonic start and native preparation
age. Keep 60 seconds for cleanup. Ordinary CD retains its 900-second budget.

Preparation and verification precede the dedicated writer step. A first
copy requires complete matching native observations proving the earlier
writer opportunities were skipped. A start or ambiguous state leaves an
absent digest on hold. An existing digest receives a read-only pullback of
its manifest, configuration and layers. A missing tag is insufficient to
authorize a write. Preserve observable aliases and stop on an inventory,
identity or custody mismatch. A failed incident with a possibly started
write stays on hold for the owner and separate review. Require a fresh
immutable subject read before staging resumes.

Use the existing Frontend CI manual action on the exact published W. The
authorized operator supplies `candidate-D` and the technical
`caddy_source_sha` operand `repair-v1:<W>:<binding SHA-256>`. Derive the
operand with `publisher_repair_input` on the independently inspected PR,
B/K/W, Q/S/C, candidate ZIP, manifest and selected action. The owner-account
event, job and original inputs identify the technical invocation. Read the
original attempt-one job when a later rerun exists. Before starting the
build, verify that the remaining work through upload and cleanup fits the
job deadline and finishes before both the 24-hour dispatch expiry and the
earliest actual expiry of the original Q/S/C artifacts. Check the runner’s
effective artifact retention against that source horizon before the build;
the uploaded artifact’s actual expiry supplies the final confirmation.

A build start spends W’s build allowance. If the build starts and the run
ends without a qualifying retained artifact, preserve the failed job and
stop build attempts on W. If the upload succeeded and the bounded metadata
readback exhausted its attempts, that native attempt has failed. A later
matching artifact ID and digest provide diagnostic evidence only. A new
build requires a reviewed material correction and a distinct dispatch input
bound to the new W. When admission stops before
the build starts, preserve the skipped build step and diagnose the failed
condition before another invocation.

After successful artifact verification, both CI and CD accept the original
`pull_request.reopened` event. To start the reads on unchanged W, close and
reopen the same unmerged PR with its topic branch intact. Verify the PR
number, open state, W and main base after reopening. Check the new event’s
creation time, attempt, job and completed steps. The 24-hour window starts
at the original dispatch creation. To renew on unchanged W, wait until the
prior window expires. Derive a new `caddy_source_sha` with
`publisher_repair_input` for action `contract`, and issue a new Frontend CI
dispatch with `caddy_action=contract`. Verify that GitHub created the new run
at or after the previous expiry. The import requires the original qualified
D, its digest and the full matching Caddy input inventory. A repair
uploads one prepacked `caddy-contract-evidence.zip` and checks GitHub’s
artifact ID, size, SHA-256 and expiry. The existing by-ID downloader extracts
its original member paths. The original Q/S/C expiry times bound the period
for which the retained subject is available. Historical
qualification requires the original CI and CD reads before expiry and merge.
The direct mapping-only successor is eligible under the same source checks.

## Owner-released Prometheus generation

For the initial #2513 generation, the repository owner inspects the complete
controller C, P0 source, both caller workflows and their privileged inputs
before exposing them. C directly follows the previously published #2513
callers. The P0 commit changes the two CI/CD Prometheus control bindings
(commit, regular Git blob, byte length and SHA-256), the matching single
Nightly test-preparation commit and the prepared manifest. Verify the four
files together in the prepared-phase rehearsal. Each of C→P0, P0→P1 and P1→P2 may include one
intermediate commit changing only the regular `.secrets.baseline` blob when
the stock scanner updates public manifest fingerprints. In that case stage
the generated baseline in its own commit immediately before the actual
selection commit. Compare both manifests and their baseline records across
the two commits. If the scanner requires no update, the stage commit is the
direct child. Keep the six pre-existing reviewed dispositions, configuration
and every unrelated row intact. The PR number, source ref, base, controller,
P0, current source, and four-file input digest must identify that reviewed
generation. The owner holds exclusive ref and dispatch custody until GitHub
selects each exact source. Reconcile an uncertain send against the original
run before any further action.

The #2513 validator repair preserves two successful native T originals
`47536098669/1` on `94357c124634d740a5e78636f6aefcf638d4b3ce` and
`47589524794/1` on `2a4ea442646a14f81d330c249d58be4c60ace16b`.
The new K descends from the second prepared source and changes the helper
substantively after excluding the previous designation literal. Fold the
review corrections into K, restore the six exact caller prototypes from the
first P0, and keep the prepared manifest bytes with null selections. In the
direct helper-only child C′ fill the single empty `OWNER_CORRECTED_MATERIAL`
with K's full SHA. In the direct child P0′ render the three Prometheus
workflow operands and replace the single
`PROMETHEUS_CONTRACT_HELPER_SHA256` assignment in each executable deploy
wrapper with C′'s helper SHA-256. Preserve the Alertmanager digest and all
other wrapper bytes. Review the published P0′ and verify its four-file digest
before the single owner-authorized T for this repair.

The complete original census preserves both historical T jobs and artifact
identities in chronological order. A successful new T supplies the P1′ tool
for the actual new generation. Before sending it, exercise the P1 and P2
stock detect-secrets baseline transitions and validate the prepared source,
with independent evidence for native job and publisher entry points. The
stock Base64 row is bound only to the complete public #2513 branch reference
in its validated retained-tool executor slot and, at P2, the pair executor
and producer source slots. Deduplicate its typed fingerprint, verify an
eligible physical line on both sides, and preserve existing scanner
configuration and findings. A projected P2 belongs to rehearsal evidence.
On a direct corrected selection edge, authenticate the unchanged baseline
and verify its rows at both actual manifests. A separate baseline companion
still requires a valid changed row inventory. The stock scanner runs on
the exact transition independently.
Before dispatching Q, read the P1′ selected artifact ID from GitHub and match
its name, archive digest, canonical API and ZIP URLs, live expiry, repository,
branch and source SHA to the corrected T run. Retain the readback alongside
the selected manifest. Release Q on P1′ in a later UTC second than successful
T job completion, observing the original T run’s terminal success separately.
Release B on P1′ only after observing successful Q run and both required jobs.
Its release second must follow the later Q or package job completion second.
Preserve the two historical T successes and the new original in evidence.
A failed or ambiguous original consumes its slot pending reconciliation. The
remaining allowance covers one
replacement ORAS compile, one Q with package qualification and one B pair
with four compiles across two images. An owner-eligible dispatch uses the
reserved run title even when GitHub never reaches a worker.

After P2′, recompute the 54-path SHA-256 over sorted compact JSON of regular
Git blob IDs from the actual selected source. The exact filelock source set
includes its separate security record, the sole added regular file from the
first P0 to K. The main-to-technical delta has two added regular security
records, the earlier npm owner and the filelock owner. For the published
preparation `5fc71810`, its selected P2 has a direct technical child with
five modified regular files: the runtime-dependency checker and its test,
this instruction file, the main-recovery security document and the Prometheus
validator test. A generated baseline companion retains its existing checks.
Before the technical commit, set `_STABILIZATION_CHECKPOINT_P2` to the
actual selected P2 SHA. Read all 54 Git blob IDs from that P2, including
the pre-correction security document and Prometheus test. Record their
complete compact sorted projection in `_STABILIZATION_SOURCE_DIGEST` and
the matching inventory test. Hash the final reviewed bytes of the three
non-self files with `git hash-object` and fill their three exact
`_STABILIZATION_CHECKPOINT_BLOBS` entries. The complete P2→technical
delta authenticates the original and final blobs for the two replaced source
members. The previous two-file technical form remains specific to its earlier
preparations.
Independently check the five existing PR-2494 N7 coordinates and their deadline.
Fill the actual technical SHA in the next checker-only commit, then update
both Alertmanager callers together. The original C remains the historical
baseline reference.

For later generations, dispatch the same registered workflow on protected
`main` at the exact current base M. The owner supplies the same-repository
open PR number and its separately reviewed material P. The trusted checkout
and signer remain M. The four nominated Git blobs enter a separate data
directory. The current finite constructor requires complete equality of its
executable helper, workflow and recipe with the admitted control; a change
to those executable inputs needs its own reviewed control before using this
main-dispatched path. Before Q, perform the same selected-artifact readback,
using T’s actual protected-main executor SHA and ref for its native workflow run.
There is no per-PR list for ordinary new nominations.

Before sending **each** T, Q or B, use the absolute physical path and exact
commit of the independently verified, clean operator checkout, and the absolute
path of its approved Python interpreter. Verify these values independently
of the nominated PR. Maintain exclusive custody of that checkout and its
interpreter. Before using the authenticated read-only context, verify the
checkout contents and imported code against the reviewed source. Supply a
fresh task-owned directory under an existing private directory.

```bash
(
  set -eu
  cd -P -- "$verified_control_root"
  test "$PWD" = "$verified_control_root"
  read_control_git() {
    /usr/bin/env -i PATH=/usr/bin:/bin GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null \
      /usr/bin/git --no-replace-objects -c core.fsmonitor=false "$@"
  }
  control_head=$(read_control_git rev-parse HEAD)
  test "$control_head" = "$verified_control_commit"
  control_status=$(read_control_git status --porcelain=v1 --untracked-files=all)
  test -z "$control_status"
  "$verified_control_python" -I -S "$verified_control_root/scripts/ci/prometheus_source_image.py" \
    --operation owner-preflight --work-dir "$preflight_work_dir" --timeout-seconds 360 --cleanup-seconds 30 \
    --owner-pr "$pr_number" --owner-binding "$reviewed_binding" \
    --owner-stage "$stage" --owner-source-ref "$reviewed_full_source_ref"
)
```

Use `tool`, `qualification` or `pair` for the stage. This read-only command
binds the authenticated owner, unique open PR, expected live ref and source,
and current protected base. A mismatch stops that nomination before dispatch.
Between this read and GitHub accepting the dispatch, the operator retains
ref custody and checks the complete stage history. A protected-main advance
between ordinary stages ends the old nomination at that stage. Preserve
spent attempts and prior evidence for a separate decision. Other work on
main can continue. Observe terminal original workflow success alongside the
required jobs. Use the stable native job `completed_at` times for release
ordering, including the Q package job before B. A missing time or terminal
result blocks that release. GitHub's run `updated_at` is mutable.

Before Q or B, run the independently reviewed checkpoint with the same verified
checkout, explicit interpreter and fresh task-owned directory. Start Python
with isolated mode and site initialization disabled. Invoke the checker by its
absolute script path. It validates the physical working directory, interpreter
and checker location before adding the verified project root to the standard
library import path. This avoids resolving the checker or its helper from
the nominated checkout. The checkpoint reads live source and stage scope,
reads the predecessor evidence twice, compares the two observations, then
rechecks the live source before emitting public inputs.

```bash
(
  set -eu
  cd -P -- "$verified_control_root"
  test "$PWD" = "$verified_control_root"
  read_control_git() {
    /usr/bin/env -i PATH=/usr/bin:/bin GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null \
      /usr/bin/git --no-replace-objects -c core.fsmonitor=false "$@"
  }
  control_head=$(read_control_git rev-parse HEAD)
  test "$control_head" = "$verified_control_commit"
  control_status=$(read_control_git status --porcelain=v1 --untracked-files=all)
  test -z "$control_status"
  "$verified_control_python" -I -S "$verified_control_root/scripts/ci/check_docker_runtime_dependency_surface.py" \
    owner-pre-send --control-root "$verified_control_root" --control-python "$verified_control_python" \
    --stage "$stage" --pr "$pr_number" --binding "$reviewed_binding" \
    --source-ref "$reviewed_full_source_ref" --work-dir "$new_check_directory"
)
```

A running Q workflow blocks B even when both native jobs already report
success. Only the existing authorized operator sends the separate dispatch,
under exclusive custody, after a successful current readback. Reconcile any
intervening source or history change before acting.

Use only the existing T, Q and B modes. Supply the canonical positive decimal
`prometheus_pr`, the explicit full `prometheus_source` and
`prometheus_control`, and `prometheus_binding` as
`v1:<base>:<control>:<P0>:<source>:<raw inventory SHA-256>`. The inventory
maps each of the three producer paths and the image manifest path to its
byte length (`bytes`) and lowercase SHA-256 (`sha256`). Canonical JSON uses
sorted keys, UTF-8 and compact separators. Verify it against actual immutable
Git objects. Inputs and the native run title identify an invocation. The
owner's real release and the original authenticated run supply its authority.

The nominated T, Q and B jobs have fixed 65, 60 and 220 minute ceilings.
Verify those effective ceilings and that 360 seconds for native binding plus
30 seconds for transport cleanup fits each eight-minute admission step.
The B job also reserves a separate eight-minute source binding before SPDX
signature. Ordinary operations retain their original workflow budgets.
Owner stage caps cover validation and transport headroom only; all compile
counts and the two 3600-second build limits remain independently enforced.

- P0 is prepared with null tool, candidate and selection. Release T once for
  the independently reviewed P0. The resulting coordinates include the native
  `owner_execution` record with the original executor head, executor ref and
  nomination. Recheck its archived bytes and native job.
- The P1 selection commit changes only the canonical image manifest by
  selecting the actual successful retained T. The owner inspects P1 and its
  input digest before releasing Q with `xnet062-replay` and its existing
  read-only package companion. Release B once on the identical P1 after both
  prerequisites have succeeded. Its two image builds and four compiles use the
  existing finite native budgets. Automatic retries are zero.
- P2 selects only B's real outputs and retained provenance. In the selected
  producer record use the actual source P1 and its PR ref, and preserve the
  report's independent executor head, executor ref and nomination under
  `owner_execution`. The original OCI and SPDX attestations are retained; the
  signed SPDX predicate binds the run and immutable image to the nominated
  raw source and the native signer. Legacy receipts retain their exact
  historical interpretation. A missing, expired or conflicting original
  result blocks dependent use.
- After P2 on #2513, freeze the complete final reviewed technical material,
  fill its actual Git SHA in the checker-only controller commit, and render
  the two Alertmanager caller pins in its direct child. Qualify the final
  Caddy candidate only for its newly designated source. A later ordinary
  one-file mapping closeout, merge, main promotion, pullback and deployment
  each require their existing separate checks or decisions.

## Retained Alertmanager consumer admission

- The common AM inventory recognizer requires explicit dynamic or accepted-live
  proof mode and upstream profile. Dynamic proof carries both authenticated base
  and both native buildinfos. Accepted-live proof carries neither and must join
  the exact configured source/profile and complete static oracle before effects.
  Current native selected-consumer checks require the full observation, root
  inputs and UI inventory; historical fallback requires the exact historical subject.


- The same source owner retains the original Q/S/C10 lineage and separately
  admits only actual qualified current outputs. Keep original
  producer PR/ref/run/attempt/job/source/artifact and all content hashes intact;
  the explicitly admitted receiver has its own event/ref/head/base checks.
  Original C10-to-donor ancestry must never be invented in the receiver graph.
- Current source rebuilds require explicit coordinator/owner admission through
  the existing manual Q/S/build stages. Keep current compiler inputs separate
  from immutable historical receipts. Resolve actual unique same-source Q/S
  before starting the finite image build; unset output selection remains HOLD.
  Preserve the complete spent invocation history and never infer native totals
  from job names or renew a compiler budget through a consumer.
- AM COPY assembly uses its fixed epoch zero, consistent with the binary BuildDate.
  Normalize only the fresh seven-file context, empty storage directory and root,
  and check exact membership, type, mode, identity and mtime before and after assembly.
  Before accepting a subject required to match a later full H rebuild, prove two
  independent fresh native COPY assemblies preserve the original base and produce
  identical complete config/history, graph, blobs and canonical archives. Synthetic
  graph fixtures and equal binaries alone leave that reproducibility unproved.
- The existing native AM entrypoint defaults to `selected_consumer`. Its explicit
  `--alertmanager-producer-image` option belongs only to the source producer and
  requires an observation. It runs all image controls and emits a distinct
  producer marker/scope/status; it never configures accepted selection or claims
  Compose, consumer, merge or publication readiness. After real outputs are
  independently selected, the ordinary consumer must run the full canonical
  Compose/native path. Missing/unknown/mixed scope evidence fails closed;
  historical C10 full evidence remains historical only.
- Current support transport binds every uploaded API file using the existing
  file-inventory producer plus the complete native footer. Reject extra/missing
  members; do not reuse a historical total ZIP count for a changed producer.
  Keep scanner/database epochs and their exact negative inventories separate.
- Validate each retained Alertmanager build and publication ZIP against its
  producer's file and directory inventory. Count unique parent directories
  and the footer in the producer limit. The ordinary reader verifies every
  member of each original ZIP before using its observation and native results.
  Exercise the publication and its referenced build together under the
  original deadline. Keep the support archive and Prometheus checks scoped
  to their own formats.
- Require current six-file regular Git material and five separately reviewed
  controller templates before native rendering. ROOT creates real commit C,
  independently reviews/designates its exact bytes, then pins its known full
  SHA in H. One ordinary push may contain C,H; authenticate remote C/live H
  before protected execution. A hash or publication does not supply review.
- Preserve initial receiver, genuine first-main and ordinary published cases.
  Ordinary readers require an actual positive publication predecessor, never
  tag existence or retained-image fallback. Manual publication is a separately
  authorized operation; code adoption/merge does not prove publication.
- For the Alertmanager ORAS copy correction, bind the sole PR for
  `codex/alertmanager-oras-copy-fix` to the actual #2501 merge and the
  independently reviewed controller and callers. Run the full native checks
  against the retained subject before merge. Qualify the merged source, build
  the candidate, then publish it with ORAS `cp --to-registry-config` and read
  it back by digest with `cp --from-registry-config`. Record an existing-tag
  pullback separately from a successful new copy. The #2495 reader requires
  the successful trusted-main publisher and its complete native evidence.
- Validate complete original source/payload/OCI/config/ordered-layer/diffID,
  binary/probe/CA, tool/DB and positive/negative scan inventories. Historical
  scanner evidence is separate from the required fresh supported scan. Failed
  scans or incomplete negative reports cannot prove rejection success.
  Live image verification derives the admitted producer epoch once and forwards
  it consistently to candidate and control validators; test actual caller
  propagation and retain target-ID rejection independently of scanner severity.
- Finish authenticated preparation and bounded credential cleanup before the
  secret-free native child. Preserve aggregate deadlines, shorter parent timers,
  held-FD capture and WNOWAIT process ownership, complete statuses and owned
  cleanup. Incoming bundle data never chooses the installed project context.
- The corrected candidate has an exact empty CVE policy. Old selected or running
  bytes retain their original expiry, including selected-new/running-old cases.
  Absent/stopped/off-profile controls never activate or stop a service. Candidate
  edits are not native acceptance, effective retirement or deployment.

## Official Prometheus image selection

- `deploy/prometheus/image-manifest.json` is the sole v3 image record.
  `source_prepared` admits producer preparation only; ordinary image consumers
  must reject its null selection/candidate. `candidate_selected` requires real
  retained output coordinates. Do not manufacture output digests or future SHAs.
- The existing `prometheus_source_image.py` owns the finite declared recipe,
  typed input projection, retained OCI/Docker archive checks and event admission.
  `deploy/prometheus/Containerfile` is declared data, not executable Dockerfile
  syntax. Keep vendor base layers intact and append one deterministic payload;
  Docker's native import/copy observations own physical alias conformance.
- Manual `prometheus-source-qualify` remains metadata-only. Separately admitted
  `prometheus-oras-qualify` compiles one same-source ORAS tool with unchanged
  upstream locks. It must prove the exact command graph, compiler/buildinfo,
  full scanner inventory and synthetic native format before tool selection.
  Never substitute the affected upstream prebuilt binary or rebuild the tool
  during a Prometheus pair or promotion.
- The finite PR #2494 x/net 0.62 successor is `P0 -> T -> P1 -> Q -> B -> P2`.
  Complete all helper/workflow/recipe inputs at prepared P0, with retained tool,
  selection and candidate null. T is one separately released tool operation.
  P1 is a distinct same-PR descendant changing only the tool's actual retained
  coordinates in these governed inputs; raw helper/workflow/recipe and the
  tool's own-output-free projection must remain equal. Q and B share exact P1.
  Q uses the current compact-18 native evidence reader; historical 0.60 evidence
  retains its separate identity. B requires the whole Q run, including the
  independent GHCR package companion, to have succeeded. P2 selects actual B
  outputs as a later same-PR descendant; prepared inputs never authorize consumers.
  The early T API check and ordinary precompile check call the same existing
  admission owner. Early admission uses setup reserve within the existing job
  cap, never a success token or renewed compiler allowance. Q closes its private
  API context before source acquisition/native subprocesses. Unknown hosted
  root correspondence stops B; archive paths cannot select trusted expectations.
  For the 2026-11-09 replacement, preserve the first 19 spent rows plus T
  `42510229545` and both jobs of Q `42619126214`. Authenticate one new T
  (at most one ORAS compiler start) before selecting its output on P1, then
  one new Q and its read-only companion before the single transferred B pair
  on that exact P1. Keep the existing two serial image and four binary-compile
  limits and every original deadline. The security owner records the exact
  [spent rows and stage limits](../docs/security/MAIN_RECOVERY_1_CONTAINER_PUBLICATION.md#pr-2494-p062-protected-producer-preparation).
  A predicate match, fixture pass or source commit grants no external dispatch,
  registry write, retry, merge or release authority.
- An explicitly selected `tool_prefetch_predecessor` is historical evidence,
  never retry approval. The singleton selector covers only its original history;
  the exact two-history selector also binds the second failed offline-metadata
  phase independently to its own source, raw native records and owned cleanup.
  The exact three-history selector separately binds the third postcompile layout
  failure, its immutable Tool=1 start and original admission cap1. Retain all
  three failed/spent jobs. The historical one-compile addition permitted
  aggregate Tool1 used/max2/one remaining; no selector grants dispatch authority
  or another automatic attempt. Ordinary retained
  tool/candidate readers remain success-only. Preserve pre/post prefetch locks,
  modes and source inventories, plus diagnostic errors alongside primary failures;
  missing historical post-state remains unknown. Publish and review the correction
  before any separately coordinated recovery dispatch. A newly admitted current
  compiler operation must account for every prior successful and failed native
  start through the existing history owner; historical selector allowances do
  not grant another attempt.
- Manual `prometheus-source-pair` permits exactly two serial logical image
  builds, each containing the two named commands and bounded to 3600 seconds.
  Use independent empty source/cache/output areas, no automatic retries,
  no local Go compiler and no BuildKit Prometheus producer. Invocation history
  is nonrenewable when inputs change. Complete the raw helper and `build.yml`,
  including SDK and backend export seams, before spending the pair.
- A manifest-changing original producer PR consumes only its authenticated
  same-repository retained artifact after full raw producer/input equivalence
  and source ancestry within that PR. An unchanged-manifest helper change with
  unchanged build/recipe reauthenticates the original merged source separately
  from receiving-main ancestry; historical code remains data only.
  A new main selection additionally binds the actual squash and final PR head;
  the PR producer is not required to be an ancestor of the squash commit.
  Unchanged published components use the immutable subject and a positive
  publication predecessor. Missing publication is a hold, never a pull fallback.
  The trusted CD caller has a separate finite publication wait using these same
  recognizers, with GitHub read credentials only and owned cleanup before the
  unchanged consumer starts once. The consumer reauthenticates independently;
  the wait result is not an admission receipt. Effective job timeout must cover
  wait, consume, both cleanup allowances and the scan/runtime reserve. PR callers
  do not execute this wait. Its deadline does not guarantee scheduler completion.
- CI lint restores the exact workflow `github.sha` for every PR after the
  credentialed consumer and control-checkout cleanup, before Python setup or
  pre-commit. Preserve its untracked selection evidence with `clean: false`,
  retain full history and nonpersistent checkout credentials, and verify HEAD
  against `GITHUB_SHA`; do not relax the dependency evidence resolver.
- Main-only promotion reuses the retained qualified copier and copies precise
  OCI bytes into the existing public package; it never rebuilds or executes a
  candidate with registry credentials. Preserve original producer provenance,
  SPDX, immutable tag collision checks and byte-identical pullback. Existing
  promtool/runtime/security checks remain mandatory and suppression-free.
- Public package inventory admits at most 20,000 versions, with 1 MiB native
  capture per page and 64 MiB aggregate versions stdout. Read the count-derived
  short/empty terminal page, reject duplicate IDs and recheck complete identity
  and count. Failed reads, partial pages or tag existence never replace proof.
- Main promotion observes the same-run/attempt/head backend publish success
  before inventory. Pending transitions share the existing deadline (at most
  16 observations, 32 jobs GETs and 15 clipped sleeps); failed/regressing/ambiguous
  states reject. A terminal required publisher job stops waiting even if its
  aggregate run remains active; a later pending poll never resets the original
  deadline or falls back to an earlier attempt. Preserve the original safe
  diagnostic through both callers and owned cleanup. This does not prove global
  registry quiescence.
- A current source-image vendor refresh must bind the complete retained Docker
  export to qualification bytes before interpreting its graph or importing it.
  Reuse the existing tar member reader; compare every file and directory,
  including compatibility metadata, before the independent pinned layer graph.
  Historical receipts keep their original recipe/base identities. A current
  declared-only build plan gains its export descriptor only from validated support;
  an unset accepted output is HOLD, never a legacy fallback.
- Deploy readers execute only the separately SHA-bound standalone helper;
  incoming archives are material/data. Root merge, deployment, credentials,
  volume changes and observation clocks retain their existing authority gates.
- CI/CD PR image consumption must finish before PR-local actions, imports or
  native programs start. Acquire exact event-H material as data, then verify the
  pinned regular controller in the two workflows before each isolated execution.
  The first step reads the four regular Git blobs without credentials. The next
  uses the designated controller and GitHub read credentials to select a PR
  evidence route within 60 seconds. Publish only the route and event coordinates
  after owned private-state cleanup. Only the selected published PR route receives
  the ephemeral registry reader. Consume independently authenticates the same
  event, route and immutable subject before any registry login or native load.
  Remove the owned checkout before PR startup. Trusted non-PR CD keeps its
  positive publication wait and staging Environment registry reader.

### PR evidence selection and controller staging

The source owner keeps its existing 16-case classifier separate from evidence
selection. Only a same-repository open PR with all four raw source blobs equal
may use the shared authenticated publisher observation to choose historical
candidate evidence for a classified nonpositive state. A real positive publisher
takes the published path without candidate acquisition, even after retained
artifact expiry. API, identity, malformed-state, ambiguity and drift failures
remain errors; never catch them to select a candidate. Main and explicit published
claims retain the strict positive-publisher wrapper.

Before changing CI/CD callers, create and independently designate the real source
controller commit, then author its exact commit/mode/blob/length/hash pins. Source
tests read current material; fixed-controller workflow tests derive their oracle
from the actual pinned regular Git blob. Keep old caller expectations until the
pin successor exists. One ordinary push may publish both real commits; authenticate
remote controller/live head before protected execution. The new library selector
alone does not establish that a still-old fixed caller executes the correction.

Keep the registry login in its owned Docker configuration directory. Give the
Buildx raw-manifest command a separate private directory. Check identities and
finish cleanup before recording publication success. OBS2A receives the selected
route and runtime handle as explicit operands across its clean environment.
For a published subject, pass the verified raw OCI manifest on stdin and bind
the local Docker descriptor to it when the engine returns a manifest ID.
The loaded candidate retains its config ID and empty stdin.

For a protected Prometheus controller repair, verify the designated helper in
both complete workflows and all three deployment scripts. Preserve the accepted
Alertmanager subject and the original publication evidence. The existing
publisher-repair procedure binds its own controller and caller pair before any
protected operation. Record the terminal publisher result before using it as
the predecessor for CD.

The PR-only evidence-selection caller uses GitHub read credentials, no registry
credential, one bounded observation and owned cleanup. Consume independently
rederives the route and rejects disagreement; candidate acquisition rechecks live
PR coordinates after the payload before credential cleanup and native loading.
Image admission remains distinct from current native/security and actual main
publication/pullback obligations.

## Deploy-tool Python selection

The three deploy callers (`deploy_production.sh`, `deploy.sh` and
`QUICK_FIX_PRODUCTION.sh`) admit CPython 3.11, 3.12, 3.13 or 3.14 for their
standalone stdlib helper. This scoped compatibility set does not change project,
CI/container 3.13.14 or SDK interpreter/ABI tuples. An explicit absolute
`PYTHON_BIN` takes precedence; unsupported, non-executable or relative overrides
fail before helper loading or mutation, without fallback. Defaults inspect only
the four trusted absolute literals in the callers, including Homebrew's public
Python and managed 3.14 alias, and skip unsupported defaults. The isolated
`-I -S` implementation/version probe establishes compatibility input only, not
binary provenance or security admission. Do not discover Python through PATH,
cwd, virtualenvs, pyenv or another manager.

For a local caller check, pass the owning repository interpreter explicitly as
`PYTHON_BIN`; server operators may pass their independently managed supported
absolute interpreter. Preserve the SHA-bound helper/FD and trusted-tool versus
incoming-material boundary. Do not substitute an incoming archive's interpreter
or claim that passing this probe validates the application on Python 3.14.

## Native Docker image evidence

Before changing an image input or its verifier and after **every** advance of
`main`, identify the new head and its immediate predecessor. Inspect the
actual publication runs, jobs, conclusions and immutable pullbacks at both
revisions. In the existing task notes, record the backend, Prometheus,
Alertmanager, Caddy and PostgreSQL producers and each downstream consumer.
For each, identify its required source, caller, artifact, expiry, current
publication state and any missing prerequisite. Equal input bytes alone
cannot establish publication. Preserve earlier failures and pending results.

Distinguish a PR candidate, the first trusted-main publisher and ordinary
registry reads. Check that no producer depends on its own downstream success.
Require the backend publication before dependent Prometheus recovery. After
merge, verify each affected publisher and its consuming jobs on the actual
squash, including digest-bound reads and required native controls. If a
prerequisite failed, identify its owner and the specific recovery operation
before retrying.

For authored TypeScript under `frontend/src/` (except generated `api/schema.ts`)
on a same-repository PR to main, preserve the protected Caddy job. The only
admitted Frontend CI edits are the existing ESLint control script body and the
exact full-source lint step before Vitest with its matching package command.
Subsequent edits to that body preserve the command and all other workflow bytes.
The Git tree verifier checks the complete delta, including companion paths.
Review the executable changes independently before dispatch. Count a native
rename once and verify its two distinct regular authored endpoints as a
removal and an addition. For PR events verify the merge commit's ordered
main and topic parents and the topic tree.

After publication and authorization, the repository owner dispatches Frontend
CI on the PR branch with `candidate-D` and the exact material head as
`caddy_source_sha`. A build start spends that source across branches. Use the
original successful first attempt for the PR, its direct mapping-only child
and the matching single-parent squash. Recheck the live main tip at admission,
prebuild, final decision and before merge. For open frontend PR reuse,
repeat the authenticated PR, branch, main and artifact checks after both
downloads and immediately before import. Share the admission budget and
keep GitHub credentials out of the image load step.
If main advances, stop, synchronize
and qualify the updated material. After a prior closeout, preserve its regular
mapping unchanged in the two-parent sync with the advancing main tip as
second parent. Qualify that sync as new material before its sole mapping-only
update. For successive advances, verify each prior sync and direct update
back to the original mapping-only addition within the complete comparison
inventory. Require complete native build history across all manual run
attempts. Missing, duplicate or contradictory attempts block qualification.
For source-filtered runs, allow one forward lifecycle change on the same
identities and require two matching complete reads. Reject unknown events.
Only a confirmed skip proves a prior build never started. A skipped build
permits a failed prebuild check and diagnostic upload.
A manual frontend candidate-D with a skipped build must also skip import,
decision, compiler retention and its upload budget. Reject duplicate or
contradictory steps. At final reuse, compare every required native
step with the admitted attempt, including its number, result and interval.
Recreate affected publisher controllers and caller pins under their existing procedure.
For a landed PR verify the
actual squash parent against the push event. PR qualification grants no
publication, deployment or merge authority.

Before pushing Caddy source changes, compare the complete canonical Caddy input
inventory (paths, modes, byte counts and SHA-256) with the authenticated original
producer. On a mismatch, record the stale producer head, exact input delta, and
the next authorized same-source producer step and its owner in the existing
coordinator handoff. If no producer step is admissible yet, record the blocking
prerequisite and its owner. Keep source preparation on HOLD for Caddy until
authenticated same-source native producer evidence is available, and recheck the
handoff after any governed input change. For #2484 on
`codex/cab07c-eslint-pages-features`, #2495 on `codex/npm-braces-build-prerequisite`,
and the historical controller and ORAS corrections, dispatch `candidate-D`
with `caddy_source_sha` equal to the frozen published head. Subsequent publisher
repairs use the source-bound operand in the publisher repair procedure above. A build start spends that
head's authorization. Designated producer PRs and their main merges require
one original artifact from the same designated PR and identical governed inputs.
A same-repository verifier change may consume the original D from an independently
merged publisher repair. Update the verifier and the matching digest in both
deployment wrappers. The bounded receiver also admits the existing verifier test,
its operational instructions and ledger, and the direct per-PR mapping closeout.
The distinct PostgreSQL OpenSSL receiver on `codex/pg-main-openssl-20261215`
uses the same reviewed twenty-file change for Caddy and Alertmanager. Keep both
deployment wrappers executable and retain the actual base's Alertmanager helper
digest. Only the reviewed PostgreSQL blocks and two Compose image lines may
change in those shared files. Recheck the reviewed Git object pairs, including
the ledger and signed index, if the base advances. The optional native scanner
baseline must retain its projection, except for the exact three public staging
Compose fingerprints. Bind those rows to the actual old and new Compose SHA-256,
the full quoted value in the pinned observer and its two quoted halves in the
pinned test. Preserve all other settings and findings. Allow only a direct
regular mapping-only closeout. Bind the original PR tree to its first-parent squash
before using the later Compose templates. Neither ordinary receiver can
authorize a publisher dispatch.

Keep every Caddy build input identical. The current base's two controller pins
identify the merged issuer. Its original CI/CD reads, successful main import
and retained archive must bind the same original D. The receiver also verifies
the original run’s distinct retained compiler artifact, its qualification steps,
expiry, download digest and native identity. Use the main archive's
recorded run attempt, its successful native job and its timed upload. Attribute
each finalized artifact to one completed upload interval before excluding a
failed or cancelled upload. The decision must finish by the start of the
upload. Count only unexpired witnesses with successful native import steps.
Missing, unknown or ambiguous ownership or execution evidence
blocks the read. A failed workflow qualifies only with successful `changes` and
`caddy-contract` jobs and an independently failed `build-and-test` job in the
same authenticated attempt. The independently designated D still requires
attempt one. At acquisition and final recheck, the ordinary reader binds the
selected original D job and its raw ZIP to its successful upload and transport
verification, including when a later contract import renewed the read window. Check the earliest observed expiry of the retained main witness,
the original D and the live Q/S/C sources after acquisition and again after the
final receiver/base read. Equality at either check blocks admission. The original
24-hour window governs the historical CI/CD reads. Both PR and squash run the current native checks. Changes to
the Caddy checker or protected workflow controls use the designated
publisher-repair procedure. At prebuild, confirm the admitted PR number and exact source head. Stage the
verified tracked frontend files in a fresh private Docker build context so ignored
checkout files cannot enter the image. The historical #2494 designated branch
retains its manual route.

- Keep source content identity separate from Docker's native identity: requested
  reference or index, selected platform manifest, raw config, compressed layer
  digests and uncompressed diffIDs have different roles. Bind image inspection,
  the actual create/load operand and container fields through the exact qualified
  source graph and constructor. Never assume native `Id` is a config digest or
  admit it by digest-set membership or Docker version alone. Reports retain the
  true content-config identity; native operands remain separately identified.
  Read each retained legacy or current archive through its exact supported
  transport grammar and shared content checks; do not rewrite incoming bytes to
  manufacture canonical admission. Track the returned full container ID through
  prestart, terminal inspection and owned cleanup. A base-image observation does
  not qualify a product-load or BuildKit constructor.

- For a deployment check, keep the two pinned helpers in verified, sealed
  descriptors. Use the selected raw OCI roots from the original candidate
  archives. Do not fetch a new root during the installed-service census or
  execute an incoming helper. Match the running container to the inspected
  immutable image and check the historical Alertmanager cutoff with the
  profile both on and off.
- On the published Alertmanager manifest-ID path, export the exact image
  once. Verify every native member, scan the private OCI layout with the
  in-memory scan cache and recheck the export. Bind the scanner version,
  config, ordered layers, packages and findings. Preserve the original
  Docker operand for native execution. A scanner error or incomplete
  report stops the operation. Keep local loads, classic Docker reads and
  the historical negative control separate.

- The maintained Caddy standard-library correction uses the pinned compiler executable
  with a separate, exact private patched GOROOT. Preserve the original sixteen v3
  evidence members and the checker's closed twelve-member stdlib extension. Require
  the actual component baseline RED discriminator, positive controls and complete
  custom identities; counts alone and cached test results do not qualify a new source.
  Keep original and copied source inventories, separate fresh caches and post-build
  source checks. Final import evidence must name only the exact patched stdlib root.
  Source-local correction is not an official Go release or scanner-clearance claim.

- Bind each Caddy scanner subject to its immutable image, binary, module identity
  and full and HIGH/CRITICAL reports. Read the affected official binary as data
  from a stopped container using the pinned Go reader. Only the source-qualified
  patched candidate may serve requests. Verify static-D separately from ordinary
  HTTP forwarding and a successful normal WebSocket upgrade with both duplex
  frames. Retain the two role exits, bounded cleanup and shared RUNTIME budget.
  The selected upstream source and subject-specific scanner evidence establish
  the correction. Ordinary traffic establishes compatibility.
  See `docs/security/CVE-2026-116587-caddy-go-jose.md` for the source owner.

- Keep required vulnerable-control identity detection separate from mutable
  severity metadata. A reconciled rescore may admit only the explicit observed
  whole-report states in the existing inventory consumer; it must retain exact
  target/package associations, occurrence counts, epoch separation and rejection
  of unexpected HIGH/CRITICAL findings. Preserve raw reports and truthful counts.
  Parser acceptance alone never proves scanner execution or completion of the
  remaining native controls; a rescore grants no candidate waiver.

- Retired native families remain real Trivy conversion controls with retained
  findings. The full canonical `package trivy` / `import rego.v1` /
  `default ignore := false` file alone is expiry-free. Missing, unreadable,
  malformed or extra executable policies never inherit that exemption; active
  suppressions retain review and hard-expiry validation. Scanner/decode errors
  are errors, never successful negative controls or native-remediation proof.
  Keep the shared dpkg rule inactive. Only the reviewed backend image jobs
  may enable a private scan copy after checking the final configuration ID,
  installed packages and source extraction paths. Bind the build report to
  the same ID and use the attested backend digest for staging. A layer ID
  alone cannot qualify another image. Require a negative control for an
  unqualified image that inherits the same package layer.
  Keep the 122 retired controls separate from the temporary
  [dpkg controls](../docs/security/CVE-2026-91094-dpkg.md). Run the exact finding,
  individual mismatches, decoder negatives and UTC cutoff cases with the
  verified Trivy 0.74.0 and standalone 0.76.2 binaries. The standalone audit
  filters unfixed findings before the policy, so require the strict image
  scan and independent package and path checks. Remove the temporary rule
  on fix availability or expiry.

- Keep the client-only PostgreSQL SDK limited to configured password/SCRAM and
  verified TLS consumers. Unused GSS/LDAP features and their native package
  closure stay disabled; enabling them requires explicit scope and fresh
  source/SDK/library/physical/scanner/behavior evidence. Preserve public API
  names while rejecting unsupported required feature requests.

- The exact Psycopg C source operation belongs to
  `install_locked_python_requirements.py`; compiler and proxy-health consumers
  delegate to that owner. Separate verified archive/binary acquisition from
  actual backend execution in a supported Linux guest with kernel network
  isolation and no registry credentials, host HOME, configuration, socket or
  secret mounts. The canonical installer owns the exact four SDK tuples:
  x86_64 CPython 3.11/3.12/3.13 and aarch64 CPython 3.13. Reject unsupported
  interpreter/ABI targets before SDK reads, pip upgrade or wheelhouse creation.
  During SDK admission, validate the exact source-image pin, wheel tag and both
  extension ELF targets; aliases are not extra targets.
  Backend Make/devcontainer callers retain their Linux amd64 boundary.
  Dormant kernel interfaces require native DOWN flags and absence of external
  addresses/routes; interface names alone grant no exception. A successfully read,
  bounded ASCII IPv4 table may normalize to an empty inventory, including blank-only
  input. Interface/address and IPv6 checks still run; missing, unreadable, malformed
  nonempty, non-ASCII or oversized tables remain failures. Other packages
  retain binary-only admission. Consume genuine matching SDK wheels, never
  metadata-only resolver substitutes.
  Dedicated source/build-wheel prefetch operations reject explicit install modifiers
  before interpreter/proxy resolution; only build-wheel prefetch consumes a target
  Python option. Ordinary SDK install/prefetch/consume operations use the installer
  interpreter or its venv symlink and reject another interpreter before pip upgrade,
  SDK staging or wheelhouse creation. Preflight-only and upgrade-only modes retain
  their existing behavior; binary-only installs retain target-Python selection.
  Dedicated SDK builds reject an explicit target-Python option because the
  unchanged four-input build uses its loader interpreter.
- Dev Containers and Codespaces build the verified source context before the native
  SDK from a clean checkout. Keep the source producer free of credentials and
  export just the four manifest-pinned SDK archives. The SDK acquisition service
  uses the approved credential-free package proxy and its optional scoped netrc.
  The CLI `make dc-up` keeps host-side source preparation through the canonical
  fetcher. Keep automatic lifecycle hooks off the host and run
  `make devcontainer-bootstrap` manually inside the trusted container.
- `make dc-up` credential forwarding is explicit opt-in through
  `PULSEPLATE_NATIVE_SDK_NETRC_FILE`, defaulting to `/dev/null`. Use only a temporary
  read-only file scoped to the approved package host after reviewing/trusting the
  checkout; do not automatically forward or copy host `HOME/.netrc`, `_netrc` or HOME.
- Before closing a native SDK dependency migration, enumerate every governed compiled profile
  and real CI/local caller. Verify actual extras, matching SDK/platform handoff and the owning
  workflow tests; a selected-profile pass cannot establish complete caller coverage. Inspect
  the full Docker stage inheritance before reporting a missing library, and verify actual
  final-user calls after the build. CI native callers must select the matching SDK CLI in
  `/usr/local/bin` before distro tools when setup installs its shared libraries there.
  Keep corrected runtime behavior, required gates and bot
  dispositions ahead of closure metadata.
- AM producer qualification distinguishes the actual open PR source C from a
  rebuilt merged-main H. Bind H to the genuine merge commit and C separately to
  the PR commit inventory; squash merges do not imply C ancestry in H. Require
  the complete typed Git/index/worktree binding and separately measured host and
  generated inputs. Keep outputs outside the clean checkout, preserve historical
  starts, and require H's rebuilt subject to match qualified C before full native
  acceptance. Use the workflow-owned phase reservations and one retained cleanup
  allowance; neither a source subset, a marker nor a timeout number is acceptance.
  The AM publisher must close preparation credentials, run fresh strict security
  and full selected-H controls, then rebind real H/source/input/producer evidence
  before registry credentials and at most one copy. Preserve immutable pullback,
  final credential cleanup and complete post-copy native controls. Use one
  original publisher clock with downstream/cleanup reservations; never renew an
  expired API deadline or treat an existing tag as a proof bypass. Retain an
  observed write even if a later check fails. No H marker supplies independent
  C acceptance or authorizes a new subject.
- Container helper copies must preserve their `scripts/ci` repository depth and
  adjacent imports. Exercise the real CLI and its operation parsing from the
  actual copied layout before a build; command-text assertions alone cannot
  detect import-time repository-root failures.
- A native patch must change the expected source bytes before compilation.
  Check its exact resulting file digest and the unchanged remainder of the
  source inventory. A patch tool's successful exit alone is insufficient;
  Git object IDs and whole-file SHA-256 digests are distinct representations.
- `check_docker_runtime_dependency_surface.py --trivy-report` binds the finite
  native Trivy v2 image-report projection to the selected local Docker image.
  Trivy owns vulnerability decisions and JSON-to-SARIF conversion; report
  retention or structural validation never cancels the scanner exit status.
- A reviewed whole-source replacement may remove superseded patch inputs from an
  uncommitted qualification recipe before native proof. Keep every original patch
  obligation mapped in its existing security owner; achieved retirement requires
  actual native regressions. Reacquire candidate bytes through the canonical fetcher,
  never from review downloads. Source-review dates do not certify native/image output.
  Upstream source epoch and compiler/CA epoch are independent. Bind the source/UI
  archive pair through the existing canonical tuple owner and carry those root-input
  hashes into candidate/native observations; never infer upstream identity from a
  compiler flag or version-display prose. A maintained upstream whose module targets
  are already fixed must retain unchanged locks and an empty replay delta, not claim
  authored module upgrades. Absent new AM producer acceptance must HOLD without
  reusing an older accepted image.
- The Docker source-artifact fetcher rejects symlink/nonregular cache objects
  and non-real output-directory chains before reads or mutation. Keep source
  identity, archive filename, reviewed hash and literal Docker COPY aligned.
- PCRE2 production replacement uses only the exact reviewed PCRE2 tag and its
  pinned upstream SLJIT gitlink in the existing source manifest/fetcher. Keep
  old source records/dates and TLS, redirect, checksum and cache controls intact.
  Preserve shared 8-bit SONAME, Unicode and JIT; after pruning, exercise native
  PCRE2 and libselinux regex calls plus retained consumers under the final user.
- When replacing a packaged native library, verify the actual extension call
  and loaded replacement under the final runtime user after package pruning.
  Matching SONAME alone does not preserve required symbol versions; retain the
  consumer's version namespaces and reject real loader diagnostics.
  Package-record absence and a clean scanner report do not prove native linkage.
- For workflow shell adapters, exercise current-step and next-step environments
  in separate processes: exporting in the current shell and writing GITHUB_ENV
  are distinct operations. Cleanup must retain the same owned context and use
  successful native inventory rather than classifying arbitrary errors as absence.

## Merge-check execution budgets

- In `check_merge_ready.py`, merge-governance and review-disposition proof
  subprocesses share the existing 480-second bounded execution budget. Other
  gates and authentication/body-fetch operations retain 120 seconds. A timeout
  remains a blocking failure; the budget does not replace proof or authorize merge.

## PR closeout command sequencing

Pending CI on the preceding or current pre-push head does not block an admitted
bounded correction within the same PR, its normal commit/push, or registered material freeze,
exact-material self-review and seal preparation. Complete the required narrow
local validation and material-bound Experiment Runner evidence when applicable.
Preserve the existing commands' clean-checkout, live-head/material-binding and
single closeout publication contracts.

The terminal-CI-before-fix-promotion/preparation ordering in
[Engineering lesson 32](../docs/ENGINEERING_LESSONS.md#32-restart-closeout-only-after-a-real-material-correction)
does not govern this admitted script/native closeout command sequence.
Preparation and publication do not establish merge readiness;
[root AGENTS.md](../AGENTS.md) governs final current-head checks and
merge-readiness requirements. Record pending checks as pending. Do not retrieve
active-run logs, rerun active runs or manually cancel them for this command
sequence.

## CI trust-boundary helper usage

- `check_pr_merge_readiness.py --material-repo-root` is the staged interface for
  executing policy from the exact authenticated PR base while reading material
  from a distinct exact PR-head checkout. Keep ordinary local and
  `--pre-closeout` invocations on their existing single-checkout path. The
  hosted workflow switches to this interface only after the base contains it.
- For `check_philosophy_source_corpus_index.py`, put `--files` last. Tokens after
  it are file paths, including `--help`; parser configuration belongs before it.

Corpus-checker maintenance does not itself select the historical PR5 episode.
With an exact base, compare the four canonical corpus artifacts and bind their
regular current head bytes before narrowing that episode scope. Their full
schema, closed-runtime and privacy validation always runs. A real canonical
delta keeps the full historical scope; alternate artifact inputs retain the
strict path. Maintenance retains structural checks for every passed path and
all existing credential patterns. The direct full validators and no-base CLI
keep the complete local-path grammar. Supply the complete changed inventory,
including both move endpoints; no caller filter or path/string allowlist may
hide a finding. This corpus result is not repository-wide privacy clearance,
and independently observed public-document hygiene still requires a correction.

- A failed private Python proxy health probe blocks emergency wheel fallback.
  Only the installer's existing package-scoped pip retry evidence may avoid a
  new probe. Git-index discovery must neutralize executable repository Git
  configuration while retaining a positive carrier-discovery path.
- Each emergency wheel file may be at most 16 MiB (16,777,216 bytes).
  The installer counts the entire wheel as stored, both during download
  and when reading an existing wheel from the cache.
- A nonempty emergency selection for an external Python must reject before
  package import or download when its provider or startup environment is
  unqualified. A positive installed provider must never be treated as absent.
  An alias of the current interpreter uses its current-runtime tag calculation.
  Empty selections still validate the explicit manifest and target. A verified
  absent external provider retains the metadata-based compatibility fallback.

- For each newly created child venv, establish the required pip/trust-store
  baseline through the canonical installer
  `install_locked_python_requirements.py --upgrade-pip-only` before profile
  acquisition. Enforce the actual child pip version and vendored CA identity;
  a parent upgrade or a late version print does not establish this ordering.
  Distinguish the initial trusted pip bootstrap, and test upgrade failure, stale
  child pip and CA mismatch before any later package acquisition.

- For `make requirements-locks` graph changes, select only a complete fixed
  alternative from the existing v1 admission owner; preserve default/legacy
  rejection and whole source/seed/artifact/profile bindings. Technical closure
  requires native canonical output plus independent original-base replay before
  it is called C_R. Retain no-deps acquisition, destroyed credentialed HOME,
  offline profile views and rollback; do not add another upgrade intent, hand-edit
  a seed/lock or rotate a baseline. Profile-specific before pins must match each
  profile's hash-verified original seed, including distinct versions of the same
  package; never flatten them into an invented common baseline. Record actual hook creation/seed/config bytes
  separately from version P and final gate success. Command procedure and the
  finite recorded transition live in `docs/DEPENDENCY_MANAGEMENT.md`.
- For the current PR #2494 Mako-only correction, follow
  [the separately scoped runtime-checkpoint procedure](../RUNBOOK_AGENT.md#current-mako-only-checkpoint--pr-2494-2026-10-31).
  It does not reuse the October23 graph admission or change compiler guards.
- When the shared admission changes, run all of `tests/test_python_dependency_surfaces.py`
  before long all-files validation, including legacy fixture consumers. Keep synthetic JSON
  compact within the unchanged production bound; retain oversized and duplicate-key negatives.
- Before freezing an affected lock tuple, enumerate the existing installer's
  installation compositions. Propagate changed shared constraints through every
  dependent lock, including locks without the original security identities.
  Preserve exact-pin conflict rejection; individual lock audits do not establish
  that composed profiles are installable.

## FastEmbed compatibility wheel

- `build_fastembed_compat_wheel.py` is an offline transformer of the single
  hash-pinned wheel in its adjacent recipe. Supply `--source-wheel` and an
  existing owned `--output-dir`; acquisition, installation and publication are
  separate operations. Keep the original wheel and failed outputs intact.
- Preserve every payload byte and mode except the recipe's distribution-version
  and Pillow-upper-bound metadata edits, matching dist-info coordinates and
  regenerated complete RECORD. Do not execute wheel code or widen the recipe
  into a generic patcher. Two identical builds establish reproducibility only.
- Native RAG/Pillow compatibility and matching private-index wheel readback are
  required before lock adoption. Keep the same BGE model/tokenizer and persisted
  BGE comparison; matching dimensions do not establish historical MPNet parity.
- `ci_pip_audit.sh` retains the six CI profiles. The pinned pre-push hook
  supplies its exact runtime-only arguments and keeps the 60-second timeout.
  Preserve strict collection, raw JSON, stderr, native exits and full inventory.
  Rebind original, comparand and provenance bytes after scanning. Keep each
  failure under fresh output paths. A sidecar grants no authority.
- The FastEmbed comparand still requires both current private-index wheel
  payloads and the exact canonical transformation. For the separate
  [temporary Pillow backport](../docs/security/CVE-2026-137940-pillow-backport.md),
  verify the isolated index and all four pinned binaries before comparing
  upstream 13.0.0. Never mix the private release into the ordinary index.
  Only the exact named upstream finding can receive the separate backport
  decision. Retain the failed scanner result. Reject any other private
  identity, carrier, patch, finding, missing evidence or expired selection.
  PyPI does not directly audit either private build. Keep the final ten-lock
  audit and native runtime/profile compatibility checks independent.

- Owned offline validation children isolate package-index and credential
  environment controls from the base image. Do not inherit ambient pip/uv index
  overrides; negative tests inject their own synthetic controls.

## Governed Experimentation Runner

- For mode-aware CV intent versus Oracle context-path handling, follow the canonical
  [CV packet contract](../docs/orchestration/CV_EXPERIMENTATION_PROTOCOL.md#2-cv-packet-contract).

- `experiment_runner_dispatch.py build-image` requires `--psycopg-sdk-root`
  pointing to the private, externally qualified genuine ARM SDK export. The
  host stages only the finite declared helpers, schema, locks and SDK members,
  then checks actual destination bytes, modes and internal alias before reading
  proxy secrets. Host transport checks do not authenticate SDK origin or ABI;
  the canonical installer inside UBI owns those semantic checks. Preserve the
  original build timeout, history/config hygiene and immutable Apple alias
  readback. Qualify the successor's native consumers and full scanner inventory
  before selecting it for an oracle; a build or copied receipt alone is insufficient.
- Invoke the automatic helper only from externally admitted T with an approved
  absolute Python `-I`, T cwd and explicit distinct `--material-root M`; root
  metadata supplies continuity, never trust. Follow the canonical accompaniment
  contract for read-only T/M guest snapshots, companion-dependent restore,
  typed failures and bounded claims. For a lane that may span a reboot, keep its
  admitted trusted tool checkout, governing and experiment packets, and required
  original companions in durable task-owned local storage outside temporary
  directories; keep these assets untracked and ownership-scoped. Surviving reports,
  fingerprints or a ZIP cannot establish recoverability or current validation when
  required originals are unavailable. Preserve that missing-evidence state and use
  the existing admission/archive/restore consumers; storage relocation alone is not
  a reason to repeat Runner or reconstruct historical receipts.
- `pr_oracle_attachment.py dispatch` is the admitted local host composition
  for ensure/reuse followed by existing exact role-context delivery. Follow the
  [single accompaniment contract](../docs/orchestration/contracts/EXPERIMENT_RUNNER_PR_CREATIVE_CONTEXT_CONTRACT.md#admitted-host-oracle-accompaniment-creative-ops-2)
  for snapshot proof, typed input/result conjunction, explicit attribution,
  opt-out/manual evidence, bounded retention, interruption recovery and archive
  dependencies. Bootstrap/rendering stay inert; the bridge validates evidence
  and appends only outer-envelope data. The helper performs no publication or
  provider calls. Its `body` command prepares validated local text only.
- Canonical entrypoints for the experimentation lane are `scripts/orchestration/experiment_bootstrap.py` and `scripts/orchestration/experiment_runner.py`.
- Run both scripts from repo root so path validation and artifact resolution stay deterministic.
- `experiment_runner.py` accepts a validated packet plus a prebuilt unified diff
  via `--packet <packet.json> --candidate-patch <candidate.patch> [--output ...]`
  for default `candidate_patch` mode.
- In `oracle_only_governance_reviewer` mode, `experiment_runner.py` accepts
  `--packet <packet.json> [--output ...]` without `--candidate-patch`, runs only
  immutable oracle commands in an isolated checkout, applies the current tracked
  worktree diff to that checkout for evidence freshness, and writes a local
  evidence artifact. This mode is mandatory evidence for non-trivial PRs, but
  remains review-only authority: it must not promote, resolve review threads,
  claim merge readiness, or mutate governance surfaces.
- Retain a contributing accepted current Runner result as an honest canonical
  local result reference and supply it to `pr_review_closeout.py init` with
  `--experiment-result`. Inspect the generated Runner stanza and run the existing
  required-mode Phase2 result consumer before publication, following the
  [experimentation contract](../docs/orchestration/AGENT_EXPERIMENTATION_PROTOCOL.md).
  Structural pre-closeout PASS or default N/A does not establish applicability
  or currentness. Stop publication on metadata mismatch and follow existing
  governed recovery; do not edit raw drafts/mappings or infer general reset
  authority. This procedure grants no execution, security or merge authority.
- Experiment Runner PR creative-context artifacts stay local under
  `artifacts/orchestration/experiments/creative_context/`. The
  `experiment_runner_pr_creative_context.py` CLI may only emit sanitized
  context maps, 3-5 bounded hypotheses for eligible orchestration/creative
  surfaces, validated operator-supplied local model intake packets,
  coordinator-owned routing proposals, coordinator dispatch handoffs, oracle
  attachment summaries, and human-approval reservations. Operator intake is
  local structured JSON only: the repo validates, normalizes, fingerprints, and
  routes it without calling a provider/model, storing raw model payloads, or
  trusting external hypothesis IDs. It must not read raw PR/review bodies,
  patches, prompts, provider payloads, Codex JSONL, oracle stdout/stderr,
  secrets, token values, or local absolute paths, and it must not generate
  patches, modify the worktree, change workflows, dispatch workflows, create or
  write branches, push, open PRs, edit PR bodies, post comments, resolve review
  threads, edit fixed mappings, claim readiness, merge, release, call providers,
  call product runtime, use semantic cache, or mutate GitHub App / Slack
  settings. The post-open role pass and repo-native `pulseplate-pr-review`
  remain required; provider-neutral sealing must not invoke, retry, wait for,
  substitute, or override Connector or Codex Security.
- Approved creative-hypothesis specification bridge artifacts stay local under
  `artifacts/orchestration/creative_code/spec_bridge/`. The
  `creative_hypothesis_spec_bridge.py` CLI may only consume validated
  creative-context context maps, hypothesis packets, coordinator dispatch
  handoffs, and human approval packets; emit a validated
  `creative_hypothesis_specification_bridge.json`,
  `CreativeCodeCandidatePacket`, deterministic `bridge_metrics.json`, and
  existing PR-1 `creative_code_spec_pipeline.prepare` artifacts; and validate
  those artifacts. It must not widen `CreativeCodeCandidatePacket.target_surface`
  beyond the existing `validate_mutable_candidate_surface(...)` allowlist,
  execute agents, finalize bundles, generate patches, create/write branches,
  push, open or edit PRs, resolve review threads, edit fixed mappings, claim
  readiness, merge, release, call providers, call product runtime, change
  workflows, use semantic cache, write graph truth, or mutate GitHub App /
  Slack settings.
- Reviewed creative-code specification finalization artifacts stay local under
  `artifacts/orchestration/creative_code/spec_bridge/<bridge-id>/spec_finalize_reviewed/`.
  The `creative_specification_skeptic_review.py` CLI may only read a prepared
  bridge run, read operator-supplied sanitized local skeptic-review evidence,
  copy immutable `spec_prepare/` inputs into the sibling reviewed run,
  normalize `skeptic_reviews.json`, call the existing PR-1
  `creative_code_spec_pipeline.finalize`, and emit
  `skeptic_review_attachment.json` plus `finalize_receipt.json`. It must not
  rewrite `spec_prepare/`, execute agents, call providers, generate patches,
  create/write branches, push/open PRs, edit fixed mappings, resolve review
  threads, modify workflows, call product runtime, use semantic cache, write
  graph truth, or claim readiness.
- Creative spec learning rollup artifacts stay local under
  `artifacts/orchestration/creative_code/learning_rollup/<rollup-id>/`. The
  `creative_spec_learning_rollup.py` CLI may only read validated bridge
  metrics, skeptic-review attachment, finalize receipt, and
  `CreativeCodeSpecificationBundle` artifacts; emit proposal-only
  `agent_learning_record.v1` records and coordinator advisory hints; and
  validate those local artifacts. Hints may be surfaced in `task_bootstrap.py`
  packets with `--creative-learning-hints`, but only as reviewer-focus context.
  They must not change primary/reviewer/role order, execute agents, auto-route
  roles, skip required roles, generate patches, create/write branches,
  push/open PRs, post GitHub comments, edit fixed mappings, resolve review
  threads, claim readiness, merge, release, call providers, call product
  runtime, use semantic cache, write graph truth, or mutate GitHub App / Slack
  settings.
- Creative spec patch admission artifacts stay local under
  `artifacts/orchestration/creative_code/patch_admission/<admission-id>/`. The
  `creative_spec_patch_admission.py` CLI may only read validated finalized
  creative-spec bundle and receipt artifacts plus an explicit operator human
  admission, build an existing PR-2 `CreativeCodePatchBuildRequest` through
  `build_creative_code_patch_build_request(...)`, validate the request, and
  optionally call patch-builder `prepare` only. It must not call patch-builder
  `generate` or `evaluate`, call Codex, produce `candidate.patch`, execute
  Experiment Runner candidate mode, promote candidates, create or write
  branches, push/open PRs, resolve review threads, edit fixed mappings, claim
  readiness, merge, release, call providers, call product runtime, modify
  workflows, use semantic cache, write graph truth, or mutate GitHub App / Slack
  settings.
- The runner must apply patches only inside an isolated temporary checkout and must leave the shared working tree untouched.
- Mutable surfaces, immutable oracles, budgets, and promotion boundaries are defined by `docs/orchestration/AGENT_EXPERIMENTATION_PROTOCOL.md`; do not duplicate or relax them here.
- Runner mutation of `scripts/ci/**`, `docs/review/**`, `AGENTS.md`, merge
  gates, review-thread scripts, tests, fixtures, or policy docs is forbidden
  unless a separate threat-model PR explicitly opens a narrow allowlist with
  tests and rollback notes.
- The current validator-script mutation threat model is fail-closed: no active
  runner mutation of `scripts/ci/**` is allowed until a later PR promotes a
  reviewed allowlist, forbidden-surface tests, identity checks, and rollback
  notes.
- Result artifacts stay local under `artifacts/orchestration/experiments/results/` and are evidence only, not merge-ready or promotion-ready output.
- `experiment_runner_dispatch.py` is the strict local backend boundary for
  macOS Experiment Runner execution. It may probe, build the dedicated local
  image, create a self-contained temporary repository snapshot, and execute the
  existing runner only after one backend passes capability checks. `auto`
  precedence is Apple Container then Docker; backend selection is final before
  oracle execution. The dispatcher must never change `network_budget`, retry
  with network access, add broad Linux capabilities, mount host home/keychain/
  agent/runtime sockets, persist raw runtime output, or treat capability/result
  artifacts as readiness or promotion authority. Missing strict isolation is
  `capability_mismatch`, not `infra_flake`.
- On macOS, `oracle_only_governance_reviewer` is stricter than the general
  backend order: `run` requires explicit `--backend apple-container`. `auto`,
  `docker`, and `native-linux` are rejected before any runtime probe or result
  write, and an Apple capability failure is terminal `capability_mismatch`
  without Docker fallback. General probe, candidate-patch, and negative-control
  Docker surfaces remain supported.
- Strict dispatch requires `network_budget=0` and container-equivalent
  filesystem containment. The existing native Linux Runner remains compatible,
  but `native-linux` capability probing must report
  `filesystem_isolation_unavailable` until that containment is implemented.
- Container-backed dispatch must not expose a host-writable result bind to the
  untrusted runner. Use a private named volume, force-delete the uniquely named
  runner after PID 1 exits, and extract the bounded regular result through a
  separate read-only trusted collector inside guest `unshare`; delete the
  volume on every path. Apple gateway canaries must use runtime network inspect,
  never a hard-coded host address.
- The direct sandbox CLI anchors repository imports to its own file location.
  It must run without a caller-provided PYTHONPATH.
- Sandbox timeout completion requires the direct child to be reaped and both
  output readers to reach EOF and close successfully within one cleanup allowance.
  Uncertain completion retains the candidate checkout and blocks retry.
  Preserve the original cancellation and never publish partially drained output.
- Automatic creative preparation cleanup removes only a verified empty directory
  created by that invocation before preparation returns. Retain partial checkouts,
  unknown files and prepared runs on later summary or publication errors for
  explicit recovery. Validation and generation share the existing private checkout
  reservation and preserve uncertain writers and the original failure.
- PR-2 creative-code patch-builder artifacts stay local under
  `artifacts/orchestration/creative_code/patch_runs/`. The builder CLI
  `creative_code_patch_builder.py` is not role dispatch, PR lifecycle
  automation, merge governance, or promotion authority. Its `evaluate` command
  must not call the host Experiment Runner for candidate evaluation. Its
  `evaluate` command prepares only the bound packet and fails closed; the
  existing strict native dispatcher and finalizer own execution/result truth,
  which is not the mandatory PR oracle-only governance evidence and
  must not be used as fixed-mapping, review-disposition, or merge-readiness
  proof. New PR-2 writers must budget mutation as Git numstat additions plus
  deletions with `line_metric=numstat_added_plus_deleted_v1`; serialized U3
  patch lines are observability only. Legacy `max_diff_lines` artifacts remain
  exact-shape read-only evidence and must never be relabeled as changed lines.
- PR-2 creative-code generation gate artifacts stay local under
  `artifacts/orchestration/creative_code/patch_generation/`. The
  `creative_code_patch_generation.py` CLI may only validate an already prepared
  patch admission, emit `generation_gate.json`, call the existing PR-2 builder
  `generate` and `prepare_dispatch` seams through `generate-candidate`, and
  leave an explicit native-dispatch handoff without an early result or receipt.
  Only `finalize-dispatched-result` may emit a sanitized `generation_receipt.json`
  from matched dispatch evidence. Receipt validation must re-read linked
  `candidate.patch`, `patch_metadata.json`, `experiment_packet.json`, and
  `result.json` sidecars, require them to be the canonical files under the
  receipt's `patch_runs/<run_id>/` directory, and fail closed when any sidecar
  drifts or carries unsafe/unsupported metadata. It must not change role order,
  mark role passes complete, create/write branches, push/open PRs, resolve
  review threads, edit fixed mappings, claim readiness, promote candidates, call
  providers, call product runtime, modify workflows, use semantic cache, write
  graph truth, or mutate GitHub App / Slack settings.
- PR-3 creative-code PR promotion artifacts stay local under
  `artifacts/orchestration/creative_code/promotions/`. The promoter CLI
  `creative_code_pr_promotion.py` may only plan, validate, TTY-approve, and
  promote one accepted PR-2 patch into a new non-draft `experiment/*` PR. It
  requires one exact accepted Apple Container dispatch result plus its
  explicitly supplied canonical PR-2 generation receipt for new `validate`
  and first `promote` operations; both paths are required together and remain under their
  canonical local artifact roots. This intake uses the existing PR-2 trusted
  binding validator without direct host re-evaluation, must reconstruct the gate
  from canonical admission and finalized run state, and must re-read the
  packet, result, gate, and receipt after local gates. The validation artifact
  records trusted Apple dispatch and binds the applicable evidence fingerprints;
  historical direct-evaluation artifacts remain parseable but cannot authorize
  a first promotion. `promote` reruns real validation and current-actor TTY
  approval, then rechecks live remote main, actor, branch, patch and evidence
  before remote effects. The intake must never regenerate or
  finalize PR-2 artifacts through this intake. It must not open drafts, update
  existing branches, force-push, request reviews, submit reviews, resolve review
  threads, edit fixed mappings, claim merge readiness, merge, release, call
  Slack/GitHub App authority paths, or call
  `experiment_pipeline.py`, `experiment_promote.py`, or notification wrappers.
- PR-4 creative-code telemetry artifacts stay local under
  `artifacts/orchestration/creative_code/telemetry/`. The telemetry CLI
  `creative_code_telemetry.py` may only read already-sanitized local PR-1/PR-2
  / PR-3 creative-code artifacts and emit advisory event/rollup/taxonomy
  sidecars. It must not read raw patches, prompts, provider payloads, oracle
  stdout/stderr, Slack/GitHub payloads, review-thread bodies, PR bodies,
  secrets, token values, or local absolute paths, and it must not create
  branches, open PRs, resolve review threads, edit fixed mappings, claim merge
  readiness, merge, release, call providers, call product runtime, or call
  Slack/GitHub authority paths.
- Terminal creative-code outcome artifacts stay local under
  `artifacts/orchestration/creative_code/terminal_outcomes/`. The
  `creative_code_terminal_outcome.py` CLI may only cross-bind one validated
  PR-3 plan/open receipt to one closed sanitized terminal observation and emit
  one immutable `CreativeCodeTerminalOutcomeV1`. Terminal states are exactly
  `merged` or `closed_unmerged`; unavailable terminal evidence emits no
  outcome. The outcome is the sole semantic carrier and may project into
  exactly one durable v2 `pr_terminal` telemetry event. It must not persist
  separate review/terminal/post-merge events, read raw PR/review bodies,
  comments, patches, prompts, provider/oracle output, arbitrary notes, paths,
  or URLs, call GitHub/network/providers/product runtime/Evidence Graph, create
  or write branches, edit mappings, resolve threads, claim readiness, merge,
  change workflows, or add probability/cognitive state. Identical replay is
  no-write; divergent replay preserves the original artifact. Existing v1
  telemetry schemas, identities, readers, and no-terminal collector output
  remain unchanged. Terminal input and publication hardening assumes cooperative
  local artifact users: it rejects traversal, symlinks, non-regular files, and
  replacement of the canonical file, but does not promise pathname stability
  against an uncooperative same-UID process between checks. Descriptor-relative
  hostile-process hardening requires a separate reviewed portability and threat-
  model lane.
- The same terminal-outcome CLI may project one validated canonical
  `terminal_outcome.json` into its single sibling `evidence_events.json` only
  through `project-evidence --outcome ... --produced-at <RFC3339-UTC>`, and may
  validate it read-only through `validate-evidence-projection --outcome ...`.
  The destination is fixed; public output-root/output/events overrides are
  forbidden. The timestamp must be explicit, use a known UTC offset, and use
  the RFC3339 profile supported by the existing evidence-event contract;
  leap-second representations (`time-second=60`) fail closed. Accepted offsets
  are normalized to `Z`; fractional seconds drop insignificant trailing zeros
  and are omitted when all digits are zero. The timestamp is projection time
  only; clocks and filesystem times are not evidence. The
  output is one atomic no-replace, mode-`0600`, three-row control-plane
  normalization bundle using the existing `item_metadata`, `gate_metric`, and
  `gate_decision` event types. It is not three lifecycle events, telemetry,
  Evidence Graph admission, or a replacement for the single `pr_terminal`
  telemetry event. Identical replay is zero-write; different canonical bytes,
  malformed/oversized/hardlinked/symlinked files, non-regular files, and input
  identity changes fail closed without overwrite, deletion, or repair. The
  commands must not serialize local paths or the external experimental lane id,
  perform historical backfill, consume Pilot 4 adaptive evidence, or add
  provider/network/GitHub/DB/product-runtime/promotion/merge authority.
- Creative-code lifecycle transition analytics stay local under
  `artifacts/orchestration/creative_code/lifecycle_transition_analytics/<analytics-id>/`.
  `creative_code_lifecycle_transition_analytics.py` may read only the fixed
  telemetry JSONL and mixed v2 rollup names under the fixed telemetry root,
  rebuild and exactly compare the rollup, join only the closed seven-stage graph
  through typed adjacent lineage, and emit one aggregate-only `analytics.json`.
  Missing adjacent events must be counted as unobserved neighbors and never as
  inferred skip edges; rejected patches and blocked PR opens are stop branches
  for successor accounting. JSONL order, timestamps, paths, filesystem metadata,
  and the sibling three-row Evidence Eval bundle are not lifecycle joins. Output
  must not serialize event/source/candidate/promotion IDs, PR numbers, SHAs,
  paths, timestamps, review text, patches, prompts, command, provider, or oracle
  payloads. Publication is fixed-root, mode-`0600`, atomic no-replace; identical
  replay is zero-write and validation is read-only. Malformed, oversized,
  symlinked, or hardlinked inputs, source identity drift, ambiguous joins, stale
  rollups, non-canonical profiles, or divergent winners fail closed without
  overwrite, deletion, or repair. This descriptive artifact grants no routing,
  retry, promotion, review, mapping, merge, learning, Evidence Graph,
  provider/network/DB, or product-runtime authority.
- Forecasted creative-code PR-2 targets stay local under
  `artifacts/orchestration/creative_code/bayesian_shadow/<forecast-id>/`.
  `creative_code_lifecycle_bayesian_shadow.py` may build only from exact
  validated lifecycle analytics plus its fixed telemetry snapshot and one clean
  canonical generation gate. For a forecasted target, `generate-candidate`
  must receive paired `--shadow-forecast` / `--started-at`, publish or read back
  immutable canonical `start.json` under the existing cooperative run lock,
  recheck forecast/gate sources, hold that same lock through generation to
  serialize duplicate invocation, release it before preparing the bound
  dispatch packet under the existing per-run lock, and otherwise preserve the
  builder path. Trusted native dispatch and finalization follow separately.
  It must never pass forecast probabilities downstream.
  An occupied exact shadow slot blocks unbound generation; identical replay is
  zero-write and divergent replay preserves the first winner. Forecast/start/
  score artifacts are mode-`0600` under mode-`0700` directories and remain
  shadow-only with `calibration_state=not_assessed` and chronology claim
  `local_dependency_order_only`. They grant no routing, retry, role, candidate,
  promotion, review, PR, merge, provider, network, product-runtime, or
  predictive-quality authority.
- PR-5 creative-code review-disposition artifacts stay local under
  `artifacts/orchestration/creative_code/review_disposition/`. The
  `creative_code_review_disposition.py` CLI may only read sanitized
  `pr_review_context.py` output or explicit read-only fixtures and emit
  advisory feedback-record, disposition-packet, and repair-launch sidecars. It
  must not preserve raw review bodies, PR bodies, patches, prompts, provider
  payloads, oracle output, secrets, token values, or local absolute paths, and
  it must not call GitHub write endpoints, resolve review threads, edit fixed
  mappings, create branches, write branches, push, open PRs, claim merge
  readiness, call providers, call product runtime, or call Slack/GitHub App
  authority paths.
- PR-6 creative-code applied-candidate run-plan artifacts stay local under
  `artifacts/orchestration/creative_code/applied_candidates/`. The
  `creative_code_applied_candidate_pr6.py` CLI may only validate PR-5
  `CreativeCodeRepairLaunchPacket` inputs, bind the first applied candidate
  target to `docs/prompts/cv/program.md`, and emit a deterministic local
  PR-1 / PR-2 / PR-3 / PR-4 command checklist. The PR-2 sequence must retain
  human admission, the generation gate, native dispatch and the existing
  finalizer; PR-3 validation and promotion carry the matched result/receipt
  pair. Historical direct-evaluate command graphs must be regenerated. It must not execute patch
  generation, call Codex or providers, create or write branches, push, open PRs,
  resolve review threads, edit fixed mappings, claim merge readiness, merge,
  release, call product runtime, change GitHub App or Slack settings, or widen
  the generated candidate mutation surface beyond the selected prompt/program
  document.
- Creative-code private-pilot loop artifacts stay local under
  `artifacts/orchestration/creative_code/private_pilot/`. The
  `creative_code_private_pilot_loop_operator.py` CLI may only read sanitized
  GitHub PR/head/check/run metadata, read already-sanitized PR-4 telemetry /
  PR-5 review-disposition / PR-6 run-plan refs, compare current-head check/run
  SHAs to the PR head SHA, and emit `pilot_state.json` plus checklist-only
  `candidate_plan.json` artifacts. It must not read raw PR/review bodies,
  execute PR-1 / PR-2 / PR-3 commands, generate candidates, create or write
  branches, push, open PRs, resolve review threads, edit fixed mappings, claim
  readiness, merge, release, call providers, call product runtime, change
  workflows, read secrets, use semantic cache, or change GitHub App / Slack
  settings. Candidate plans remain bound to `docs/prompts/cv/program.md` as the
  only checklist-only candidate-plan target surface.
- `experiment_notify.py` follows the notification contract in
  `docs/orchestration/AGENT_EXPERIMENTATION_PROTOCOL.md`: local artifact output
  is the default, SMTP email and Slack delivery are explicit opt-in only, and no
  notification sink may expose raw patches, oracle stdout/stderr, secrets,
  absolute local paths, or user data. Slack delivery must remain channel
  allowlisted, runtime-secret backed, timeout/rate/idempotency bounded, and
  audit-backed.
- `experiment_slack_socket_bridge.py` is an operator-only Socket Mode command
  boundary, not a lane-start authority. It must keep Slack SDK/Bolt imports
  optional and lazy, run `--help` and dry-run validation without optional Slack
  packages, require runtime Socket Mode/bot credentials only for live use, and
  require channel plus user allowlists before handling operator input. Default
  dispatch mode must stay dry-run; execute mode may dispatch only fixed
  allowlisted workflows with explicit GitHub runtime auth. Audit artifacts must
  stay local and hash-only, with no raw Slack payloads, tokens, channel/user
  IDs, local absolute paths, oracle output, patch text, or raw hypotheses.
- `experiment_pipeline.py` is the governed completion wrapper for
  runner -> promotion -> notification sequencing. Email reports are automatic
  only inside that wrapper when `--email-reports` is explicitly present; the
  wrapper must use the fixed governed v1 recipient and must delegate SMTP,
  redaction, idempotency, and audit behavior to `experiment_notify.py`.
- Experiment Runner Git attribution must follow
  `docs/orchestration/GOVERNED_NON_HUMAN_IDENTITY_POLICY.md`; placeholder
  identities such as `runner@example.com` are not allowed for new attribution.
  When Experiment Runner materially contributes to a commit, use exactly:
  `Co-authored-by: PulsePlate Experiment Runner <pulseplate@pm.me>`.
  Oracle-only results can be material contributions even when
  `mutated_paths: []`; use the trailer only when the referenced result artifact
  actually shaped the plan, validation, mapping, review disposition, or commit
  decision.
- `scripts/orchestration/check_experiment_runner_identity.py` validates the
  machine-readable identity policy. It must remain offline, deterministic, and
  must not generate, read, or persist signing key material.
- `role_dispatch_bridge.py` is the runtime-agnostic custom role dispatch
  manifest CLI. The older `qoder_dispatch_bridge.py` filename is a compatibility
  facade only; new packets should point at `role_dispatch_bridge.py`.
- `context_bundle.py` is the single owner of opt-in exact JSON packet-backed
  role-context materialization. `--role-context-order N` selects one existing final
  one-based dispatch occurrence and returns a separate
  `pulseplate.role-context-output.v1` envelope around the unchanged v2
  manifest. It reads only explicit canonical repo paths, preserves full strict
  UTF-8 bytes, rejects symlink/hardlink/nonregular and changed sources, and is
  bounded to 128 sources, 2 MiB per source and 8 MiB total. Packet content and
  current dispatch metadata remain dynamic and grant no new authority. A
  declared static source with the packet's captured device/inode identity
  blocks instead of duplicating or silently dropping the packet.
- `context_bundle.py` alone owns final static-source class admission before
  acquisition; callers may validate instruction-root eligibility, but they
  must not become the sole carrier of sensitive or dynamic source denial.
- Exact role context is not persisted. Do not add a cache flag, watcher,
  service, alternate store, or commit-only freshness shortcut through this
  materializer. Any future persistence proposal requires its own bounded lane
  and evidence.
- Acquire required exact context in bounded one-source reads or complete
  contiguous ranges. Do not print an envelope containing every source body
  in one oversized tool result. Complete any truncated range before counting
  the source as acquired; a hash, `complete=true`, report or full-history fork
  flag does not substitute for consuming the complete current source bytes.
- `build_ocw_evidence_attachment` in `qoder_dispatch_bridge.py` owns one
  optional advisory attachment at the final outer
  role-context seam. Use paired `--ocw-evidence`/`--ocw-invocation` inputs,
  an exact JSON packet and one-based final occurrence. Caller-owned current
  expectations must be independent of the candidate. Delegate graph parsing,
  whole-source audit and neighborhood serialization to `core.evidence`, and
  file I/O to `evidence_relation_audit.py`. Preserve literal false authority
  flags and the whole actual depth-one compact/pretty 65,536-byte limit.
  Dynamic source prose grants no tools, role selection or answer mutation;
  it does not alter static source lists, context digest or completeness.
- Exact context never expands wildcards or directories. Those inputs produce
  `complete=false` for the existing manual loading route. Missing, unsafe,
  malformed, changed, or over-limit required sources fail closed. Explicit
  instruction files must be repo-relative Markdown under an admitted repo
  skill root or already selected context; recommended skill names are not
  content authority.
- `creative_pilot_workspace.py` is the local adaptive production-adjacent
  planning entrypoint. It may bind one or two exact tracked files only under
  `core/rag/` or `core/insight/`, reuses the existing mutable-surface validator
  unchanged, and writes only gitignored adaptive-pilot artifacts. All pilot
  dispatch items are read-only. Handoff approval requires an interactive TTY
  and exact phrase; provider, patch, repository, runtime, cache, graph-truth,
  GitHub, Slack, review-thread, and merge authority stay closed.
- `creative_pilot_workspace resume-pr1` may consume one retained, approved v2
  pilot and exact `CreativeAdaptivePr1VariantIntakeV1` declarations only after
  current `origin/main`, target blobs/content, and immutable-oracle
  blobs/content match the retained target manifest. It publishes a new-only
  `spec_bridge/<resume-id>/` bundle through complete staging and leaves the
  original adaptive pilot byte-identical. Identical replay is no-write;
  all prepared sidecars are recomputed and compared, and nested symlinks,
  partial, divergent, or stale bindings fail closed. The adaptive
  context/packet/workspace/synthesis/approval/bridge/candidate lineage and
  terminal `handoff_ref` must be reconstructed before source fingerprinting;
  valid-but-substituted artifacts fail closed before publication. Resume and
  intake pilot IDs plus all original candidate/source/prepare refs must bind to
  one exact `adaptive_pilots/<pilot-id>/` root. Adaptive downstream
  attach/validate/finalize re-entry must reuse complete exact-prepare validation
  so altered context packs or re-fingerprinted pending reviews fail closed. The
  adaptive
  source bindings must come from the validated in-memory lineage and canonical
  retained-prepare snapshots, with pinned disk revalidation before replay and
  immediately before atomic publication; a second unconstrained source read
  must never become binding truth. Publication must use an atomic kernel
  no-replace directory rename and fail as `adaptive_publish_collision` rather
  than replacing any concurrent canonical resume directory. The adaptive
  intake identity is the documented compatibility alias for existing
  attachment `metrics_*` fields; no fake v1 metrics artifact or widened
  attachment/finalize schema is allowed. Patch/provider/network/runtime/cache,
  graph-truth, repository, GitHub, Slack, PR-2, and PR-3 authority remain false.
- Adaptive resume/attach hardening stops at cooperative locking, safe at-rest
  no-symlink reads, owned same-parent staging, kernel no-replace publication,
  parent fsync, and deterministic replay validation. Finalize commits bundle
  then receipt-last. Do not add directory exchange, canonical cleanup,
  hostile same-UID syscall-seam tests, or repeated terminal/path/ctime seals;
  those exceed the local artifact threat model and require a separate reviewed
  threat-model lane if ever needed.
- The role dispatch bridge treats `readonly: true` in `.cursor/agents/*.md` as
  the safe default. In `--mode runtime`, write-capable dispatch for a native
  bridge `execution_mode: read_write` primary/secondary role must be explicit
  via repeated `--implementation-owner <role>` flags on a coordinator packet
  invocation (`--packet ...`); ad-hoc `--roles` invocations must fail closed.
  The accepted owner slugs must stay aligned with native read-write profiles in
  `scripts/orchestration/native_subagent_bridge.py`, and the CLI must validate
  requested owners against the packet bridge bindings before clearing readonly.
  The manifest records `implementation_owner_override: true` for those entries.

## PR evidence sidecar v1

- `pr_evidence_sidecar.py` owns one fixed gitignored store under
  `artifacts/orchestration/pr_evidence_sidecars/`; do not add a root override.
- Treat start/terminal receipts and whole-store reports as structural local
  receipts only. Reference fingerprints are non-verifying. They grant no
  review, CI, merge, release, enrollment,
  causality, outcome, promotion, repository, or GitHub authority.
- `observed_pr_terminal_state` is an operator-supplied local observation only.
  GitHub owns authenticated PR state, review governance owns review semantics,
  and `CreativeCodeTerminalOutcome` owns its separate terminal ontology.
- `operator_observations` is limited to operator minutes plus review and repair
  cycle counts; do not add finding, false-positive, regression, rollback,
  quality, or external-outcome fields.
- Preserve strict bounded JSON, private modes, symlink/hardlink/nonregular-file
  rejection, sibling-stage kernel no-replace rename publication, exact replay
  at capacity, pre-creation rejection of new ids at capacity, identical
  no-write replay, and divergent replay failure. Never sweep arbitrary sibling
  stage-looking residue.
- Preserve the public-operation lock boundary: thread `RLock` plus fixed-store
  directory `flock`, exclusive for prepare/finalize and shared for
  validate/report. Internal loaders remain lock-free and canonical receipts
  must validate only at link count one.
- The first receipt is for the next freshly bootstrapped lane after the feature
  lands. Never backfill the implementation PR with a retrospective self receipt.
- Contract and terminal rail truth table:
  `docs/orchestration/PR_EVIDENCE_SIDECAR_V1.md`.

The renderer delivers the [required Euler preflight and conditional supervision
handoff](../docs/orchestration/PR_EVIDENCE_SIDECAR_V1.md#required-euler-preflight-and-supervision-handoff)
as inert instructions in both startup modes. Its helper and owning-test references
must remain protected by the focused standalone-consumer guard; no rendering-time
Euler import, execution or store access is permitted.

## Packet-bound evidence-rail applicability

- `evidence_rail_applicability.py` is the sole owner of the selection-only
  treatment projection for Teleology, Euler, Experiment Runner, and Creative.
  It consumes only validated structured fields from one schema-3.1 task-packet
  snapshot; raw goal or task-class prose must not select a treatment.
- The closed precedence is higher assurance (invariant or security) before a
  ready design lane, then docs-only, then the conservative default. Experiment
  Runner remains `required`; Teleology remains `full` or docs-only `compact`;
  Creative is recommendation-only and never becomes a sidecar rail.
- `design_lane_contract.py::normalize_design_lane_packet_projection` owns the
  exact frozen design-packet recognizer used by this decision. Its
  `execution_ready` result means packet-local contract readiness only; it does
  not infer role execution, human approval, authorization, or asset mutation.
- `--evidence-sidecar-rail` remains a repeatable additive upgrade. It must not
  downshift an automatic treatment, create an N/A path for required evidence,
  or grant Euler enrollment, Creative execution, asset mutation, review, CI,
  routing, merge, release, promotion, or outcome authority.
- `start_pr_lane.sh` builds the projection only after bootstrap, keeps the
  canonical JSON ephemeral, revalidates it through stdin, and sends only the
  exact effective legacy rails to `pr_evidence_sidecar.py`. Applicability
  failure blocks sidecar preparation and prompt rendering; sidecar storage
  failure retains the existing advisory `unavailable` / `invalid` behavior.
- The packet fingerprint and task-packet id must be cross-bound again before
  the renderer prints treatments. Do not pass the projection in argv, an
  environment variable, a temporary file, or a new persistent artifact.
- Raw packet-fingerprint continuity starts only at the descriptor-safe read. It
  must not be described as authenticating bytes already changed by the same
  local UID or as proving that a pre-existing packet id matches producer v1/v2
  semantics. ORCH-RAIL-1 does not recompute that identity; the shared
  producer-owned verifier is tracked in
  `docs/roadmap/BACKLOG_LEDGER.md#ledger-p1-canonical-task-packet-identity-verifier`.
  Every applicability authority field remains literal `false`.
- A coordinator may set `--creative-applicability alternatives|direct_fix|not_applicable|disabled`
  through `start_pr_lane.sh` or manual bootstrap. The starter forwards the same
  closed value in both its dry-run recipe and actual bootstrap. The structured
  value is packet-identity-bearing; the sole
  applicability selector recommends operational Creative for admitted
  alternatives in `none` or `pre_open` phases only when the packet's structured
  dispatch contract declares at least one runtime owner and its packet scope
  contains a non-directory exact-file candidate, after higher-assurance
  preemption. An execution-ready design packet without that explicit choice and a
  `post_open_review`/`merge_ready` packet, any packet without a runtime writer,
  and directory-only scope receive no Creative recommendation. The
  recommendation is not native execution or writer authority. The host follows
  the operational sequence in `.agents/skills/pulseplate-orchestration-dispatch/SKILL.md`, and
  the additive `creative_workflow.v1` CLI validates returned intake, separate
  review, exact-file writer handoff and sanitized capsule. The host reviews a
  generated patch before any test execution and uses only
  the existing strict zero-network Experiment Runner in an owned scratch
  checkout for supported commands; unavailable containment or unsupported
  platform commands remain pending, never a host-side fallback. Canonical
  repository paths may contain credential-related names; secret-value checks apply to
  their contents, while prose may name an API key without containing one.
  Request, native-result and review prose use the same
  route-aware local-path check before any stage is persisted. Each stage keeps
  its predecessor's inherited request, native
  result and review bytes; a matching predecessor hash alone is insufficient.
  Archive export permits route literals in explicit decorator or HTTP-method
  context while rejecting local filesystem paths, including UNC shares. Both
  export and restore require the Git-parsed patch files to equal the exact writer
  handoff and structured test evidence to bind its digest and admitted commands;
  only regular patch modes and stored ZIP members are accepted, and Work Review
  must name each accepted criterion. This continuity does not authenticate
  test execution. Export and restore share the same UTF-8 and private-content
  sanitizer. Restore also rechecks
  the packet's canonical writer manifest and the criteria,
  requirements, and Euler source digests; missing or changed evidence fails
  closed. Legacy v1/adaptive-v2
  hypothesis and PR-2 patch-sandbox authority remains unchanged.
- Contract and readiness boundaries:
  `docs/orchestration/PR_EVIDENCE_SIDECAR_V1.md` and
  `docs/orchestration/AUTOMATION_READINESS_MATRIX.md`.

## Pre-push backend tests (smart diff runner)

The `run-backend-tests-pre-commit.sh` script is used by pre-commit framework to run backend pytest for changed Python files plus explicitly mapped cross-surface governance triggers.

Changes under `docs/` select the exact docs path-leakage guard node, including
isolated documentation branches. Root and one-level `.txt`/`.in` carrier
candidates select the dependency security guard alongside ownership validation;
these guards must remain reachable without a companion Python-file change.
Changes to root `AGENTS.md`, `RUNBOOK_AGENT.md` or `docs/ENGINEERING_LESSONS.md` also select the complete `tests/test_agent_docs_registry_guard.py` module.
The owning selection tests are `tests/test_pre_commit_hook_python_resolver.py`.
CD-only changes also select the exact pure pgvector compatibility node and the
existing parameterized scan-loop node in `test_pgvector_attestations.py`; the
latter executes the actual workflow argv and four-subject scanner dataflow.
Keep database integration in its separately required hosted native lane.

Only for an admitted fresh VPS checkout, set `PULSEPLATE_VPS_BOOTSTRAP=1`
on the hook invocation to run `make frontend-install` when the selected frontend
hook finds no dependency tree. Repair existing trees separately. The backend
hook checks only selected prerequisites before pytest. Keep test files for review
fixtures at `0644` inside a private temporary directory, leave generic package
index overrides unset, use the locked pgvector binding for the full suite and
prepare missing control objects separately with `make prepare-prometheus-control`.
The Docker hook reports `NOT RUN` unless `RUN_DOCKER_BUILD_TEST=true`.
For backend image remediation, verify the actual image ID and compare the raw
HIGH/CRITICAL inventory (`--ignorefile /dev/null --ignore-unfixed=false`, no
policy) with the qualified report against the same scanner database before
publishing. Check available fixes even for previously ignored findings.

Verify this hook on the supported shells from
[the Bash portability lesson](../docs/ENGINEERING_LESSONS.md#3-bash-scripts-must-be-portable-bash-32),
including the actual macOS Bash 3.2 executable when validating on macOS.
A successfully established empty selection is a no-test result; failed or
aborted discovery is an error. Nonempty selection regressions must observe the
actual pytest arguments, and discovery/test failures must stop the real
`make validate-changed` target before its completion message. Do not treat exit
zero alone as proof that tests ran or let cleanup overwrite an earlier error.

First-class repo wrappers:

- `make validate-changed` is the supported repo-root command for this diff-based path and runs the script with the repo `.venv` on `PATH`.
- `scripts/quick_check.sh` is a separate convenience helper: it runs `make validate-min` first, then staged-file format/import/syntax checks.
- `scripts/orchestration/local_session_bootstrap.sh` is an **opt-in** raw-session helper: runs `check_preflight.py --mode analyze` from repo root and prints how to invoke `task_bootstrap.py`. It does not replace a machine-local launcher and does not auto-start Codex/Cursor sessions.
- For an explicitly approved Euler L1 artifact, pass the single `--review-invariant-family-relations-input <repo-relative-json-path>` separately from `--path`, only with `--pr-phase post_open_review`, concrete `--goal`/`--task-class`, and no `--invariant-change-class`. The helper and standalone recipe renderer preserve the argument in shell-safe printed commands; only `task_bootstrap.py` reads and validates it. Follow the [L2 handoff contract](../docs/orchestration/contracts/REPEATED_INVARIANT_FAMILY_ABSTRACTION_REVIEW_CONTRACT.md#input-boundary) before any explicit role dispatch; rendering creates no packet, role execution or episode enrollment.

**Coordinator cold-start precedence (host):**

1. Opt-in **machine-local launcher** (operator-installed; see `docs/dev/LOCAL_COORDINATOR_LAUNCHER_ROLLOUT.md` + `docs/templates/pulseplate-coordinator-launch.example.sh`)
2. Repo helper `scripts/orchestration/local_session_bootstrap.sh` (preflight + printed recipe)
3. Direct `python3 scripts/orchestration/task_bootstrap.py ...` after `check_preflight.py`
- `scripts/orchestration/local_support_plane.py` is an **experimental non-canonical** operator KV store under gitignored `artifacts/orchestration/local_support_plane/` (override via `LOCAL_SUPPORT_PLANE_ROOT`). Mutations require `AGENT_CONTROL_ALLOWLIST` to include `local_support_plane:artifacts_kv` and a compatible `AGENT_CONTROL_EXECUTION_MODE` (see `app/security/agent_control_plane.py`). It is not orchestration SoT.
- **Advisory wiki compiler** (local-only, gitignored): `wiki_ingest.py`, `wiki_query.py`, `wiki_lint.py`, `wiki_promote.py` under `scripts/orchestration/` with shared `_wiki_compiler_support.py`. Writes markdown under `artifacts/orchestration/wiki/` and may mirror metadata to the support plane using `wiki.*` keys. See `docs/orchestration/LOCAL_WIKI_SUPPORT_PLANE.md`.

**Change detection order:**

1. Ordinary commits select the cached path delta only. Clean local default-stage
   all-files runs the configured static/security hooks with zero backend tests.
   Hosted lint explicitly selects its checked-out PR integration or push delta
   using its ci-lite environment, including fast-fail and its canary exclusion.
2. For an ordinary single feature-branch push, the installed pre-push stage
   runs one full-profile `make validate-changed` against the fetched
   `origin/${PR_SCOPE_BASE_REF:-main}` merge-base, including surviving changes
   already published on the feature branch. Set `PR_SCOPE_BASE_REF` to the
   established target name on a stacked PR. The checkout tested by the hook
   must be clean and match the outgoing commit. Record its terminal result as
   the required Make gate for that push. To capture a report, use
   `PYTEST_ADDOPTS="--junitxml=/absolute/path/backend.xml" git push`. Supply one absolute output path without
   whitespace. Other `PYTEST_ADDOPTS` values block this required stage.
   Without the native hook, the
   standalone Make target retains the main/master merge-base discovery.
3. Otherwise, direct invocation checks the configured upstream diff, then
   `origin/<current-branch>` and the main/master merge-base when no paths were
   found. If no Python or governance targets are selected, the existing
   `RECENT_COMMITS_FALLBACK` (default 10, bounded by available history) checks
   recent commits.

**Debug mode:**

- Set `PREPUSH_DEBUG=1` to print resolved upstream/base and file list
- Example: `PREPUSH_DEBUG=1 git push` will show detailed change detection info

**Output and timing:**

The native hook runner captures child output and prints the terminal hook row
when that child completes. A last completed frontend `Passed` row does not
identify the active phase or establish a frontend hang. Verify the active phase
and its terminal result; budget the complete required hook bundle plus setup.
The lint job in `.github/workflows/ci.yml` owns its CI execution budget.
When changing the hosted pre-commit budget, update the enclosing job and
Alertmanager checks together. Reserve all other step caps and five minutes
of margin. Verify both the effective defaults and any configured overrides
against the actual workflow, including pushes without image checks.

**Skip tests:**

- For `SKIP_TESTS=1`, follow [root `AGENTS.md`](../AGENTS.md) Hard Gates and approval policy.

## Evaluation validity

For evaluation-validity work, follow `docs/evals/PULSEPLATE_EVAL_VALIDITY_CONTRACT.md`.
Eval artifact sidecars with predictable filenames must use symlink-safe,
fail-closed writers. Eval JSONL validators must reject malformed fields with
`ValueError`, must not coerce raw values into accepted schema fields, and must
defensively copy validated mutable containers.

## NOOS-1B FitChef answer evaluation

- `scripts/evals/collect_fitchef_answers.py` is opt-in and local only. At the actual `collect()` entry, revalidate/deep-copy the complete 24-case manifest, require all admitted languages in holdout and actual remaining synthetic monthly quota, suppress/restore SDK preflight logging, then require a committed clean checkout, a frozen private synthetic 24-case manifest, verified Sonar pricing/parameters, isolated synthetic PRO quota/SQLite/audit state, and the private Perplexity key. The owner-approved cap is 32 actual HTTP attempts with US$0.15 reserved before each send; retain reservations after timeout and preserve incomplete-run receipts. Do not rerun for a preferred answer.
- `scripts/evals/fitchef_claim_assurance_eval.py` is offline. Require the same owner-private 32-byte replay key for packet-v2 preparation, validation and reporting; keep it out of candidate material, logs and Git. Preserve historical case-v1/rubric bytes and report missing captured fingerprints; new case-v2 must retain the actual observed canonical freeze fingerprint. Reuse only the pure `app.services.fitchef_claim_evidence_assurance` snapshot helpers for consistency, without copying their canonicalizer. Keep candidate packets blind, exact answer/source/rubric bindings strict, `abstain` separate from a support label, and report NOOS-1A structural output only as advisory. Private outputs must reuse the bounded no-follow JSONL reader and no-replace writer in `evidence_relation_audit.py`. See `docs/evals/FITCHEF_CLAIM_EVIDENCE_EVAL_V1.md` for the owning rubric.

## Security/dev-tooling regression guards

The existing collector also has the closed opt-in
`--mode ocw-nutrition-comparison` lane. It accepts exactly eight tracked RU
`EvalVariantRecord` inputs, observes the real canonical mascot POST with
isolated synthetic VIP/SQLite/quota/audit state and the active unchanged
10/minute limiter, and paces serial calls. Preserve old 24-case grammar,
output, evaluator and default mode. Local SDK `--preflight-only` serialization
is mock evidence and reserves no spend. Live capture additionally requires a
committed clean checkout, fresh private two-arm pricing evidence and the
already approved shared cap: integer 15-cent durable reservations before
each actual transport, at most 24 Sonar plus eight protected Sol slots and
32 total. Typed non-retryable failures stop the run; no new directory,
identity rotation, reset or preferred-answer retry may replenish that budget.
Before OCW preflight, bind the full generation input to the current fixture;
claim the output through immutable run publication before writing status, and
preserve the original failure while blocking retries after publication or cleanup
uncertainty.
Freeze all 16 records before a fresh no-history provider-blind assessment;
instruct it to use supplied material without tools and retain observed tool-use
evidence without claiming enforced tool disabling. Eight
paired cases are the quality units. Keep keys, salts, audit secrets and
production state outside evidence archives. Follow the full capture/rubric
contract in `docs/evals/FITCHEF_CLAIM_EVIDENCE_EVAL_V1.md`.
For already admitted captures, reuse the operator-configured macOS Keychain
service `PulsePlate.Perplexity.API` in only the collector process environment;
this source is neither a portable/global environment nor generation authority.
Collector security fixtures must explicitly set intended public or private file
and directory permissions after creation to keep controls valid under inherited
umask.

When touching Makefile devcontainer project-name generation, dependency audit
helpers, dependency-submission filters, CI risk routing, or eval artifact
writers, update the focused guards in
`tests/guards/test_security_devtooling_regression_guards.py`. Optional
RAG/vector dependency profiles must be covered consistently by pip-audit,
Python dependency submission, and CI risk-profile routing.

The standalone invariant-family episode evidence writer must keep one private,
fail-closed kernel no-replace publisher for its two fixed-root/private-mode
bundle shapes. Its focused security/dev-tooling guard is mandatory; arbitrary
path selection, overwrite, repair, delete, or a second publication bypass is
forbidden.

Use the owning worktree's Euler module: the Python interpreter does not select
its fixed store. `validate` returns a non-persisted baseline acknowledgement;
`checkpoint` explicitly retains normalized J and that acknowledgement in an
immutable receipt bound to an accepted enrollment. The optional checkpoint lane
preserves v1 receipt/source compatibility. `status` never writes and establishes
current reporting only through whole-store manifest equality. Explicit
`complete` uses caller-supplied terminal/report inputs and resumes published
evidence without inferring missing J, time or outcomes. These operations grant
no downstream authority. Follow the
[episode contract](../docs/orchestration/contracts/INVARIANT_FAMILY_REVIEW_EPISODE_CONTRACT.md#optional-lifecycle-supervision-euler-ops-1)
and its [focused tests](../tests/test_invariant_family_review_episode.py).


## Source-bound maintained compiler updates

For the existing AM/Prometheus/ORAS producer, carry the canonically authenticated
source/Q/frozen-root compiler Artifact through internal materialize/native/
build-info/inventory callers. Reify all nine existing Artifact fields with exact
types in the P owner; current booleans, x/net epochs, report names/counts/dates,
Python identity and candidate-declared fields do not select a compiler. Preserve
old tuples as historical evidence, without new execution permission. Keep the
existing returned plan/root-input and manifest shapes.

The current Caddy caller binds its authenticated Dockerfile/compiler ref to the
same native owner's expected_source before create/start/probe and forwards it
through terminal/cleanup. Admit only measured native representations; supplier
DATA/projections do not replace new native controls or post-test/build trees.
Freeze changed F/P source and current deployment-caller fingerprints in C
while keeping each workflow controller commit and its regular path, mode,
length, SHA-256 and Git blob coherent.
Do not install new helper raw pins under an old controller ref.
Derive new pins from the independently designated real C object. H updates
the affected controller in both workflows together. A joint F/P transition
moves four logical refs. A P-only change
keeps the two AM controller refs when the existing immutable F/P checkout and
its six-file material and five-template bindings still match. For Prometheus,
update both checkout refs and all six revision, length/SHA-256 and blob checks
from C's actual P object. Contract-test oracles use the immutable pins and
strict Git reader without worktree fallback. Keep historical pins explicit
and omit byte-equal paths from C's changed set while retaining them in the
reviewed source closure.
Require exact spent history and positive separate presence of the original
zero-job run before the existing T/P1/Q+PG/B/P2 sequence. ROOT designates and
verifies actual P0 and P1 under exclusive ref and dispatch custody before each
release. The prepared-null Prometheus manifest cannot consume an old tool/image
under new inputs. Keep the natural accepted-AM live-read sequence and existing
attempt, budget and evidence contracts. No private adapter, new epoch/schema,
generic OCI verifier or provider/native replay.
The dated NoSec fixture remains the renewal carrier; preserve original inline
comments and refresh the same five P coordinates/current owner bindings after
final P bytes. ROOT owns fresh cheap gates before expensive validation.
