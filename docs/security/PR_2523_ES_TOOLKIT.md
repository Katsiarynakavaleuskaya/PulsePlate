# PR #2523 es-toolkit security update

## Trigger and scope

The owner authorized applicable delivery fixes within
[PR #2523](https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2523).
This change replaces only `pkg:npm/es-toolkit`. It grants no advisory
exception or authority to expand the separate npm batch.

The RDEV filesystem scan of Git revision
`6f9de70286a77b0fa1f0ce9643375c3a265044c0` on 23 December 2026 used
Trivy 0.74.0 and the 07:13:21 UTC database. It scanned the repository
with the HIGH/CRITICAL vulnerability configuration from
`.github/workflows/build.yml:633`. Its six dependency files yielded
one HIGH finding, CVE-2026-144776 in `frontend/package-lock.json:5433`.
The original report is retained with exit code 1.

## Advisory cutoff and evidence

The [GitHub npm advisory query](https://api.github.com/advisories?ecosystem=npm&affects=es-toolkit&per_page=100)
at 08:22 UTC on 23 December returned two records for this identity.

| Record | Affected interval | Base 1.47.1 | Candidate 1.54.0 |
| --- | --- | --- | --- |
| [GHSA-mc5p-3gj7-h877](https://github.com/advisories/GHSA-mc5p-3gj7-h877) | >=1.26.0 and <1.53.1 | affected | outside |
| [GHSA-9v68-h8q2-7w96](https://github.com/advisories/GHSA-9v68-h8q2-7w96) | >=1.26.0 and <1.53.1 | in range, withdrawn duplicate | outside |

The duplicate was withdrawn on 22 December at 18:43:09 UTC. The active
advisory lists 1.53.1 as the first fix. The adopted
[upstream release](https://github.com/toss/es-toolkit/releases/tag/v1.54.0)
is covered by the same range checks. The registry integrity value in the
generated lock matches the [published metadata](https://registry.npmjs.org/es-toolkit/1.54.0).

## Native replay and full dependency delta

The same five tracked npm surfaces exist at base
`1bdcd7fc0fb91cb7b2726f923169fc00760b697a`, scanned revision and candidate.
These are the root and frontend pairs of `package.json` and
`package-lock.json` plus `scripts/business_collateral/package.json`.
No manifest declares this package. The sole installed occurrence in the
frontend lock is reached through Recharts 3.8.1, whose existing selector
`^1.39.3` admits both versions.

Two isolated RDEV directories each started with the exact base frontend
manifest and lock. With Node 24.22.1, npm 11.19.1, separate empty caches,
`NPM_CONFIG_USERCONFIG=/dev/null` and `https://registry.npmjs.org/`,
both ran the following in `frontend/`.

```bash
npm update es-toolkit --package-lock-only --ignore-scripts --no-audit --no-fund --fetch-retries=1
```

Both locks agreed byte for byte. The one authored replacement selected
1.54.0. The complete JSON comparison changed only the
`packages["node_modules/es-toolkit"]` object. npm updated version, resolved
URL and SHA-512 integrity and added `tests/types` and `tests/browser-compat`
to its upstream workspaces. The installed package confirms those values.
No other dependency transitioned. All other manifest and lock blobs match
the base.

| Retained material | SHA-256 |
| --- | --- |
| GitHub advisory response | `fbac5f97cc25f634cb75001d64b58355340ace2efdefb2f19b7f70f49fd130bb` |
| Base lock | `4203961ea017bc7063b28db3496c80b9e7f961b83ac2c65139cf5d645c635592` |
| Both replay locks | `fcdc843d7a7f348667aba2b3ef9fad1e5f5e28655bc2ff325318ab39ecd83627` |
| Trivy database | `34790e6c4e28e87e38b9d14cfdc44afd2c5c0201ee31a402d95323b694085f55` |
| Original report | `15a6b0d23f8bae722e52180ca46d3003c96d0c0bf10440b8495c23a554eb5a8b` |
| Updated report | `23b2953cd5811f7d2df9caba1481d7ca6a93c0caa31a69f349481878101b9865` |

## Verification and rollback

With the same database, ignore file and Rego policy, the full updated
filesystem scan identified es-toolkit 1.54.0 and RubyZip 3.9.0 and exited
0 with no HIGH or CRITICAL findings. The npm guard rejected the old lock
on its exact advisory and passed the 15 focused cases. A clean
`make frontend-install`, the installed graph and the production frontend
build succeeded. Vitest reported 943 passed and the existing JSDOM
contrast skip. Current-head hosted checks and Caddy must verify the
published bytes independently.

If compatibility fails, hold the release and qualify a corrected compatible
version through the same native resolver. Keep the prior verified deployment
and do not restore the affected dependency or add an ignore.
