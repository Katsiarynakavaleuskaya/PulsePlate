# DEPSEC-2 · Eight npm dependencies in the web and root locks

## Approved scope and base

On 24 December 2026 the operator explicitly approved the complete eight-package
set from the full repository audit of
`74f0db90f9a41d8d9b09d71a40fb049a18c5964f`, including parse5 in this PR.
The audit ended at 03:23:38 UTC. The SHA-256 of its result manifest is
`5ed965e73a8b02d4688256d742ec2815591aa47ec2a82ab3dfabccd742d68a6e`.
The root and frontend audit processes each exited 1 with findings. The
collector verified both reports and exited 0. No audit exclusions changed.

Git enumeration at base and in the candidate yields `package.json` and
`package-lock.json` at the root and under `frontend/`, plus the type-only
`scripts/business_collateral/package.json`. No other npm manifest or lock
was added, moved or removed. The nine original frontend Dependabot alerts
were #787, #790, #793–795, #814–816 and #968. The full audit also identified
semver, ws and parse5. Reconcile GitHub alert state separately after merge.

The original 21 December audit of `1bdcd7fc0fb91cb7b2726f923169fc00760b697a`
had manifest SHA-256
`df948d18811cd04f033f8f6830eeca3572e72943ce631a4b05b9c11792ae4953`.
The seven-package replay on the updated base failed the frontend audit
with one HIGH in parse5 8.0.1. The failed report SHA-256 is
`d8a51b8112b01d71cd66c05044ff991c69b6afe6c466cd039bc4290791c2f496`.
The full base audit confirmed the same occurrence before the eighth
replacement was authorized.

| Package | Base versions and count | Selected lock versions | Affected / reviewed records | Frontend lock changes | Root lock changes |
| --- | --- | --- | --- | ---: | ---: |
| cross-spawn | 7.0.6 (1) | 7.1.2 | 3 / 4 | 3 | 0 |
| glob | 14.0.2 (1) | 14.0.8 | 2 / 4 | 4 | 0 |
| i18next | 25.10.10 (1) | 26.3.4 | 1 / 3 | 5 | 0 |
| minimatch | 11.0.1 (1) | 11.0.10 | 2 / 10 | 8 | 0 |
| parse5 | 8.0.1 (1) | 8.1.1 | 1 / 1 | 7 | 0 |
| semver | 7.7.2, 6.3.1, 6.3.1, 7.8.4 (4) | 6.3.2 (2), 7.8.6 (2) | 1 / 3 | 9 | 3 |
| vite | 8.1.6 (1) | 8.1.7 | 1 / 31 | 70 | 0 |
| ws | 8.21.0 (1) | 8.23.0 | 1 / 8 | 3 | 0 |

## Reproducing the replacements

Use Linux amd64, Node 24.22.1 and npm 11.19.1 from
`node@sha256:55fb5f5a527ea2c5c4a95f963e48ef90aa38c7b346054fdc8ee9957a2b55d205`.
For every combined and single-action replay use clean base files, an empty home,
`NPM_CONFIG_USERCONFIG=/dev/null` and registry `https://registry.npmjs.org/`.

Set the existing frontend i18next dependency and Vite development dependency
to the selected versions. Update the existing glob, minimatch and ws overrides.
Request transitive replacements for cross-spawn, semver and parse5 through
the existing selectors. Run from the repository root. Set the publication
cutoff in every shell before the first resolution, including single-action
`npm install` runs. It is the start time of the first combined resolution.

```bash
export npm_config_before=2026-12-24T04:53:58Z
npm update semver --package-lock-only --ignore-scripts --no-audit --no-fund --fetch-retries=1
cd frontend
npm update semver cross-spawn parse5 --package-lock-only --ignore-scripts --no-audit --no-fund --fetch-retries=1
```

Two combined runs produced byte-identical results. Eight further runs each
started with the same base and applied only one action. Use the same options
with `npm install` after each individual manifest edit or `npm update <name>`
for each transitive selection in its owning trees. Compare every changed
JSON value, including additions and removals, against each individual replay.
Exactly one action reproduced each of the 117 changes. The five manifest
fields and the 109 frontend and three root lock changes account for the
complete delta. The comparison SHA-256 is
`d1ef80f694936e1f40bb9a9a35c3954274d45e3a11f6c08c5e0725dfc6b426c4`.

The original resolutions used the live registry. Repeating both combined
and all eight individual resolutions with the [npm publication cutoff](https://docs.npmjs.com/cli/v11/using-npm/config/#before)
reproduced the same four files and the same comparison digest. The cutoff
excludes later releases. It cannot restore withdrawn packages or altered
registry metadata. Stop if any digest differs. Use `npm ci` with the
reviewed locks for ordinary installs.

The jsdom request `^8.0.1` now resolves to parse5 8.1.1. Its `^9.0.0`
request selects entities 9.0.0. Only the parse5 replay produced those
seven lock changes. Both remain development dependencies. Both Babel
semver copies stay on major 6. The Storybook plugin uses the hoisted glob.
The path-scurry relocation follows from glob, nonrecursive-glob-match
1.1.10 from minimatch, and the Rolldown platform bindings and WebAssembly
runtime from Vite. The full es-toolkit 1.54.0 entry from #2523 is preserved.

| Surface | Base SHA-256 | Selected SHA-256 |
| --- | --- | --- |
| Root manifest | `8181e4f5b7a68c0d1219c1875a616c57ba516ac67fa272b9c01d2d1e1cbbbcbe` | `8181e4f5b7a68c0d1219c1875a616c57ba516ac67fa272b9c01d2d1e1cbbbcbe` |
| Root lock | `9fe0630047798a9947926f903b2b4114f5b0ccc188880dbb2c9463ea28723419` | `9cd432c85e202d7600b4655d13f79d76d513e69673c4080fab729c4941da789d` |
| Frontend manifest | `059c944ab3bb977b102f9211830aa13f8e3fd80e4868a69f83afa2858cfcce09` | `15316461dfa154792ce08b22842ecdd85823d4df412641a73b35f5f2f762ddae` |
| Frontend lock | `fcdc843d7a7f348667aba2b3ef9fad1e5f5e28655bc2ff325318ab39ecd83627` | `053acb59906bd391e212e204148b6abc6a9f1289dc96f0497d130ca911d3ff58` |

### Reproduce the comparison digest

Use a scratch directory with subdirectories `base`, `combined`, `repeat`
and one directory named after each of the eight packages. In each, preserve
the root and frontend manifests and locks at their original relative paths.
Use the untouched base in `base`, the two full replay outputs in `combined`
and `repeat`, and each isolated replacement output under its package name.
Use the cutoff above for every resolution. Compare the four files with the
table before running this command in the scratch directory.

Rows contain a path, its sole matching action, and the sequence
`[present_before, value_before, present_after, value_after]`. Recurse over
sorted object keys, treating lists and added or removed subtrees as single
values. Hash each individual replay file as raw bytes. Hash the comparison
object as UTF-8 JSON with sorted keys, two-space indentation, ASCII escapes
and no trailing newline. This digest covers the dependency delta. The
advisory inventory has its own digest below. Compare the printed SHA-256
with the comparison digest above and stop on any mismatch.

```bash
python3 -I -B - <<'PY'
import hashlib
import json
from pathlib import Path

def changes(before, after, path=()):
    if before == after:
        return
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(before.keys() | after.keys()):
            child = path + (key,)
            if key in before and key in after:
                yield from changes(before[key], after[key], child)
            else:
                yield child, [key in before, before.get(key), key in after, after.get(key)]
    else:
        yield path, [True, before, True, after]

actions = "semver cross-spawn i18next vite glob minimatch ws parse5".split()
evidence = {}
for name in ("package.json", "package-lock.json", "frontend/package.json", "frontend/package-lock.json"):
    base = json.loads((Path("base") / name).read_bytes())
    merged = (Path("combined") / name).read_bytes()
    if merged != (Path("repeat") / name).read_bytes():
        raise SystemExit(f"Combined replay mismatch in {name}")
    raw = {key: (Path(key) / name).read_bytes() for key in actions}
    singles = {key: dict(changes(base, json.loads(data))) for key, data in raw.items()}
    rows = []
    for path, value in changes(base, json.loads(merged)):
        owners = [key for key in actions if singles[key].get(path) == value]
        if len(owners) != 1:
            raise SystemExit(f"Unresolved ownership at {name} {path}")
        rows.append([path, owners, value])
    evidence[name] = {
        "individual": {key: hashlib.sha256(data).hexdigest() for key, data in raw.items()},
        "rows": rows,
    }

payload = json.dumps(evidence, sort_keys=True, indent=2, ensure_ascii=True).encode("utf-8")
digest = hashlib.sha256(payload).hexdigest()
print(digest)
PY
```

## Verification on the VPS

Clean `npm ci --no-audit --no-fund` at root and
`./scripts/frontend_npm.sh --prefix frontend ci --no-audit --no-fund`
installed both trees. Both `npm ls --all --json` commands passed.
`npm audit --json --include=dev --include=peer --include=optional` returned
zero findings in each. Eleven installed copies matched the locks.
Redocly apply and verify passed. The compatibility check at
`frontend/scripts/check-redocly-compat.mjs:281` retains its version and
tarball checks. The full Caddy image built successfully without publication.

TypeScript, foundation, UI and page lint, the web and Storybook builds
and type generation passed without schema drift. Vitest reported 944
passes and the existing [browser contrast skip](../roadmap/BACKLOG_LEDGER.md#ledger-p1-web-color-contrast-browser-coverage).

## Advisory reconciliation

The reviewed GitHub Advisory Database responses were retrieved with
`GET /advisories?ecosystem=npm&affects=<name>&type=reviewed&per_page=100`
between 03:26:30 and 03:26:39 UTC on 24 December. The eight response files'
checksum manifest has SHA-256
`d8b1f704b9922a1b990e8ee8172a44497054366a68bd4d463e696a5c20668ef3`.
The [frozen npm ranges](../../tests/test_frontend_dependency_guards.py#L5265)
store all 201 intervals for the eight identities, keyed by the 64 advisory IDs.
The normalized range inventory has SHA-256
`151ef6f4e82d0933663b2fb1da45a73eec9480608baf1fb13b26546495636d99`.
Read each advisory row with the matching package row above. The affected
base copies and first fixes refer to the installed release lines. A fix
for one advisory can still fall inside another advisory's range. Only
semver occurs in both locks. Its 7.7.2 copy belongs to the root, the other
three to the frontend. The two 6.3.1 copies are nested under Babel.
Fourteen additional intervals describe launch-editor or vite-plus.
For each record, “Outside ranges” means no occurrence in the corresponding
version column matches any applicable interval. Native SemVer comparison
found twelve applicable records at base and zero in the candidate. The
comparison SHA-256 is
`a774b11cdb6ba3cb9624587e68231ac314427e4df4c8c30371395e81f1afc379`.
The revised glob range `>=14.0.0, <14.0.6` still includes 14.0.2. The
independent glob floor stays at 14.0.8. The earlier minimatch 11.0.8
proposal was rejected under GHSA-3924-r96c-gp9w.

| Identity | GHSA | Base | First fix for affected line | Selected occurrences |
| --- | --- | --- | --- | --- |
| cross-spawn | [GHSA-3xgq-45jj-v275](https://github.com/advisories/GHSA-3xgq-45jj-v275) | Outside ranges | n/a | Outside ranges |
| cross-spawn | [GHSA-ghv9-86vm-4v8m](https://github.com/advisories/GHSA-ghv9-86vm-4v8m) | Affected | 7.1.0 | Outside ranges |
| cross-spawn | [GHSA-m6qr-m48x-3xhh](https://github.com/advisories/GHSA-m6qr-m48x-3xhh) | Affected | 7.1.0 | Outside ranges |
| cross-spawn | [GHSA-w3gc-668g-rf8f](https://github.com/advisories/GHSA-w3gc-668g-rf8f) | Affected | 7.1.1 | Outside ranges |
| glob | [GHSA-3g3m-2fjr-6pw4](https://github.com/advisories/GHSA-3g3m-2fjr-6pw4) | Outside ranges | n/a | Outside ranges |
| glob | [GHSA-5j98-mcp5-4vw2](https://github.com/advisories/GHSA-5j98-mcp5-4vw2) | Outside ranges | n/a | Outside ranges |
| glob | [GHSA-c6wh-w8c3-cv3g](https://github.com/advisories/GHSA-c6wh-w8c3-cv3g) | Affected | 14.0.6 | Outside ranges |
| glob | [GHSA-qxr8-q827-836c](https://github.com/advisories/GHSA-qxr8-q827-836c) | Affected | 14.0.6 | Outside ranges |
| i18next | [GHSA-6jcc-5g8w-32mx](https://github.com/advisories/GHSA-6jcc-5g8w-32mx) | Affected | 26.3.4 | Outside ranges |
| i18next | [GHSA-cmh5-qc8w-xvcq](https://github.com/advisories/GHSA-cmh5-qc8w-xvcq) | Outside ranges | n/a | Outside ranges |
| i18next | [GHSA-f89g-whpf-6q9m](https://github.com/advisories/GHSA-f89g-whpf-6q9m) | Outside ranges | n/a | Outside ranges |
| minimatch | [GHSA-23c5-xmqv-rm74](https://github.com/advisories/GHSA-23c5-xmqv-rm74) | Outside ranges | n/a | Outside ranges |
| minimatch | [GHSA-3924-r96c-gp9w](https://github.com/advisories/GHSA-3924-r96c-gp9w) | Outside ranges | n/a | Outside ranges |
| minimatch | [GHSA-3ppc-4f35-3m26](https://github.com/advisories/GHSA-3ppc-4f35-3m26) | Outside ranges | n/a | Outside ranges |
| minimatch | [GHSA-7r86-cg39-jmmj](https://github.com/advisories/GHSA-7r86-cg39-jmmj) | Outside ranges | n/a | Outside ranges |
| minimatch | [GHSA-c859-jr93-m5j4](https://github.com/advisories/GHSA-c859-jr93-m5j4) | Affected | 11.0.8 | Outside ranges |
| minimatch | [GHSA-cf2h-pxjq-68xw](https://github.com/advisories/GHSA-cf2h-pxjq-68xw) | Affected | 11.0.7 | Outside ranges |
| minimatch | [GHSA-f8q6-p94x-37v3](https://github.com/advisories/GHSA-f8q6-p94x-37v3) | Outside ranges | n/a | Outside ranges |
| minimatch | [GHSA-g3hv-75wg-m249](https://github.com/advisories/GHSA-g3hv-75wg-m249) | Outside ranges | n/a | Outside ranges |
| minimatch | [GHSA-hqmv-qgp3-jx75](https://github.com/advisories/GHSA-hqmv-qgp3-jx75) | Outside ranges | n/a | Outside ranges |
| minimatch | [GHSA-hxm2-r34f-qmc5](https://github.com/advisories/GHSA-hxm2-r34f-qmc5) | Outside ranges | n/a | Outside ranges |
| parse5 | [GHSA-wp8c-jm64-5g84](https://github.com/advisories/GHSA-wp8c-jm64-5g84) | Affected | 8.1.1 | Outside ranges |
| semver | [GHSA-c2qf-rxjj-qqgw](https://github.com/advisories/GHSA-c2qf-rxjj-qqgw) | Outside ranges | n/a | Outside ranges |
| semver | [GHSA-rfgr-cjwv-66j6](https://github.com/advisories/GHSA-rfgr-cjwv-66j6) | Affected | 6.3.2, 7.8.6 | Outside ranges |
| semver | [GHSA-x6fg-f45m-jf5q](https://github.com/advisories/GHSA-x6fg-f45m-jf5q) | Outside ranges | n/a | Outside ranges |
| vite | [GHSA-353f-5xf4-qw67](https://github.com/advisories/GHSA-353f-5xf4-qw67) | Outside ranges | n/a | Outside ranges |
| vite | [GHSA-356w-63v5-8wf4](https://github.com/advisories/GHSA-356w-63v5-8wf4) | Outside ranges | n/a | Outside ranges |
| vite | [GHSA-4r4m-qw57-chr8](https://github.com/advisories/GHSA-4r4m-qw57-chr8) | Outside ranges | n/a | Outside ranges |
| vite | [GHSA-4w7w-66w2-5vf9](https://github.com/advisories/GHSA-4w7w-66w2-5vf9) | Outside ranges | n/a | Outside ranges |
| vite | [GHSA-587h-7wmj-h5pm](https://github.com/advisories/GHSA-587h-7wmj-h5pm) | Outside ranges | n/a | Outside ranges |
| vite | [GHSA-64vr-g452-qvp3](https://github.com/advisories/GHSA-64vr-g452-qvp3) | Outside ranges | n/a | Outside ranges |
| vite | [GHSA-698v-4r3x-3vcv](https://github.com/advisories/GHSA-698v-4r3x-3vcv) | Outside ranges | n/a | Outside ranges |
| vite | [GHSA-859w-5945-r5v3](https://github.com/advisories/GHSA-859w-5945-r5v3) | Outside ranges | n/a | Outside ranges |
| vite | [GHSA-8g5g-mxqh-grgj](https://github.com/advisories/GHSA-8g5g-mxqh-grgj) | Outside ranges | n/a | Outside ranges |
| vite | [GHSA-8jhw-289h-jh2g](https://github.com/advisories/GHSA-8jhw-289h-jh2g) | Outside ranges | n/a | Outside ranges |
| vite | [GHSA-92r3-m2mg-pj97](https://github.com/advisories/GHSA-92r3-m2mg-pj97) | Outside ranges | n/a | Outside ranges |
| vite | [GHSA-93m4-6634-74q7](https://github.com/advisories/GHSA-93m4-6634-74q7) | Outside ranges | n/a | Outside ranges |
| vite | [GHSA-9cwx-2883-4wfx](https://github.com/advisories/GHSA-9cwx-2883-4wfx) | Outside ranges | n/a | Outside ranges |
| vite | [GHSA-9jrq-w75r-8gcw](https://github.com/advisories/GHSA-9jrq-w75r-8gcw) | Outside ranges | n/a | Outside ranges |
| vite | [GHSA-c24v-8rfc-w8vw](https://github.com/advisories/GHSA-c24v-8rfc-w8vw) | Outside ranges | n/a | Outside ranges |
| vite | [GHSA-c27g-q93r-2cwf](https://github.com/advisories/GHSA-c27g-q93r-2cwf) | Outside ranges | n/a | Outside ranges |
| vite | [GHSA-fx2h-pf6j-xcff](https://github.com/advisories/GHSA-fx2h-pf6j-xcff) | Outside ranges | n/a | Outside ranges |
| vite | [GHSA-g4jq-h2w9-997c](https://github.com/advisories/GHSA-g4jq-h2w9-997c) | Outside ranges | n/a | Outside ranges |
| vite | [GHSA-jqfw-vq24-v9c3](https://github.com/advisories/GHSA-jqfw-vq24-v9c3) | Outside ranges | n/a | Outside ranges |
| vite | [GHSA-mv48-hcvh-8jj8](https://github.com/advisories/GHSA-mv48-hcvh-8jj8) | Outside ranges | n/a | Outside ranges |
| vite | [GHSA-p4f5-76q4-ffq7](https://github.com/advisories/GHSA-p4f5-76q4-ffq7) | Affected | 8.1.7 | Outside ranges |
| vite | [GHSA-p9ff-h696-f583](https://github.com/advisories/GHSA-p9ff-h696-f583) | Outside ranges | n/a | Outside ranges |
| vite | [GHSA-qppr-rxr4-jjq2](https://github.com/advisories/GHSA-qppr-rxr4-jjq2) | Outside ranges | n/a | Outside ranges |
| vite | [GHSA-r825-w8mm-5pxw](https://github.com/advisories/GHSA-r825-w8mm-5pxw) | Outside ranges | n/a | Outside ranges |
| vite | [GHSA-rq7h-c2jc-7f22](https://github.com/advisories/GHSA-rq7h-c2jc-7f22) | Outside ranges | n/a | Outside ranges |
| vite | [GHSA-v2wj-q39q-566r](https://github.com/advisories/GHSA-v2wj-q39q-566r) | Outside ranges | n/a | Outside ranges |
| vite | [GHSA-v6wh-96g9-6wx3](https://github.com/advisories/GHSA-v6wh-96g9-6wx3) | Outside ranges | n/a | Outside ranges |
| vite | [GHSA-vfpm-58rq-9qcg](https://github.com/advisories/GHSA-vfpm-58rq-9qcg) | Outside ranges | n/a | Outside ranges |
| vite | [GHSA-vg6x-rcgg-rjx6](https://github.com/advisories/GHSA-vg6x-rcgg-rjx6) | Outside ranges | n/a | Outside ranges |
| vite | [GHSA-x574-m823-4x7w](https://github.com/advisories/GHSA-x574-m823-4x7w) | Outside ranges | n/a | Outside ranges |
| vite | [GHSA-xcj6-pq6g-qj4x](https://github.com/advisories/GHSA-xcj6-pq6g-qj4x) | Outside ranges | n/a | Outside ranges |
| ws | [GHSA-2mhh-w6q8-5hxw](https://github.com/advisories/GHSA-2mhh-w6q8-5hxw) | Outside ranges | n/a | Outside ranges |
| ws | [GHSA-37g9-w4hg-h9qr](https://github.com/advisories/GHSA-37g9-w4hg-h9qr) | Affected | 8.23.0 | Outside ranges |
| ws | [GHSA-3h5v-q93c-6h6q](https://github.com/advisories/GHSA-3h5v-q93c-6h6q) | Outside ranges | n/a | Outside ranges |
| ws | [GHSA-58qx-3vcg-4xpx](https://github.com/advisories/GHSA-58qx-3vcg-4xpx) | Outside ranges | n/a | Outside ranges |
| ws | [GHSA-5v72-xg48-5rpm](https://github.com/advisories/GHSA-5v72-xg48-5rpm) | Outside ranges | n/a | Outside ranges |
| ws | [GHSA-6663-c963-2gqg](https://github.com/advisories/GHSA-6663-c963-2gqg) | Outside ranges | n/a | Outside ranges |
| ws | [GHSA-6fc8-4gx4-v693](https://github.com/advisories/GHSA-6fc8-4gx4-v693) | Outside ranges | n/a | Outside ranges |
| ws | [GHSA-96hv-2xvq-fx4p](https://github.com/advisories/GHSA-96hv-2xvq-fx4p) | Outside ranges | n/a | Outside ranges |

If compatibility regresses, stop the next release, revert this batch as a
unit through review and re-evaluate all twelve applicable records. Keep the release on hold
until a safe replacement is verified.
