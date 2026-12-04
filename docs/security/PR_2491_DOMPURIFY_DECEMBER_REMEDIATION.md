# PR #2491 DOMPurify dependency remediation

## Immutable finding and source boundary

The bounded dependency unit is `npm:dompurify`. Trivy filesystem analysis `2315032732`
reported one result at `frontend/package-lock.json:5355`, where DOMPurify 3.4.17
resolved through jsPDF. The authenticated [security-scan job][scan] binds this
analysis to authored W5 `f5a9b8391a4c5dd273b7c163bf355cc5a9c12535`. GitHub
recorded the analysis on synthetic merge `455ff709dee5a305a0db78a26539cff3a52577fe`.

SARIF SHA-256: `5a9b5d867052e85429c5c5c8e068f1662e9cb9e82f72faf621bf5f97926691c2`. The captured
result is CVE-2026-144292 / [GHSA-hrxw-jjj6-2g2j][high]. The advisory was
published at 2026-12-03 23:56:52 UTC. GitHub lists versions below 3.5.0 as
affected and identifies 3.5.0 as the first fixed release.

## Dependency sources and resolver replay

The complete tracked NPM manifest and lock inventory is the same at the
authenticated PR base `828b282673a6ecb12c64c7bbc02881f38c8d7453`, published W5, and the candidate.
NPM override
`frontend/package.json:94` and lock record
`frontend/package-lock.json:5355` are the only DOMPurify occurrences. The
optional parent edge from jsPDF 4.2.1 remains `^3.3.1`.

| Path | PR base SHA-256 | W5 SHA-256 | Candidate SHA-256 |
| --- | --- | --- | --- |
| `frontend/package-lock.json` | `bdd503aca2771982c54dbc7c282fe728c1a9361d0ddd9597c72fedddece7e556` | `6b1b59d0b7acdea0fdd68fbc22c10f4777385ab909cb21b9fba0a61330dcc1d4` | `4203961ea017bc7063b28db3496c80b9e7f961b83ac2c65139cf5d645c635592` |
| `frontend/package.json` | `e07d3278a3bfee95fe86c664a833a8011ca8ab426deef2bbf40a50d75bb1fac6` | `472781aac6160fe12bf48d5bd82c2ed43486378ebdc91ef1d26fa9f59673604b` | `059c944ab3bb977b102f9211830aa13f8e3fd80e4868a69f83afa2858cfcce09` |
| `package-lock.json` | `9fe0630047798a9947926f903b2b4114f5b0ccc188880dbb2c9463ea28723419` | `9fe0630047798a9947926f903b2b4114f5b0ccc188880dbb2c9463ea28723419` | `9fe0630047798a9947926f903b2b4114f5b0ccc188880dbb2c9463ea28723419` |
| `package.json` | `8181e4f5b7a68c0d1219c1875a616c57ba516ac67fa272b9c01d2d1e1cbbbcbe` | `8181e4f5b7a68c0d1219c1875a616c57ba516ac67fa272b9c01d2d1e1cbbbcbe` | `8181e4f5b7a68c0d1219c1875a616c57ba516ac67fa272b9c01d2d1e1cbbbcbe` |
| `scripts/business_collateral/package.json` | `8005a3491db7d92f36ac66369861589f9c47123d3a7c71e643fc2c06168cd45a` | `8005a3491db7d92f36ac66369861589f9c47123d3a7c71e643fc2c06168cd45a` | `8005a3491db7d92f36ac66369861589f9c47123d3a7c71e643fc2c06168cd45a` |

The one authored action replaces exact override 3.4.17 with 3.5.0.
Node 24.22.1 and npm 11.19.1 resolved the changed override from an exact W5
copy using the official npm registry and isolated configuration. A second
copy of the exact W5 lock with only the same override edited independently
replayed offline using the fetched metadata and produced identical bytes.
The same commands also started from the exact PR base with only the
DOMPurify override changed. The base-only output and its separate offline
replay were byte-identical and selected the same DOMPurify lock record as
the W5 correction, including URL, SRI and optional dependency metadata.
The base-only output left React Router at its original 7.18.2.

The PR base-to-W5 NPM diff comes entirely from the prior reachable
[React Router correction][router]. Its exact 7.18.2 → 7.18.5 manifest
replacement and lock resolution changed the root dependency declaration,
the two React Router records, and nested `set-cookie-parser` 2.7.2 →
2.7.3. Base-to-W5 changed no DOMPurify field. Comparing the complete graphs
shows that the final candidate is the union of that prior React Router
transition and the independently replayed DOMPurify lock record. The
current replacement preserves the prior records and evidence.

```bash
npm install --package-lock-only --ignore-scripts --no-audit --no-fund --prefer-offline
npm install --package-lock-only --ignore-scripts --no-audit --no-fund --offline
npm ls jspdf dompurify --package-lock-only --all --json
```

The whole lock comparison found three changed fields in the single
DOMPurify record: version, registry tarball URL and SRI. Its optional
dependency on `@types/trusted-types ^2.0.7` stayed equal, as did the
rest of the lock graph, including both React Router records. The official
[npm version record][npm] and downloaded archive have the same SRI as the
generated lock. Native `npm ls` reported jsPDF 4.2.1 → DOMPurify 3.5.0.

## Reconciled advisory inventory

The complete [reviewed GitHub npm query][census] returned 37 advisory rows
with 41 affected intervals in one HTTP 200 response, without a pagination
link, at 2026-12-04T08:51:10Z. The reviewed inventory
SHA-256 is `e290b6fd6217f3c91d10ff684274fb4b15c250af6c711a166a4938942021f6e9`. The
resolver’s npm-semver 7.8.5 compared both exact
versions against every listed interval. The active base-applicable set
contains exactly two advisories. GHSA-94h2-9755-qfgp was withdrawn as a
duplicate of GHSA-qm7q-q8h9-jg8q. Its interval remains in the head check.
The other base-non-applicable rows remain in the head check as well.

| Reviewed advisory | CVE | Affected intervals | W5 3.4.17 | Candidate 3.5.0 |
| --- | --- | --- | --- | --- |
| [GHSA-hrxw-jjj6-2g2j](https://github.com/advisories/GHSA-hrxw-jjj6-2g2j) | CVE-2026-144292 | `< 3.5.0` | Affected | Outside every interval |
| [GHSA-qm7q-q8h9-jg8q](https://github.com/advisories/GHSA-qm7q-q8h9-jg8q) | CVE-2026-140391 | `< 3.4.18` | Affected | Outside every interval |
| [GHSA-94h2-9755-qfgp](https://github.com/advisories/GHSA-94h2-9755-qfgp) | — | `< 3.4.18` | Range matches; withdrawn duplicate | Outside every interval |
| [GHSA-cg2g-xh64-v4q7](https://github.com/advisories/GHSA-cg2g-xh64-v4q7) | — | `>= 3.4.4, <= 3.4.16` | Outside every interval | Outside every interval |
| [GHSA-mrv2-3pqr-j5jr](https://github.com/advisories/GHSA-mrv2-3pqr-j5jr) | — | `<= 3.4.16` | Outside every interval | Outside every interval |
| [GHSA-c6gr-qvv4-5v3f](https://github.com/advisories/GHSA-c6gr-qvv4-5v3f) | — | `<= 3.4.16` | Outside every interval | Outside every interval |
| [GHSA-6688-9rhm-gjv2](https://github.com/advisories/GHSA-6688-9rhm-gjv2) | — | `<= 3.4.15` | Outside every interval | Outside every interval |
| [GHSA-p98j-92pf-mc4p](https://github.com/advisories/GHSA-p98j-92pf-mc4p) | — | `>= 3.4.13, <= 3.4.15` | Outside every interval | Outside every interval |
| [GHSA-55q2-fjhq-7xh7](https://github.com/advisories/GHSA-55q2-fjhq-7xh7) | — | `<= 3.4.12` | Outside every interval | Outside every interval |
| [GHSA-jxrp-r7gx-q4j8](https://github.com/advisories/GHSA-jxrp-r7gx-q4j8) | — | `<= 3.4.11` | Outside every interval; withdrawn | Outside every interval |
| [GHSA-c2j3-45gr-mqc4](https://github.com/advisories/GHSA-c2j3-45gr-mqc4) | CVE-2026-66010 | `<= 3.4.11` | Outside every interval | Outside every interval |
| [GHSA-cmwh-pvxp-8882](https://github.com/advisories/GHSA-cmwh-pvxp-8882) | CVE-2026-65898 | `<= 3.4.10` | Outside every interval | Outside every interval |
| [GHSA-vxr8-fq34-vvx9](https://github.com/advisories/GHSA-vxr8-fq34-vvx9) | CVE-2026-65899 | `< 3.4.9` | Outside every interval | Outside every interval |
| [GHSA-gvmj-g25r-r7wr](https://github.com/advisories/GHSA-gvmj-g25r-r7wr) | CVE-2026-65900 | `>= 3.0.0, <= 3.4.7` | Outside every interval | Outside every interval |
| [GHSA-rp9w-3fw7-7cwq](https://github.com/advisories/GHSA-rp9w-3fw7-7cwq) | CVE-2026-49978 | `<= 3.4.6` | Outside every interval | Outside every interval |
| [GHSA-x4vx-rjvf-j5p4](https://github.com/advisories/GHSA-x4vx-rjvf-j5p4) | CVE-2026-65901 | `<= 3.4.6` | Outside every interval | Outside every interval |
| [GHSA-76mc-f452-cxcm](https://github.com/advisories/GHSA-76mc-f452-cxcm) | CVE-2026-65902 | `< 3.4.7` | Outside every interval | Outside every interval |
| [GHSA-hpcv-96wg-7vj8](https://github.com/advisories/GHSA-hpcv-96wg-7vj8) | CVE-2026-49458 | `<= 3.4.5` | Outside every interval | Outside every interval |
| [GHSA-r47g-fvhr-h676](https://github.com/advisories/GHSA-r47g-fvhr-h676) | CVE-2026-49459 | `<= 3.4.5` | Outside every interval | Outside every interval |
| [GHSA-87xg-pxx2-7hvx](https://github.com/advisories/GHSA-87xg-pxx2-7hvx) | CVE-2026-47423 | `= 3.4.4` | Outside every interval | Outside every interval |
| [GHSA-h7mw-gpvr-xq4m](https://github.com/advisories/GHSA-h7mw-gpvr-xq4m) | CVE-2026-41240 | `< 3.4.0` | Outside every interval | Outside every interval |
| [GHSA-crv5-9vww-q3g8](https://github.com/advisories/GHSA-crv5-9vww-q3g8) | CVE-2026-41239 | `>= 1.0.10, < 3.4.0` | Outside every interval | Outside every interval |
| [GHSA-v9jr-rg53-9pgp](https://github.com/advisories/GHSA-v9jr-rg53-9pgp) | CVE-2026-41238 | `>= 3.0.1, < 3.4.0` | Outside every interval | Outside every interval |
| [GHSA-39q2-94rc-95cp](https://github.com/advisories/GHSA-39q2-94rc-95cp) | CVE-2026-65903 | `<= 3.3.3` | Outside every interval | Outside every interval |
| [GHSA-cjmm-f4jc-qw8r](https://github.com/advisories/GHSA-cjmm-f4jc-qw8r) | CVE-2026-65912 | `<= 3.3.1` | Outside every interval | Outside every interval |
| [GHSA-cj63-jhhr-wcxv](https://github.com/advisories/GHSA-cj63-jhhr-wcxv) | CVE-2026-65913 | `<= 3.3.1` | Outside every interval | Outside every interval |
| [GHSA-h8r8-wccr-v5f2](https://github.com/advisories/GHSA-h8r8-wccr-v5f2) | CVE-2026-65914 | `< 3.3.2` | Outside every interval | Outside every interval |
| [GHSA-v2wj-7wpq-c8vv](https://github.com/advisories/GHSA-v2wj-7wpq-c8vv) | CVE-2026-0540 | `>= 3.1.3, <= 3.3.1` or `>= 2.5.3, <= 2.5.8` | Outside every interval | Outside every interval |
| [GHSA-v8jm-5vwx-cfxm](https://github.com/advisories/GHSA-v8jm-5vwx-cfxm) | CVE-2025-15599 | `>= 3.1.3, < 3.2.7` or `>= 2.5.3, <= 2.5.8` | Outside every interval | Outside every interval |
| [GHSA-vhxf-7vqr-mrjg](https://github.com/advisories/GHSA-vhxf-7vqr-mrjg) | CVE-2025-26791 | `< 3.2.4` | Outside every interval | Outside every interval |
| [GHSA-p3vf-v8qc-cwcr](https://github.com/advisories/GHSA-p3vf-v8qc-cwcr) | CVE-2024-48910 | `< 2.4.2` | Outside every interval | Outside every interval |
| [GHSA-gx9m-whjm-85jf](https://github.com/advisories/GHSA-gx9m-whjm-85jf) | CVE-2024-47875 | `< 2.5.0` or `>= 3.0.0, < 3.1.3` | Outside every interval | Outside every interval |
| [GHSA-mmhx-hmjr-r674](https://github.com/advisories/GHSA-mmhx-hmjr-r674) | CVE-2024-45801 | `< 2.5.4` or `>= 3.0.0, < 3.1.3` | Outside every interval | Outside every interval |
| [GHSA-8hgg-xxm5-3873](https://github.com/advisories/GHSA-8hgg-xxm5-3873) | CVE-2019-25155 | `< 1.0.11` | Outside every interval | Outside every interval |
| [GHSA-63q7-h895-m982](https://github.com/advisories/GHSA-63q7-h895-m982) | CVE-2020-26870 | `< 2.0.17` | Outside every interval | Outside every interval |
| [GHSA-mjjq-c88q-qhr6](https://github.com/advisories/GHSA-mjjq-c88q-qhr6) | — | `< 2.0.7` | Outside every interval | Outside every interval |
| [GHSA-chqj-j4fh-rw7m](https://github.com/advisories/GHSA-chqj-j4fh-rw7m) | CVE-2019-16728 | `< 2.0.3` | Outside every interval | Outside every interval |

The permanent readiness guard at `tests/test_frontend_dependency_guards.py:60`
raises the DOMPurify floor and exercises all three newly reconciled intervals
independently of the floor. It enumerates actual tracked npm surfaces and
checks comparable resolved versions, source integrity and the native npm
graph. The guard accepts safe future releases and rejects affected,
unparseable or prerelease occurrences.

Current-head validation and review remain required. The DOMPurify
replacement adds no suppression to the Trivy policy.

[scan]: https://github.com/Katsiarynakavaleuskaya/PulsePlate/actions/runs/47298641440/job/144926005966
[high]: https://github.com/advisories/GHSA-hrxw-jjj6-2g2j
[npm]: https://registry.npmjs.org/dompurify/3.5.0
[census]: https://api.github.com/advisories?ecosystem=npm&affects=dompurify&type=reviewed&per_page=100
[router]: https://github.com/Katsiarynakavaleuskaya/PulsePlate/commit/80b682eeee5431d4112c841185aa01f49ec7a911
