# PR 2513 npm dependency remediation

## Admission and source

The operator explicitly admitted both npm identities from the completed full-repository
filesystem scan for PR #2513. The external instruction selects DOMPurify 3.5.0
and React Router 7.18.5 through its existing same-release carrier. The scanner
identifies the cohort. The operator separately authorized the size and
privileged/frontend scope exceptions. Publication and merge have separate gates.

[Run 47424113417, job 145371732345](https://github.com/Katsiarynakavaleuskaya/PulsePlate/actions/runs/47424113417/job/145371732345)
produced [analysis 2320631715](https://api.github.com/repos/Katsiarynakavaleuskaya/PulsePlate/code-scanning/analyses/2320631715)
at 2026-12-04 21:19:58 UTC. GitHub records four results for Trivy 0.74.0,
category `.github/workflows/build.yml:security-scan`, on
`refs/pull/2513/merge` at `0470f235d2e7b70e8e0e3af053f9a2e54db0c8ce`.
Its parents are main `828b282673a6ecb12c64c7bbc02881f38c8d7453` and authored
head W `9b0a3e9d1354b78f177e50d182f40153cd00612d`. The decoded 13,077-byte
hosted SARIF has SHA-256 `cc8e41cbaafc36433d580823d5aa0c5197e168b4b20112ac8e7d9f7671b9bd58`.
Its complete result list names the same frontend lock and HIGH severity in each row.

| Installed npm identity | Scanner advisory | Fixed on the selected major |
| --- | --- | --- |
| dompurify 3.4.17 | CVE-2026-144292 | 3.5.0 |
| react-router 7.18.2 | CVE-2026-139995 | 7.18.5 |
| react-router 7.18.2 | CVE-2026-139996 | 7.18.5 |
| react-router 7.18.2 | CVE-2026-139998 | 7.18.3 |

## Governed npm inputs and authored replacements

Git enumerated the same five tracked manifest and lock paths at main, W and the
dependency candidate. Each is a regular file. The following SHA-256 values bind
the exact inputs and resulting bytes.

| Path | Main and W | Candidate |
| --- | --- | --- |
| `frontend/package-lock.json` | `bdd503aca2771982c54dbc7c282fe728c1a9361d0ddd9597c72fedddece7e556` | `4203961ea017bc7063b28db3496c80b9e7f961b83ac2c65139cf5d645c635592` |
| `frontend/package.json` | `e07d3278a3bfee95fe86c664a833a8011ca8ab426deef2bbf40a50d75bb1fac6` | `059c944ab3bb977b102f9211830aa13f8e3fd80e4868a69f83afa2858cfcce09` |
| `package-lock.json` | `9fe0630047798a9947926f903b2b4114f5b0ccc188880dbb2c9463ea28723419` | `9fe0630047798a9947926f903b2b4114f5b0ccc188880dbb2c9463ea28723419` |
| `package.json` | `8181e4f5b7a68c0d1219c1875a616c57ba516ac67fa272b9c01d2d1e1cbbbcbe` | `8181e4f5b7a68c0d1219c1875a616c57ba516ac67fa272b9c01d2d1e1cbbbcbe` |
| `scripts/business_collateral/package.json` | `8005a3491db7d92f36ac66369861589f9c47123d3a7c71e643fc2c06168cd45a` | `8005a3491db7d92f36ac66369861589f9c47123d3a7c71e643fc2c06168cd45a` |

The existing frontend `overrides.dompurify` changes from 3.4.17 to 3.5.0 at
`frontend/package.json:94`. The jsPDF 4.2.1 parent retains its optional range.
The existing `dependencies.react-router-dom` changes from 7.18.2 to 7.18.5 at
`frontend/package.json:51`. Its release selects the matching exact Router dependency.
The root manifest, root lock and collateral manifest contain no installed target.

## Linux resolver replay

Four isolated resolver directories started from the five exact W inputs.
Each used Node 24.22.1, npm 11.19.1, a separate home and cold cache, empty
user/global configuration, and `https://registry.npmjs.org/`. The DOMPurify
run changed just the override before invocation. The Router run used only
the carrier argument. Two more runs combined both actions independently.
The commands ran inside each copy of `frontend/`.

```bash
npm install --package-lock-only --ignore-scripts --no-audit --no-fund
npm install --package-lock-only --ignore-scripts --no-audit --no-fund --save-exact react-router-dom@7.18.5
```

Both combined runs produced identical bytes for the manifest and lock. A recursive
comparison of all five parsed documents verified identical package keys, disjoint
single-action changes, and exact equality of their union to both combined results.
The single-action lock SHA-256 values were
`0e3cc82a0c1140b37af4173a7621e5f017016077922abd3d4d03d150b1b76616` for DOMPurify
and `6b1b59d0b7acdea0fdd68fbc22c10f4777385ab909cb21b9fba0a61330dcc1d4` for Router.
The two combined outputs also match the frontend files in reviewed PR #2491
head `2f1738a85d8b886b7734bac3727621f5c70e323a`, which contained the earlier
corrections in `80b682eee` and `5258f7cf5`.

| Solver owner | Lock record | Every generated field |
| --- | --- | --- |
| DOMPurify | `node_modules/dompurify` | Version, tarball URL, SRI |
| Router | Root projection | `dependencies.react-router-dom` |
| Router | `node_modules/react-router-dom` | Version, tarball URL, SRI, `dependencies.react-router` |
| Router | `node_modules/react-router` | Version, tarball URL, SRI |
| Router | `node_modules/react-router/node_modules/set-cookie-parser` | Version 2.7.2 to 2.7.3, tarball URL, SRI |

The two authored scalar changes and fourteen generated lock fields account for
the entire dependency delta. `npm ls --package-lock-only --all` resolved jsPDF
4.2.1 to DOMPurify 3.5.0 and Router DOM 7.18.5 to Router 7.18.5 to
set-cookie-parser 2.7.3. The independent 3.1.0 cookie parser remained in place.

## Advisory reconciliation and postcondition

The finite cutoff is 2026-12-04 21:40:59 UTC. Four successful single-page GitHub
API responses had no next-page link. Every retained record was published and
updated by the cutoff. These SHA-256 values identify the exact raw response bytes.

| Source | UTC response | Rows | SHA-256 |
| --- | --- | --- | --- |
| [dompurify reviewed](https://api.github.com/advisories?ecosystem=npm&affects=dompurify&type=reviewed&per_page=100) | 21:40:54 | 37 | `b0b82acd060d6fa80e55f5a4e2c6ff3ab43923435c9bfa5299021453349e5340` |
| [dompurify upstream](https://api.github.com/repos/cure53/DOMPurify/security-advisories?per_page=100) | 21:40:56 | 30 | `73404a0cf9c031cd9e05b66c232329d190d44da0ba1258b44b6cfe0da1ddcc74` |
| [react-router reviewed](https://api.github.com/advisories?ecosystem=npm&affects=react-router&type=reviewed&per_page=100) | 21:40:57 | 26 | `0b37eb7cf4e606d87f21d33ad89916a161ba720f74d0ae21c5810d94e86458a2` |
| [react-router upstream](https://api.github.com/repos/remix-run/react-router/security-advisories?per_page=100) | 21:40:59 | 29 | `df48e6ae69c5a982fd4cdad52b186aedad3c66ef4141f13f331e7832f8d4d7fa` |

The GitHub Reviewed npm records and upstream repository records are joined
by GHSA identity and package name. A missing upstream ecosystem or package
name uses the same advisory's reviewed npm identity. Three upstream Router
records concern only other npm packages. The DOMPurify union has 39 identities,
including two upstream-only records. Router has 26. The tables preserve the
source-specific ranges. npm semver evaluates comma conjunctions, Unicode
less-than-or-equal signs and the inclusive “through” range after normalization.
Each row reports the union across both sources. “Outside” means the installed
stable version falls outside every listed range. The candidate versions are
outside every candidate interval for both packages.

### dompurify

| Advisory | Reviewed ranges | Upstream ranges | At 3.4.17 | At 3.5.0 |
| --- | --- | --- | --- | --- |
| [GHSA-39q2-94rc-95cp](https://github.com/advisories/GHSA-39q2-94rc-95cp) | `<= 3.3.3` | `<= 3.3.3` | Outside | Outside |
| [GHSA-4w3q-35jp-p934](https://github.com/cure53/DOMPurify/security/advisories/GHSA-4w3q-35jp-p934) | — | `<= 3.3.3` | Outside | Outside |
| [GHSA-55q2-fjhq-7xh7](https://github.com/advisories/GHSA-55q2-fjhq-7xh7) | `<= 3.4.12` | `<= 3.4.12` | Outside | Outside |
| [GHSA-63q7-h895-m982](https://github.com/advisories/GHSA-63q7-h895-m982) | `< 2.0.17` | — | Outside | Outside |
| [GHSA-6688-9rhm-gjv2](https://github.com/advisories/GHSA-6688-9rhm-gjv2) | `<= 3.4.15` | `<= 3.4.15` | Outside | Outside |
| [GHSA-76mc-f452-cxcm](https://github.com/advisories/GHSA-76mc-f452-cxcm) | `< 3.4.7` | `<= 3.4.5` | Outside | Outside |
| [GHSA-87xg-pxx2-7hvx](https://github.com/advisories/GHSA-87xg-pxx2-7hvx) | `= 3.4.4` | `3.4.4` | Outside | Outside |
| [GHSA-8hgg-xxm5-3873](https://github.com/advisories/GHSA-8hgg-xxm5-3873) | `< 1.0.11` | — | Outside | Outside |
| [GHSA-94h2-9755-qfgp](https://github.com/advisories/GHSA-94h2-9755-qfgp) | `< 3.4.18` | — | Affected, withdrawn duplicate | Outside |
| [GHSA-9p3w-6h5p-cv75](https://github.com/cure53/DOMPurify/security/advisories/GHSA-9p3w-6h5p-cv75) | — | `<= 3.3.3` | Outside | Outside |
| [GHSA-c2j3-45gr-mqc4](https://github.com/advisories/GHSA-c2j3-45gr-mqc4) | `<= 3.4.11` | `<= 3.4.11` | Outside | Outside |
| [GHSA-c6gr-qvv4-5v3f](https://github.com/advisories/GHSA-c6gr-qvv4-5v3f) | `<= 3.4.16` | `<= 3.4.16` | Outside | Outside |
| [GHSA-cg2g-xh64-v4q7](https://github.com/advisories/GHSA-cg2g-xh64-v4q7) | `>= 3.4.4, <= 3.4.16` | `>= 3.4.4, <= 3.4.16` | Outside | Outside |
| [GHSA-chqj-j4fh-rw7m](https://github.com/advisories/GHSA-chqj-j4fh-rw7m) | `< 2.0.3` | — | Outside | Outside |
| [GHSA-cj63-jhhr-wcxv](https://github.com/advisories/GHSA-cj63-jhhr-wcxv) | `<= 3.3.1` | `≤ 3.3.1` | Outside | Outside |
| [GHSA-cjmm-f4jc-qw8r](https://github.com/advisories/GHSA-cjmm-f4jc-qw8r) | `<= 3.3.1` | `≤ 3.3.1` | Outside | Outside |
| [GHSA-cmwh-pvxp-8882](https://github.com/advisories/GHSA-cmwh-pvxp-8882) | `<= 3.4.10` | `<= 3.4.10` | Outside | Outside |
| [GHSA-crv5-9vww-q3g8](https://github.com/advisories/GHSA-crv5-9vww-q3g8) | `>= 1.0.10, < 3.4.0` | `< 3.3.3` | Outside | Outside |
| [GHSA-gvmj-g25r-r7wr](https://github.com/advisories/GHSA-gvmj-g25r-r7wr) | `>= 3.0.0, <= 3.4.7` | `=3.0.0 <3.4.7` | Outside | Outside |
| [GHSA-gx9m-whjm-85jf](https://github.com/advisories/GHSA-gx9m-whjm-85jf) | `< 2.5.0` or `>= 3.0.0, < 3.1.3` | `<2.5.0` or `<3.1.3` | Outside | Outside |
| [GHSA-h7mw-gpvr-xq4m](https://github.com/advisories/GHSA-h7mw-gpvr-xq4m) | `< 3.4.0` | `<= 3.2.6` | Outside | Outside |
| [GHSA-h8r8-wccr-v5f2](https://github.com/advisories/GHSA-h8r8-wccr-v5f2) | `< 3.3.2` | `3.3.1` | Outside | Outside |
| [GHSA-hpcv-96wg-7vj8](https://github.com/advisories/GHSA-hpcv-96wg-7vj8) | `<= 3.4.5` | `<= 3.4.5` | Outside | Outside |
| [GHSA-hrxw-jjj6-2g2j](https://github.com/advisories/GHSA-hrxw-jjj6-2g2j) | `< 3.5.0` | `< 3.5.0` | Affected | Outside |
| [GHSA-jxrp-r7gx-q4j8](https://github.com/advisories/GHSA-jxrp-r7gx-q4j8) | `<= 3.4.11` | — | Outside, withdrawn | Outside |
| [GHSA-mjjq-c88q-qhr6](https://github.com/advisories/GHSA-mjjq-c88q-qhr6) | `< 2.0.7` | — | Outside | Outside |
| [GHSA-mmhx-hmjr-r674](https://github.com/advisories/GHSA-mmhx-hmjr-r674) | `< 2.5.4` or `>= 3.0.0, < 3.1.3` | `<2.5.4` or `<3.1.3` | Outside | Outside |
| [GHSA-mrv2-3pqr-j5jr](https://github.com/advisories/GHSA-mrv2-3pqr-j5jr) | `<= 3.4.16` | `<= 3.4.16` | Outside | Outside |
| [GHSA-p3vf-v8qc-cwcr](https://github.com/advisories/GHSA-p3vf-v8qc-cwcr) | `< 2.4.2` | `< 2.4.2` | Outside | Outside |
| [GHSA-p98j-92pf-mc4p](https://github.com/advisories/GHSA-p98j-92pf-mc4p) | `>= 3.4.13, <= 3.4.15` | `>= 3.4.13, <= 3.4.15` | Outside | Outside |
| [GHSA-qm7q-q8h9-jg8q](https://github.com/advisories/GHSA-qm7q-q8h9-jg8q) | `< 3.4.18` | `< 3.4.18` | Affected | Outside |
| [GHSA-r47g-fvhr-h676](https://github.com/advisories/GHSA-r47g-fvhr-h676) | `<= 3.4.5` | `<= 3.4.5` | Outside | Outside |
| [GHSA-rp9w-3fw7-7cwq](https://github.com/advisories/GHSA-rp9w-3fw7-7cwq) | `<= 3.4.6` | `<3.4.6` | Outside | Outside |
| [GHSA-v2wj-7wpq-c8vv](https://github.com/advisories/GHSA-v2wj-7wpq-c8vv) | `>= 3.1.3, <= 3.3.1` or `>= 2.5.3, <= 2.5.8` | — | Outside | Outside |
| [GHSA-v8jm-5vwx-cfxm](https://github.com/advisories/GHSA-v8jm-5vwx-cfxm) | `>= 3.1.3, < 3.2.7` or `>= 2.5.3, <= 2.5.8` | — | Outside | Outside |
| [GHSA-v9jr-rg53-9pgp](https://github.com/advisories/GHSA-v9jr-rg53-9pgp) | `>= 3.0.1, < 3.4.0` | `3.0.1 through 3.3.3` | Outside | Outside |
| [GHSA-vhxf-7vqr-mrjg](https://github.com/advisories/GHSA-vhxf-7vqr-mrjg) | `< 3.2.4` | — | Outside | Outside |
| [GHSA-vxr8-fq34-vvx9](https://github.com/advisories/GHSA-vxr8-fq34-vvx9) | `< 3.4.9` | `3.0.0` | Outside | Outside |
| [GHSA-x4vx-rjvf-j5p4](https://github.com/advisories/GHSA-x4vx-rjvf-j5p4) | `<= 3.4.6` | `<= 3.4.6` | Outside | Outside |

### react-router

| Advisory | Reviewed ranges | Upstream ranges | At 7.18.2 | At 7.18.5 |
| --- | --- | --- | --- | --- |
| [GHSA-2j2x-hqr9-3h42](https://github.com/advisories/GHSA-2j2x-hqr9-3h42) | `>= 7.0.0, < 7.14.1` or `>= 6.7.0, < 6.30.4` | `>=7.0.0,<7.14.1` or `>=6.7.0,<6.30.4` | Outside | Outside |
| [GHSA-2rq8-3rm6-2w8f](https://github.com/advisories/GHSA-2rq8-3rm6-2w8f) | `>= 7.0.0, < 7.18.5` or `>= 8.0.0, < 8.5.1` | `>=7.0.0, <7.18.5` or `>=8.0.0, <8.5.1` | Affected | Outside |
| [GHSA-2w69-qvjg-hvjx](https://github.com/advisories/GHSA-2w69-qvjg-hvjx) | `>= 7.0.0, <= 7.11.0` | `>=7.0.0,<=7.11.0` | Outside | Outside |
| [GHSA-337j-9hxr-rhxg](https://github.com/advisories/GHSA-337j-9hxr-rhxg) | `>= 6.4.0, < 7.18.0` | `>= 6.4.0,<7.18.0` | Outside | Outside |
| [GHSA-3cgp-3xvw-98x8](https://github.com/advisories/GHSA-3cgp-3xvw-98x8) | `>= 7.0.0, <= 7.8.2` | `>=7.0.0, <=7.8.2` | Outside | Outside |
| [GHSA-49rj-9fvp-4h2h](https://github.com/advisories/GHSA-49rj-9fvp-4h2h) | `>= 7.0.0, <= 7.14.1` | `>= 7.0.0,<= 7.14.1` | Outside | Outside |
| [GHSA-7m2v-44vx-v55w](https://github.com/advisories/GHSA-7m2v-44vx-v55w) | `>= 6.4.0, < 7.18.3` or `>= 8.0.0, < 8.3.1` | `>=6.4.0, <7.18.3` or `>=8.0.0, <8.3.1` | Affected | Outside |
| [GHSA-84g9-w2xq-vcv6](https://github.com/advisories/GHSA-84g9-w2xq-vcv6) | `>= 7.12.0, < 7.15.1` | `>=7.12.0,<7.15.1` | Outside | Outside |
| [GHSA-8646-j5j9-6r62](https://github.com/advisories/GHSA-8646-j5j9-6r62) | `>= 7.7.0, < 7.13.2` | `>=7.7.0,<7.13.2` | Outside | Outside |
| [GHSA-8v8x-cx79-35w7](https://github.com/advisories/GHSA-8v8x-cx79-35w7) | `>= 7.0.0, < 7.12.0` | `>=7.0.0,<=7.11.0` | Outside | Outside |
| [GHSA-8wpx-2pj4-ggvx](https://github.com/advisories/GHSA-8wpx-2pj4-ggvx) | `>= 7.12.0, < 7.18.3` or `>= 8.0.0, < 8.3.1` | `>=7.12.0, <7.18.3` or `>=8.0.0, <8.3.1` | Affected | Outside |
| [GHSA-8x6r-g9mw-2r78](https://github.com/advisories/GHSA-8x6r-g9mw-2r78) | `>= 7.0.0, < 7.15.0` | `>=7.0.0,<7.15.0` | Outside | Outside |
| [GHSA-9jcx-v3wj-wh4m](https://github.com/advisories/GHSA-9jcx-v3wj-wh4m) | `>= 6.0.0, < 6.30.2` or `>= 7.0.0, < 7.9.6` | `>=6.0.0,<=6.30.1` or `>=7.0.0,<=7.9.5` | Outside | Outside |
| [GHSA-chx6-hx7r-mcp5](https://github.com/advisories/GHSA-chx6-hx7r-mcp5) | `>= 7.0.0, < 7.18.0` | `>=7.0.0,< 7.18.0` | Outside | Outside |
| [GHSA-cpj6-fhp6-mr6j](https://github.com/advisories/GHSA-cpj6-fhp6-mr6j) | `>= 7.0.0-pre.0, <= 7.5.1` | `>= 7.0, <= 7.5.1` | Outside | Outside |
| [GHSA-f22v-gfqf-p8f3](https://github.com/advisories/GHSA-f22v-gfqf-p8f3) | `>= 7.5.1, < 7.13.2` | `>=7.5.1,<7.13.2` | Outside | Outside |
| [GHSA-f46r-rw29-r322](https://github.com/advisories/GHSA-f46r-rw29-r322) | `>= 7.2.0, <= 7.5.1` | `>= 7.2.0, <= 7.5.1` | Outside | Outside |
| [GHSA-h5cw-625j-3rxh](https://github.com/advisories/GHSA-h5cw-625j-3rxh) | `>= 7.0.0, <= 7.11.0` | `>=7.0.0,<7.12.0` | Outside | Outside |
| [GHSA-h8fp-f39c-q6mh](https://github.com/advisories/GHSA-h8fp-f39c-q6mh) | `>= 7.11.0, < 7.18.0` | `>=7.11.0,<7.18.0` | Outside | Outside |
| [GHSA-jjmj-jmhj-qwj2](https://github.com/advisories/GHSA-jjmj-jmhj-qwj2) | `>= 7.9.6, <= 7.12.0` | `>=7.9.6,<=7.12.0` | Outside | Outside |
| [GHSA-mjj8-rxh9-q8f5](https://github.com/advisories/GHSA-mjj8-rxh9-q8f5) | `>= 8.0.0, < 8.4.0` or `>= 7.11.0, < 7.18.4` | `>=8.0.0, <8.4.0` or `>=7.11.0, <7.18.4` | Affected | Outside |
| [GHSA-qhgm-jj2j-75wj](https://github.com/advisories/GHSA-qhgm-jj2j-75wj) | `>= 7.0.0, < 7.18.5` or `>= 8.0.0, < 8.5.1` | `>=7.0.0, <7.18.5` or `>=8.0.0, <8.5.1` | Affected | Outside |
| [GHSA-qwww-vcr4-c8h2](https://github.com/advisories/GHSA-qwww-vcr4-c8h2) | `>= 7.12.0, < 7.18.2` or `>= 8.0.0, < 8.3.0` | `>= 7.12.0, < 7.18.2` or `>= 8.0.0, < 8.3.0` | Outside | Outside |
| [GHSA-rxv8-25v2-qmq8](https://github.com/advisories/GHSA-rxv8-25v2-qmq8) | `>= 7.0.0, < 7.14.0` | `>=7.0.0,<7.14.0` | Outside | Outside |
| [GHSA-wrjc-x8rr-h8h6](https://github.com/advisories/GHSA-wrjc-x8rr-h8h6) | `>= 6.0.0, < 7.18.0` | `>= 6.0.0,<7.18.0` | Outside | Outside |
| [GHSA-x8j4-g9rr-8j87](https://github.com/advisories/GHSA-x8j4-g9rr-8j87) | `>= 6.0.0, < 7.18.3` or `>= 8.0.0, < 8.3.1` | `>=6.0.0, <7.18.3` or `>=8.0.0, <8.3.1` | Affected | Outside |

Two active DOMPurify advisories and six active Router advisories apply at W.
Withdrawn GHSA-94h2-9755-qfgp duplicates GHSA-qm7q-q8h9-jg8q. Its affected
range remains in the candidate check. The DOMPurify floor of 3.5.0 covers all
39 identities. The Router stable affected union is `>=6.0.0 <7.18.5` or
`>=8.0.0 <8.5.1`. The existing guards check current manifest and lock occurrences,
reject opaque carriers, and retain independent vulnerable and safe controls in
`tests/test_frontend_dependency_guards.py:60` and `tests/test_root_npm_dependency_guards.py:58`.

The same two live-source guard entry points ran against W and the replacements.
At W both rejected their affected versions (DOMPurify below its floor and Router
inside the affected interval). With the replacements both passed in 15.96 seconds.
The two upstream-only DOMPurify controls independently exercise 3.3.3 and 3.3.4
on opposite sides of their intervals.

## Native filesystem verification

Trivy 0.74.0 evaluated the full Linux source tree before and after applying
the dependency replacements. Both runs used the same scanner binary
(`d89bcc6510a267f11b773398cbf1be5520ce39f9e8b6633178c4487f05b7d791`),
database (`d576cbcaf338f478512f8c554b8eb9260000a1d6ea3c73664993f72dbd1ca7a2`,
updated 2026-12-04 13:10:37 UTC), tracked policy and ignore file.
Both hashes were checked again after scanning. The full scan used the workflow
vulnerability scanner, HIGH/CRITICAL filter, `trivy` skip directory, and SARIF
output with failure exit code 1. An immutable local cache supplied the database.

| Linux filesystem | Exit | Parsed SARIF results |
| --- | --- | --- |
| Authored W | 1 | Exactly the four HIGHs from hosted analysis 2320631715 at the same frontend lock |
| W with only the two npm replacements and resolver closure | 0 | Zero results |

The base control and repaired dependency projection each scanned six
language-specific files. These results cover the dependency projection and
the recorded database. Final integrated source, hosted checks and merge
require separate evidence. A rollback requires freshly validated safe versions
for both identities. Retain the existing scanner configuration and suppressions.
