# DEPSEC-2 · Seven npm dependencies in the web and root locks

## Authorized inventory

The operator approved exactly the seven identities below after the full
repository scan of `1bdcd7fc0fb91cb7b2726f923169fc00760b697a`. The approved
`audit-01` snapshot ended at 11:55:53 UTC on December 21, 2026. Its evidence
manifest SHA-256 is
`df948d18811cd04f033f8f6830eeca3572e72943ce631a4b05b9c11792ae4953`.
The collector returned 0 after confirming that both npm audit commands
returned 1 with findings. All three package manifests and both lock files
were enumerated from Git. Neither tree has another npm lock. The separate
`scripts/business_collateral/package.json` contains only a CommonJS type.
The candidate preserves this surface set.

The nine original frontend Dependabot alerts were #787, #790, #793–795,
#814–816 and #968. The native audit added semver in both trees and ws in
the frontend lock. No waiver, change to Dependabot settings or unrelated
direct update is part of the batch.

| Package | Base versions and count | Selected lock versions | Affected / reviewed records | Frontend lock changes | Root lock changes |
| --- | --- | --- | --- | ---: | ---: |
| cross-spawn | 7.0.6 (1) | 7.1.2 | 3 / 4 | 3 | 0 |
| glob | 14.0.2 (1) | 14.0.8 | 2 / 4 | 4 | 0 |
| i18next | 25.10.10 (1) | 26.3.4 | 1 / 3 | 5 | 0 |
| minimatch | 11.0.1 (1) | 11.0.10 | 2 / 10 | 8 | 0 |
| semver | 7.7.2, 6.3.1, 6.3.1, 7.8.4 (4) | 6.3.2 (2), 7.8.6 (2) | 1 / 3 | 9 | 3 |
| vite | 8.1.6 (1) | 8.1.7 | 1 / 31 | 70 | 0 |
| ws | 8.21.0 (1) | 8.23.0 | 1 / 8 | 3 | 0 |

## Resolver replay

The VPS replay used Linux amd64, Node 24.22.1 and npm 11.19.1 from
`node@sha256:55fb5f5a527ea2c5c4a95f963e48ef90aa38c7b346054fdc8ee9957a2b55d205`.
Each run started from clean base manifests and locks, an empty temporary
home, `NPM_CONFIG_USERCONFIG=/dev/null` and registry `https://registry.npmjs.org/`.

Use one replacement per identity. In `frontend/package.json`, set
`dependencies.i18next` to 26.3.4, `devDependencies.vite` to 8.1.7 and
the glob, minimatch and ws overrides to the selected versions above.
Resolve cross-spawn and both supported semver majors through the existing
transitive selectors. Execute from the repository root.

```bash
npm update semver --package-lock-only --ignore-scripts --no-audit --no-fund --fetch-retries=1
cd frontend
npm update semver cross-spawn --package-lock-only --ignore-scripts --no-audit --no-fund --fetch-retries=1
```

The two independent combined runs produced byte-identical output. The root
manifest remained unchanged. Only semver changed in the root lock. Both
nested Babel semver copies stayed on major 6. The frontend major 7 copy and
the root copy both resolved to 7.8.6. Cross-spawn resolved to 7.1.2.
The Storybook plugin now resolves the hoisted glob. The new Rolldown package,
its platform bindings and WebAssembly runtime follow from Vite alone.
The path-scurry relocation follows from glob. Minimatch accounts for the
nonrecursive-glob-match change.

| Surface | Base SHA-256 | Selected SHA-256 |
| --- | --- | --- |
| Root lock | `9fe0630047798a9947926f903b2b4114f5b0ccc188880dbb2c9463ea28723419` | `9cd432c85e202d7600b4655d13f79d76d513e69673c4080fab729c4941da789d` |
| Frontend manifest | `059c944ab3bb977b102f9211830aa13f8e3fd80e4868a69f83afa2858cfcce09` | `15316461dfa154792ce08b22842ecdd85823d4df412641a73b35f5f2f762ddae` |
| Frontend lock | `4203961ea017bc7063b28db3496c80b9e7f961b83ac2c65139cf5d645c635592` | `1c588b1ca07f2a4c9f56691ef95f6324f464f5bd3af5b79ae98f716965ba64a9` |

Seven more runs each applied just one replacement from the same base.
Use the same options with `npm install` after each single frontend manifest
edit, or `npm update <name>` for a transitive replacement in its owning tree.
The replay compared every changed JSON leaf, including presence and absence,
with every individual result. All 110 changes had exactly one owner.
Five manifest fields express the direct selections. The locks contain 102
frontend changes and three root changes. The complete machine comparison has
SHA-256 `a1ca04c486b9f06d5d2daab92894a137692ce6df3effaa337228db59d99daf4d`.

## Verification and limits

Clean `npm ci --no-audit --no-fund` at root and
`./scripts/frontend_npm.sh --prefix frontend ci --no-audit --no-fund`
installed both trees. Both `npm ls --all --json` commands passed.
`npm audit --json --include=dev --include=peer --include=optional` returned
zero findings in each. All ten installed versions matched their lock entries
and avoided every retained range. Redocly apply and verify passed.
`frontend/scripts/check-redocly-compat.mjs:281` protects the reviewed version
and tarball. `tests/test_frontend_dependency_guards.py:5508` binds the
inventory independently of node_modules placement.

Typecheck, foundation, UI and page lint, the production web build and
Storybook passed. Vitest reported 943 passes and one skip. The first type
generation attempt rejected ambient NODE_OPTIONS. A clean run without that
option passed with no generated API drift. The first Python guard run had
no registry route and lacked a historical Git object. The complete rerun
with registry access and the recorded object passed 995 tests. The next
run, including both spellings of bundle membership, passed 997 tests.
The added localization case switches English, Russian and Spanish, verifies
English fallback and exercises a missing key with and without a default.
The focused runtime test passed. `make openapi-check` returned 0 and
the generated schema and TypeScript types had no differences.
GitHub alert status after merge is a separate observation.

## Advisory reconciliation

The reviewed GitHub Advisory Database records were collected through
`GET /advisories?ecosystem=npm&affects=<name>&type=reviewed&per_page=100`
between 11:56:38 and 11:56:47 UTC. The test inventory retains all 200
intervals for these 63 records. A base entry outside a range means no
version in the base row for that package satisfies any interval for this
record. The candidate check includes these records too. In particular
minimatch 11.0.8 failed the subsequent 11.0.6–11.0.9 interval in
GHSA-3924-r96c-gp9w and was rejected before installation.

| Identity | GHSA | Base | Selected occurrences |
| --- | --- | --- | --- |
| cross-spawn | [GHSA-3xgq-45jj-v275](https://github.com/advisories/GHSA-3xgq-45jj-v275) | Outside ranges | Outside ranges |
| cross-spawn | [GHSA-ghv9-86vm-4v8m](https://github.com/advisories/GHSA-ghv9-86vm-4v8m) | Affected | Outside ranges |
| cross-spawn | [GHSA-m6qr-m48x-3xhh](https://github.com/advisories/GHSA-m6qr-m48x-3xhh) | Affected | Outside ranges |
| cross-spawn | [GHSA-w3gc-668g-rf8f](https://github.com/advisories/GHSA-w3gc-668g-rf8f) | Affected | Outside ranges |
| glob | [GHSA-3g3m-2fjr-6pw4](https://github.com/advisories/GHSA-3g3m-2fjr-6pw4) | Outside ranges | Outside ranges |
| glob | [GHSA-5j98-mcp5-4vw2](https://github.com/advisories/GHSA-5j98-mcp5-4vw2) | Outside ranges | Outside ranges |
| glob | [GHSA-c6wh-w8c3-cv3g](https://github.com/advisories/GHSA-c6wh-w8c3-cv3g) | Affected | Outside ranges |
| glob | [GHSA-qxr8-q827-836c](https://github.com/advisories/GHSA-qxr8-q827-836c) | Affected | Outside ranges |
| i18next | [GHSA-6jcc-5g8w-32mx](https://github.com/advisories/GHSA-6jcc-5g8w-32mx) | Affected | Outside ranges |
| i18next | [GHSA-cmh5-qc8w-xvcq](https://github.com/advisories/GHSA-cmh5-qc8w-xvcq) | Outside ranges | Outside ranges |
| i18next | [GHSA-f89g-whpf-6q9m](https://github.com/advisories/GHSA-f89g-whpf-6q9m) | Outside ranges | Outside ranges |
| minimatch | [GHSA-23c5-xmqv-rm74](https://github.com/advisories/GHSA-23c5-xmqv-rm74) | Outside ranges | Outside ranges |
| minimatch | [GHSA-3924-r96c-gp9w](https://github.com/advisories/GHSA-3924-r96c-gp9w) | Outside ranges | Outside ranges |
| minimatch | [GHSA-3ppc-4f35-3m26](https://github.com/advisories/GHSA-3ppc-4f35-3m26) | Outside ranges | Outside ranges |
| minimatch | [GHSA-7r86-cg39-jmmj](https://github.com/advisories/GHSA-7r86-cg39-jmmj) | Outside ranges | Outside ranges |
| minimatch | [GHSA-c859-jr93-m5j4](https://github.com/advisories/GHSA-c859-jr93-m5j4) | Affected | Outside ranges |
| minimatch | [GHSA-cf2h-pxjq-68xw](https://github.com/advisories/GHSA-cf2h-pxjq-68xw) | Affected | Outside ranges |
| minimatch | [GHSA-f8q6-p94x-37v3](https://github.com/advisories/GHSA-f8q6-p94x-37v3) | Outside ranges | Outside ranges |
| minimatch | [GHSA-g3hv-75wg-m249](https://github.com/advisories/GHSA-g3hv-75wg-m249) | Outside ranges | Outside ranges |
| minimatch | [GHSA-hqmv-qgp3-jx75](https://github.com/advisories/GHSA-hqmv-qgp3-jx75) | Outside ranges | Outside ranges |
| minimatch | [GHSA-hxm2-r34f-qmc5](https://github.com/advisories/GHSA-hxm2-r34f-qmc5) | Outside ranges | Outside ranges |
| semver | [GHSA-c2qf-rxjj-qqgw](https://github.com/advisories/GHSA-c2qf-rxjj-qqgw) | Outside ranges | Outside ranges |
| semver | [GHSA-rfgr-cjwv-66j6](https://github.com/advisories/GHSA-rfgr-cjwv-66j6) | Affected | Outside ranges |
| semver | [GHSA-x6fg-f45m-jf5q](https://github.com/advisories/GHSA-x6fg-f45m-jf5q) | Outside ranges | Outside ranges |
| vite | [GHSA-353f-5xf4-qw67](https://github.com/advisories/GHSA-353f-5xf4-qw67) | Outside ranges | Outside ranges |
| vite | [GHSA-356w-63v5-8wf4](https://github.com/advisories/GHSA-356w-63v5-8wf4) | Outside ranges | Outside ranges |
| vite | [GHSA-4r4m-qw57-chr8](https://github.com/advisories/GHSA-4r4m-qw57-chr8) | Outside ranges | Outside ranges |
| vite | [GHSA-4w7w-66w2-5vf9](https://github.com/advisories/GHSA-4w7w-66w2-5vf9) | Outside ranges | Outside ranges |
| vite | [GHSA-587h-7wmj-h5pm](https://github.com/advisories/GHSA-587h-7wmj-h5pm) | Outside ranges | Outside ranges |
| vite | [GHSA-64vr-g452-qvp3](https://github.com/advisories/GHSA-64vr-g452-qvp3) | Outside ranges | Outside ranges |
| vite | [GHSA-698v-4r3x-3vcv](https://github.com/advisories/GHSA-698v-4r3x-3vcv) | Outside ranges | Outside ranges |
| vite | [GHSA-859w-5945-r5v3](https://github.com/advisories/GHSA-859w-5945-r5v3) | Outside ranges | Outside ranges |
| vite | [GHSA-8g5g-mxqh-grgj](https://github.com/advisories/GHSA-8g5g-mxqh-grgj) | Outside ranges | Outside ranges |
| vite | [GHSA-8jhw-289h-jh2g](https://github.com/advisories/GHSA-8jhw-289h-jh2g) | Outside ranges | Outside ranges |
| vite | [GHSA-92r3-m2mg-pj97](https://github.com/advisories/GHSA-92r3-m2mg-pj97) | Outside ranges | Outside ranges |
| vite | [GHSA-93m4-6634-74q7](https://github.com/advisories/GHSA-93m4-6634-74q7) | Outside ranges | Outside ranges |
| vite | [GHSA-9cwx-2883-4wfx](https://github.com/advisories/GHSA-9cwx-2883-4wfx) | Outside ranges | Outside ranges |
| vite | [GHSA-9jrq-w75r-8gcw](https://github.com/advisories/GHSA-9jrq-w75r-8gcw) | Outside ranges | Outside ranges |
| vite | [GHSA-c24v-8rfc-w8vw](https://github.com/advisories/GHSA-c24v-8rfc-w8vw) | Outside ranges | Outside ranges |
| vite | [GHSA-c27g-q93r-2cwf](https://github.com/advisories/GHSA-c27g-q93r-2cwf) | Outside ranges | Outside ranges |
| vite | [GHSA-fx2h-pf6j-xcff](https://github.com/advisories/GHSA-fx2h-pf6j-xcff) | Outside ranges | Outside ranges |
| vite | [GHSA-g4jq-h2w9-997c](https://github.com/advisories/GHSA-g4jq-h2w9-997c) | Outside ranges | Outside ranges |
| vite | [GHSA-jqfw-vq24-v9c3](https://github.com/advisories/GHSA-jqfw-vq24-v9c3) | Outside ranges | Outside ranges |
| vite | [GHSA-mv48-hcvh-8jj8](https://github.com/advisories/GHSA-mv48-hcvh-8jj8) | Outside ranges | Outside ranges |
| vite | [GHSA-p4f5-76q4-ffq7](https://github.com/advisories/GHSA-p4f5-76q4-ffq7) | Affected | Outside ranges |
| vite | [GHSA-p9ff-h696-f583](https://github.com/advisories/GHSA-p9ff-h696-f583) | Outside ranges | Outside ranges |
| vite | [GHSA-qppr-rxr4-jjq2](https://github.com/advisories/GHSA-qppr-rxr4-jjq2) | Outside ranges | Outside ranges |
| vite | [GHSA-r825-w8mm-5pxw](https://github.com/advisories/GHSA-r825-w8mm-5pxw) | Outside ranges | Outside ranges |
| vite | [GHSA-rq7h-c2jc-7f22](https://github.com/advisories/GHSA-rq7h-c2jc-7f22) | Outside ranges | Outside ranges |
| vite | [GHSA-v2wj-q39q-566r](https://github.com/advisories/GHSA-v2wj-q39q-566r) | Outside ranges | Outside ranges |
| vite | [GHSA-v6wh-96g9-6wx3](https://github.com/advisories/GHSA-v6wh-96g9-6wx3) | Outside ranges | Outside ranges |
| vite | [GHSA-vfpm-58rq-9qcg](https://github.com/advisories/GHSA-vfpm-58rq-9qcg) | Outside ranges | Outside ranges |
| vite | [GHSA-vg6x-rcgg-rjx6](https://github.com/advisories/GHSA-vg6x-rcgg-rjx6) | Outside ranges | Outside ranges |
| vite | [GHSA-x574-m823-4x7w](https://github.com/advisories/GHSA-x574-m823-4x7w) | Outside ranges | Outside ranges |
| vite | [GHSA-xcj6-pq6g-qj4x](https://github.com/advisories/GHSA-xcj6-pq6g-qj4x) | Outside ranges | Outside ranges |
| ws | [GHSA-2mhh-w6q8-5hxw](https://github.com/advisories/GHSA-2mhh-w6q8-5hxw) | Outside ranges | Outside ranges |
| ws | [GHSA-37g9-w4hg-h9qr](https://github.com/advisories/GHSA-37g9-w4hg-h9qr) | Affected | Outside ranges |
| ws | [GHSA-3h5v-q93c-6h6q](https://github.com/advisories/GHSA-3h5v-q93c-6h6q) | Outside ranges | Outside ranges |
| ws | [GHSA-58qx-3vcg-4xpx](https://github.com/advisories/GHSA-58qx-3vcg-4xpx) | Outside ranges | Outside ranges |
| ws | [GHSA-5v72-xg48-5rpm](https://github.com/advisories/GHSA-5v72-xg48-5rpm) | Outside ranges | Outside ranges |
| ws | [GHSA-6663-c963-2gqg](https://github.com/advisories/GHSA-6663-c963-2gqg) | Outside ranges | Outside ranges |
| ws | [GHSA-6fc8-4gx4-v693](https://github.com/advisories/GHSA-6fc8-4gx4-v693) | Outside ranges | Outside ranges |
| ws | [GHSA-96hv-2xvq-fx4p](https://github.com/advisories/GHSA-96hv-2xvq-fx4p) | Outside ranges | Outside ranges |

If compatibility regresses, stop the next release, revert this batch as a
unit through review and re-evaluate all eleven applicable records, including
the two additional records from the native audit. Keep the release on hold
until a safe replacement is verified.
