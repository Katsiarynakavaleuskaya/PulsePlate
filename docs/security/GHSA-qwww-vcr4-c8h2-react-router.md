# GHSA-qwww-vcr4-c8h2 - React Router remediation and suppression removal

## Disposition

- Status: dependency remediation selected; exact suppression removed
- Package: `react-router`
- Base installed version: `7.18.1`
- Selected fixed version: `7.18.2`
- Advisory: <https://github.com/advisories/GHSA-qwww-vcr4-c8h2>
- Scanner snapshot: Docker Build and Push run `31258531222`, security job
  `93106014446`, Trivy analysis `1589834230`

The exact analysis reported `react-router@7.18.1` in
`frontend/package-lock.json`, severity HIGH, with fixed versions `7.18.2` and
`8.3.0`. This batch selects the compatible `7.18.2` line. It does not rely on
the earlier point-in-time RSC non-use rationale, lower severity, or continue
after a scanner failure.

## Material transition

The frontend manifest moves `react-router-dom` from `7.18.1` to `7.18.2`.
Canonical npm resolution moves both installed lock entries to `7.18.2` and
keeps the `react-router-dom` carrier edge aligned. The combined batch owner is
`docs/security/NANOID_REACT_ROUTER_ATOMIC_TRIVY_REMEDIATION_CLASS.md`; this
single-advisory note is subordinate evidence and grants no batching authority.
The permanent tracked-surface guard parses exact npm SemVer rather than PEP 440
for both manifest carriers and installed lock entries, including Node-semver's
raw 256-character maximum and JavaScript-safe numeric-component ceiling. Direct
and lock values are bounded before trimming; npm aliases and tarballs bound the
extracted version token rather than their carrier framing. It rejects affected,
prerelease (including numeric `-0`), unversioned, out-of-bounds, or open-range
`react-router-dom` declarations and any prerelease `react-router` lock entry,
while permitting future exact stable carriers outside the reconciled affected
ranges. Lock identity discovery is origin-neutral so a renamed mirror URL cannot
hide the package; canonical npm-registry provenance, tarball/version equality,
and integrity are validated only after the occurrence is found. Special-scheme
backslashes are normalized before URL parsing to match the relevant WHATWG/Node
path semantics instead of letting a target path disappear into the authority.
Repository-relative local-path carriers are resolved against the referring
tracked manifest and inherit identity only from their referenced tracked
`package.json`; this closes renamed lockless carriers without pinning topology.
Manifest tarball carriers are rejected because they lack lockfile-bound
integrity. Installed `react-router` and `react-router-dom` records are both
validated for canonical provenance, integrity, safe stable versions, and
mutual dependency alignment. Every `react-router-dom` lock artifact must also
carry an exact stable `react-router` dependency edge equal to its own version
and resolve it first to a package-local Router when present, then to the nearest
progressively hoisted validated Router occurrence. Independent safe Router
occurrences remain allowed, so the permanent guard freezes neither the lock
topology nor the pair at `7.18.2`.

The exact suppression was deleted: the former five-predicate Rego rule for
`GHSA-qwww-vcr4-c8h2` and its header reference were removed from
`trivy/ignore-policy.rego`. No replacement,
broader rule, severity exception, allowlist, or scanner bypass was added.
`scripts/ci/check_trivy_ignore_policy_expiry.py` now fails closed if any
supported Rego ignore rule or active `.trivyignore` entry can match this
advisory, while preserving the generic parser, expiry, and review-date checks
for unrelated active rules. `tests/test_trivy_ignore_policy_expiry.py` covers
exact and alternate target-capable Rego shapes, every target of a chained
`with` modifier, an active `.trivyignore` reintroduction, and
unrelated/comment-only negative controls.

Executable evidence is owned by
`scripts/ci/check_trivy_ignore_policy_expiry.py::_ignore_block_can_match_react_router_target`
(`scripts/ci/check_trivy_ignore_policy_expiry.py:355`) and
`scripts/ci/check_trivy_ignore_policy_expiry.py::_validate_react_router_rsc_trivyignore_absent`
for conservative target matching across both active sources, plus
`tests/test_trivy_ignore_policy_expiry.py::test_react_router_rsc_suppression_is_absent_and_guarded_against_reintroduction`
and
`tests/test_trivy_ignore_policy_expiry.py::test_react_router_rsc_trivyignore_reintroduction_fails_closed`
for the exact absence and adversarial reintroduction contracts. The deleted
policy surface remains anchored at `trivy/ignore-policy.rego:1`.

## Bounded claim

The recorded pre-remediation analysis proves the exact base finding. The
dependency and suppression deltas are intended to remove that finding from the
next exact-head Trivy result, but this document does not claim that a future
run has completed, that all repository vulnerabilities are absent, or that the
PR is ready. Current scanner evidence must be assessed independently.

The tracking item is
`docs/roadmap/BACKLOG_LEDGER.md#ledger-p1-react-router-rsc-advisory-monitor`.
Rollback must not restore `7.18.1` or the retired suppression; any dependency
rollback requires a separately safe version and current scanner evidence.

## December 2, 2026 successor in PR #2491

### Scope and observed finding

The owner approved a same-PR repair for the single vulnerable npm identity
`react-router`. The exact transition base is
`8dcd1cb14d625b3b4083d14ff276451b6fc42ade`. The frontend manifest pins
`react-router-dom` as the same-release carrier for installed `react-router`.
Both resolve to 7.18.2 at that base.

GitHub Code Scanning analysis `2296851614` records three HIGH results for
`react-router@7.18.2` in `frontend/package-lock.json`. The Docker workflow
used Trivy 0.74.0 on `refs/pull/2491/merge` at
`bccc17efd59a9098c5db09b6a0ade4f2860c0cb5`, the recorded checkout of the
transition base merged into main `828b282673a6ecb12c64c7bbc02881f38c8d7453`.
The remaining applicable advisories below come from the upstream inventory.
[Filesystem scanner job](https://github.com/Katsiarynakavaleuskaya/PulsePlate/actions/runs/46872386338/job/143442743161)

### Advisory inventory at the December 2 12:10 UTC cutoff

GitHub Reviewed npm results and the upstream repository advisory endpoint
reconcile to 26 published identities. The Reviewed npm record supplies the
ecosystem for a repository record with an empty ecosystem field. Four
range expressions differ between sources. Node 24.22.1 with the bundled npm
semver 7.8.5 computes the same stable union from both sources.
Six advisories apply at 7.18.2. Every remaining record has a base version
outside its affected ranges. The selected 7.18.5 is outside all 26 records.
[Upstream React Router advisories](https://github.com/remix-run/react-router/security/advisories)

| Advisory | Reviewed affected ranges | At 7.18.2 | At 7.18.5 |
| --- | --- | --- | --- |
| [GHSA-x8j4-g9rr-8j87 / CVE-2026-139998](https://github.com/advisories/GHSA-x8j4-g9rr-8j87) | `>= 6.0.0, < 7.18.3` or `>= 8.0.0, < 8.3.1` | Affected | Outside range |
| [GHSA-8wpx-2pj4-ggvx / CVE-2026-139999](https://github.com/advisories/GHSA-8wpx-2pj4-ggvx) | `>= 7.12.0, < 7.18.3` or `>= 8.0.0, < 8.3.1` | Affected | Outside range |
| [GHSA-7m2v-44vx-v55w / CVE-2026-139997](https://github.com/advisories/GHSA-7m2v-44vx-v55w) | `>= 6.4.0, < 7.18.3` or `>= 8.0.0, < 8.3.1` | Affected | Outside range |
| [GHSA-2rq8-3rm6-2w8f / CVE-2026-139995](https://github.com/advisories/GHSA-2rq8-3rm6-2w8f) | `>= 7.0.0, < 7.18.5` or `>= 8.0.0, < 8.5.1` | Affected | Outside range |
| [GHSA-qhgm-jj2j-75wj / CVE-2026-139996](https://github.com/advisories/GHSA-qhgm-jj2j-75wj) | `>= 7.0.0, < 7.18.5` or `>= 8.0.0, < 8.5.1` | Affected | Outside range |
| [GHSA-mjj8-rxh9-q8f5 / CVE-2026-139994](https://github.com/advisories/GHSA-mjj8-rxh9-q8f5) | `>= 8.0.0, < 8.4.0` or `>= 7.11.0, < 7.18.4` | Affected | Outside range |
| [GHSA-qwww-vcr4-c8h2](https://github.com/advisories/GHSA-qwww-vcr4-c8h2) | `>= 7.12.0, < 7.18.2` or `>= 8.0.0, < 8.3.0` | Outside range | Outside range |
| [GHSA-chx6-hx7r-mcp5 / CVE-2026-55685](https://github.com/advisories/GHSA-chx6-hx7r-mcp5) | `>= 7.0.0, < 7.18.0` | Outside range | Outside range |
| [GHSA-wrjc-x8rr-h8h6 / CVE-2026-53669](https://github.com/advisories/GHSA-wrjc-x8rr-h8h6) | `>= 6.0.0, < 7.18.0` | Outside range | Outside range |
| [GHSA-jjmj-jmhj-qwj2 / CVE-2026-53668](https://github.com/advisories/GHSA-jjmj-jmhj-qwj2) | `>= 7.9.6, <= 7.12.0` | Outside range | Outside range |
| [GHSA-h8fp-f39c-q6mh / CVE-2026-53667](https://github.com/advisories/GHSA-h8fp-f39c-q6mh) | `>= 7.11.0, < 7.18.0` | Outside range | Outside range |
| [GHSA-337j-9hxr-rhxg / CVE-2026-53666](https://github.com/advisories/GHSA-337j-9hxr-rhxg) | `>= 6.4.0, < 7.18.0` | Outside range | Outside range |
| [GHSA-84g9-w2xq-vcv6 / CVE-2026-53663](https://github.com/advisories/GHSA-84g9-w2xq-vcv6) | `>= 7.12.0, < 7.15.1` | Outside range | Outside range |
| [GHSA-rxv8-25v2-qmq8 / CVE-2026-34077](https://github.com/advisories/GHSA-rxv8-25v2-qmq8) | `>= 7.0.0, < 7.14.0` | Outside range | Outside range |
| [GHSA-8x6r-g9mw-2r78 / CVE-2026-42342](https://github.com/advisories/GHSA-8x6r-g9mw-2r78) | `>= 7.0.0, < 7.15.0` | Outside range | Outside range |
| [GHSA-49rj-9fvp-4h2h / CVE-2026-42211](https://github.com/advisories/GHSA-49rj-9fvp-4h2h) | `>= 7.0.0, <= 7.14.1` | Outside range | Outside range |
| [GHSA-2j2x-hqr9-3h42 / CVE-2026-40181](https://github.com/advisories/GHSA-2j2x-hqr9-3h42) | `>= 7.0.0, < 7.14.1` or `>= 6.7.0, < 6.30.4` | Outside range | Outside range |
| [GHSA-8646-j5j9-6r62 / CVE-2026-33245](https://github.com/advisories/GHSA-8646-j5j9-6r62) | `>= 7.7.0, < 7.13.2` | Outside range | Outside range |
| [GHSA-f22v-gfqf-p8f3 / CVE-2026-33244](https://github.com/advisories/GHSA-f22v-gfqf-p8f3) | `>= 7.5.1, < 7.13.2` | Outside range | Outside range |
| [GHSA-h5cw-625j-3rxh / CVE-2026-22030](https://github.com/advisories/GHSA-h5cw-625j-3rxh) | `>= 7.0.0, <= 7.11.0` | Outside range | Outside range |
| [GHSA-2w69-qvjg-hvjx / CVE-2026-22029](https://github.com/advisories/GHSA-2w69-qvjg-hvjx) | `>= 7.0.0, <= 7.11.0` | Outside range | Outside range |
| [GHSA-8v8x-cx79-35w7 / CVE-2026-21884](https://github.com/advisories/GHSA-8v8x-cx79-35w7) | `>= 7.0.0, < 7.12.0` | Outside range | Outside range |
| [GHSA-9jcx-v3wj-wh4m / CVE-2025-68470](https://github.com/advisories/GHSA-9jcx-v3wj-wh4m) | `>= 6.0.0, < 6.30.2` or `>= 7.0.0, < 7.9.6` | Outside range | Outside range |
| [GHSA-3cgp-3xvw-98x8 / CVE-2025-59057](https://github.com/advisories/GHSA-3cgp-3xvw-98x8) | `>= 7.0.0, <= 7.8.2` | Outside range | Outside range |
| [GHSA-cpj6-fhp6-mr6j / CVE-2025-43865](https://github.com/advisories/GHSA-cpj6-fhp6-mr6j) | `>= 7.0.0-pre.0, <= 7.5.1` | Outside range | Outside range |
| [GHSA-f46r-rw29-r322 / CVE-2025-43864](https://github.com/advisories/GHSA-f46r-rw29-r322) | `>= 7.2.0, <= 7.5.1` | Outside range | Outside range |

The stable-view union is `>=6.0.0,<7.18.5` or `>=8.0.0,<8.5.1`.
The existing guard continues to reject prerelease or opaque carriers and
requires canonical lock provenance and reachable Router DOM alignment.
Boundary cases cover both fixed lines and the last affected patches.
See `tests/test_root_npm_dependency_guards.py:58`.

### Resolver replay and full surface delta

The five tracked npm inputs are `package.json`, `package-lock.json`,
`frontend/package.json`, `frontend/package-lock.json`, and
`scripts/business_collateral/package.json`. Each started at the exact base.
Only the frontend manifest and lockfile changed. Two independent Linux
replays used Node 24.22.1, npm 11.19.1, explicit npmjs registry selection,
separate homes and caches, and this command from `frontend/`.

```sh
npm install --package-lock-only --save-exact react-router-dom@7.18.5
```

Both replays exited 0 and produced byte-identical output on all five paths.
The one authored field is `frontend/package.json:51`, which selects the
same-release carrier 7.18.5. npm produced the eleven lockfile fields below.

| Lock entry | Generated fields |
| --- | --- |
| Root manifest projection | `dependencies.react-router-dom` |
| `node_modules/react-router` | `version`, `resolved`, and `integrity` |
| `node_modules/react-router-dom` | `version`, `resolved`, `integrity`, and `dependencies.react-router` |
| `node_modules/react-router/node_modules/set-cookie-parser` | `version`, `resolved`, and `integrity` as 2.7.2 advances to 2.7.3 under the existing range |

### Operational verification

Trivy 0.74.0 scanned full base and dependency-candidate checkouts with the
same vulnerability database, CRITICAL/HIGH filter, ignore file, and Rego
policy. The database reports its update at 07:01:58 UTC on December 2.
The base returned 1 with exactly the three expected HIGH findings. The
repaired dependency candidate returned 0 with no CRITICAL/HIGH findings.
The frontend install uses
`scripts/frontend_npm.sh --prefix frontend ci --no-audit --no-fund`,
then the pinned Node toolchain runs frontend tests and the production build.
Current-head hosted security and merge governance remain separate gates.

Rollback requires a version independently shown safe against the current
inventory. Preserve the historical suppression removal and the live
expiry and review policy.
