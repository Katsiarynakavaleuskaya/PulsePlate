# AC-02B dependency verification

## Snapshot and scope

The operator requested corrections for the dependencies identified while
integrating AC-02B. The npm batch and offline Python profile are evaluated
independently against base `28e9eabea692e2bce34b1d02bc6ebc56d58a7849`.
A report does not grant release or rollout authority.

The full npm audit completed on the isolated Linux VPS on 2026-12-31 at
11:17:57 UTC after #2550. The report manifest SHA-256 is
`98f1b2c6dffa8ec793ca813f8e3ba383bea8c685a0aa45efcc6afd5a624921d4`.
The root tree had no findings. The frontend returned 1 with five affected
packages and three dependent reports for the Storybook React integration,
its React docgen plugin and Redocly. The last three resolve through glob or
js-yaml. Both trees include optional, peer and development dependencies.
The fifth tracked npm file, `scripts/business_collateral/package.json`,
contains only a module type. The two root files remain unchanged.

The four frontend overrides in `frontend/package.json:92` each have one
corresponding lock entry. Both installed trees matched the selected versions.
The original Dependabot alerts are #982, #984–987 and #989–990.
The registry also reported GHSA-rx28-c24h-x234 for ws.
A later check found #992 and #996. The new audit accounts for all 13
applicable npm advisories. GHSA-69rp-mmxg-f33g covers both minimatch and
`@isaacs/nonrecursive-glob-match`. The latter moves from 1.1.10 to 1.1.14
through the minimatch dependency on `^1.1.14`. Its sole lock entry has no
independent override. Individual replays assign its changes to minimatch.

| Package | Base | Selected | Changed lock values | Additional resolver changes |
| --- | --- | --- | ---: | --- |
| glob | 14.0.8 | 15.0.20 | 13 | path-scurry 4.1.8 and removal of minipass |
| minimatch | 11.0.10 | 11.0.31 | 11 | brace-expansion 5.1.6 and @isaacs/nonrecursive-glob-match 1.1.14 |
| ws | 8.23.0 | 8.23.4 | 3 | None |
| js-yaml | 4.3.2 | 4.3.3 | 3 | None |

## Reproduction

Use Node 24.22.1 and npm 11.19.1 on Linux amd64. For each row, restore the
two base frontend files and set just that override. Repeat twice with all
four changes. Use the following command from the clean frontend directory.

```bash
export NPM_CONFIG_USERCONFIG=/dev/null
export npm_config_registry=https://registry.npmjs.org/
export npm_config_before=2026-12-31T02:02:15Z
npm install --package-lock-only --ignore-scripts --no-audit --no-fund --fetch-retries=1
```

Both combined runs matched byte for byte. Each changed JSON path and its
old/new value pair matched exactly one individual replay. Added and removed
keys are compared as whole values. No other dependency movement was observed.
The per-action replay record SHA-256 is
`02f76441a27a7128749856262d4c386762e0307f726623d6bed91c3d146163ab`.

| Surface | Base SHA-256 | Candidate SHA-256 |
| --- | --- | --- |
| frontend/package.json | `f70244e01c15f0655609fe5539759db26715e222c0a455b0e7f8d5601f507b30` | `5a836314f2eb14b2f9dc2f0b066aa0b82f2a634490379646dc882840da4f9be0` |
| frontend/package-lock.json | `053acb59906bd391e212e204148b6abc6a9f1289dc96f0497d130ca911d3ff58` | `bb0bb08111eb4043adbd37c4836b9194a3a3c98c6213ac270e2f5f6d220d7c5e` |
| requirements-data.in | `6f20756aa9800e7773617e4577edf9eca9648b2444fcbab0651254af3656a46c` | `bf3d3c3e1cf16235caba1a762067cc4c8af07b82c37003a32717091767f48147` |
| requirements-data.txt | `1d6ccad5c345d99ef0e67fc85c6eea5350a1e4aed839e0aeb132beb393712792` | `b52c6e552841a1aabef9399effe9f7b6f7b50c1da231ab0fa7ae4a2e67524814` |

Clean root and frontend installs used the existing frontend npm wrapper.
The first frontend install correctly rejected a stale minimatch pin in the
Redocly check. The revised check still requires the package name, absolute
registry URL, exact version and integrity. Both `npm ls --all --json` and
`npm audit --json --include=dev --include=peer --include=optional` returned
zero in each tree. Web lint and build passed. Vitest reported 950 passes
and one existing skipped contrast test.

## Offline data profile

The independent Python finding #983 affects the one PyArrow pin in
`requirements-data.txt:15`. The only declared range is in
`requirements-data.in:12`. Its lower bound moved from 25.0.0 to 26.0.1,
with the upper bound moved from 26 to 27 to admit the patched release.
No runtime, CI-lite or container package was added. Two builds through the
approved private proxy using Python 3.13.14, pip 26.1.2 and pip-tools 7.6.1
reproduced both files without any transitive dependency changes.

```bash
LOCK_PROFILES=data UPGRADE_PACKAGES=pyarrow==26.0.1 make requirements-locks
```

The isolated Parquet exercise initially failed for empty dictionaries,
including a nested source payload. The food writer now stores the three
variable provenance fields as JSON strings under their existing names,
alongside JSON flags. This changes the physical encoding of populated
provenance columns. Readers must decode those columns as JSON.
The offline exercise verified populated and empty food provenance and a
recipe round trip with PyArrow 26.0.1 and pandas 3.0.3. The recipe writer also
requires SQLite FTS5. The first SDK lacked it. The successful run used the
pinned Python 3.13.14 image with SQLite 3.40.1 and FTS5.

## Reconciled advisories

The GitHub advisory inventory was read on December 31 at 00:11 UTC
and refreshed at 11:21 UTC for five npm packages. The 48 npm advisories
yield 49 package and advisory pairs.
The normalized range inventory SHA-256 is
`1afda213d693240878a45c37891935dd9fa7c7cf3f3e083b5439fada45fdc74c`.
Each row compares the single corresponding base and candidate version
against all listed ranges. Separate ranges are alternatives. A clear base
means its version lies outside every indicated range. No exemption was used.

| Name | Advisory | Affected ranges | Base | Candidate |
| --- | --- | --- | --- | --- |
| glob | [GHSA-3g3m-2fjr-6pw4](https://github.com/advisories/GHSA-3g3m-2fjr-6pw4) | `>=14.0.0,<=14.0.1` or `>=9.0.0,<13.0.7` | clear | clear |
| glob | [GHSA-5j98-mcp5-4vw2](https://github.com/advisories/GHSA-5j98-mcp5-4vw2) | `>=11.0.0,<11.1.0` or `>=10.2.0,<10.5.0` | clear | clear |
| glob | [GHSA-c2rc-mfgr-7g6v](https://github.com/advisories/GHSA-c2rc-mfgr-7g6v) | `>=14.0.0,<14.0.9` or `>=15.0.0,<15.0.3` | affected | clear |
| glob | [GHSA-c6wh-w8c3-cv3g](https://github.com/advisories/GHSA-c6wh-w8c3-cv3g) | `>=14.0.0,<14.0.6` | clear | clear |
| glob | [GHSA-hp5p-9wvv-f553](https://github.com/advisories/GHSA-hp5p-9wvv-f553) | `>=14.0.6,<14.0.8` or `>=15.0.0,<15.0.1` | clear | clear |
| glob | [GHSA-ph72-6qx5-m2gq](https://github.com/advisories/GHSA-ph72-6qx5-m2gq) | `>=10.4.0,<=15.0.4` | affected | clear |
| glob | [GHSA-qxr8-q827-836c](https://github.com/advisories/GHSA-qxr8-q827-836c) | `>=13.0.5,<=14.0.5` | clear | clear |
| glob | [GHSA-w4g8-mp59-hhc3](https://github.com/advisories/GHSA-w4g8-mp59-hhc3) | `>=9.2.0,<15.0.14` | affected | clear |
| js-yaml | [GHSA-2883-xcg3-v3hh](https://github.com/advisories/GHSA-2883-xcg3-v3hh) | `>=4.0.0,<4.3.2` or `>=3.0.0,<3.15.2` | clear | clear |
| js-yaml | [GHSA-2pr6-76vf-7546](https://github.com/advisories/GHSA-2pr6-76vf-7546) | `<3.13.0` | clear | clear |
| js-yaml | [GHSA-2xrw-5p2q-h55j](https://github.com/advisories/GHSA-2xrw-5p2q-h55j) | `>=3.0.0,<3.15.3` or `>=4.0.0,<4.3.3` | affected | clear |
| js-yaml | [GHSA-52cp-r559-cp3m](https://github.com/advisories/GHSA-52cp-r559-cp3m) | `>=3.0.0,<3.15.0` or `>=4.0.0,<4.3.0` | clear | clear |
| js-yaml | [GHSA-5p4m-2wfm-xmqj](https://github.com/advisories/GHSA-5p4m-2wfm-xmqj) | `>=4.0.0,<4.3.1` or `>=3.0.0,<3.15.1` | clear | clear |
| js-yaml | [GHSA-724g-mxrg-4qvm](https://github.com/advisories/GHSA-724g-mxrg-4qvm) | `>=5.0.0,<=5.2.0` | clear | clear |
| js-yaml | [GHSA-8j8c-7jfh-h6hx](https://github.com/advisories/GHSA-8j8c-7jfh-h6hx) | `<3.13.1` | clear | clear |
| js-yaml | [GHSA-g796-fgmg-93mv](https://github.com/advisories/GHSA-g796-fgmg-93mv) | `>=5.0.0,<=5.1.0` | clear | clear |
| js-yaml | [GHSA-h67p-54hq-rp68](https://github.com/advisories/GHSA-h67p-54hq-rp68) | `>=4.0.0,<=4.1.1` or `<3.15.0` | clear | clear |
| js-yaml | [GHSA-mh29-5h37-fv8m](https://github.com/advisories/GHSA-mh29-5h37-fv8m) | `>=4.0.0,<4.1.1` or `<3.14.2` | clear | clear |
| js-yaml | [GHSA-pm4m-ph32-ghv5](https://github.com/advisories/GHSA-pm4m-ph32-ghv5) | `>=5.0.0,<=5.2.1` | clear | clear |
| js-yaml | [GHSA-r3ph-w7gj-g6xm](https://github.com/advisories/GHSA-r3ph-w7gj-g6xm) | `>=5.0.0,<=5.4.0` | clear | clear |
| js-yaml | [GHSA-xxvw-45rp-3mj2](https://github.com/advisories/GHSA-xxvw-45rp-3mj2) | `<2.0.5` | clear | clear |
| minimatch | [GHSA-23c5-xmqv-rm74](https://github.com/advisories/GHSA-23c5-xmqv-rm74) | `>=10.0.0,<10.2.3` or `>=9.0.0,<9.0.7` or `>=8.0.0,<8.0.6` or `>=7.0.0,<7.4.8` or `>=6.0.0,<6.2.2` or `>=5.0.0,<5.1.8` or `>=4.0.0,<4.2.5` or `<3.1.4` | clear | clear |
| minimatch | [GHSA-2mvf-44v5-7m6v](https://github.com/advisories/GHSA-2mvf-44v5-7m6v) | `>=11.0.6,<=11.0.10` | affected | clear |
| minimatch | [GHSA-3924-r96c-gp9w](https://github.com/advisories/GHSA-3924-r96c-gp9w) | `>=11.0.6,<=11.0.9` | clear | clear |
| minimatch | [GHSA-3ppc-4f35-3m26](https://github.com/advisories/GHSA-3ppc-4f35-3m26) | `>=10.0.0,<10.2.1` or `>=9.0.0,<9.0.6` or `>=8.0.0,<8.0.5` or `>=7.0.0,<7.4.7` or `>=6.0.0,<6.2.1` or `>=5.0.0,<5.1.7` or `>=4.0.0,<4.2.4` or `<3.1.3` | clear | clear |
| minimatch | [GHSA-49wm-jrhm-7jr8](https://github.com/advisories/GHSA-49wm-jrhm-7jr8) | `>=11.0.3,<=11.0.11` | affected | clear |
| @isaacs/nonrecursive-glob-match | [GHSA-69rp-mmxg-f33g](https://github.com/advisories/GHSA-69rp-mmxg-f33g) | `>=1.0.1,<=1.1.10` | affected | clear |
| minimatch | [GHSA-69rp-mmxg-f33g](https://github.com/advisories/GHSA-69rp-mmxg-f33g) | `>=11.0.0,<=11.0.22` | affected | clear |
| minimatch | [GHSA-7r86-cg39-jmmj](https://github.com/advisories/GHSA-7r86-cg39-jmmj) | `>=10.0.0,<10.2.3` or `>=9.0.0,<9.0.7` or `>=8.0.0,<8.0.6` or `>=7.0.0,<7.4.8` or `>=6.0.0,<6.2.2` or `>=5.0.0,<5.1.8` or `>=4.0.0,<4.2.5` or `<3.1.3` | clear | clear |
| minimatch | [GHSA-c859-jr93-m5j4](https://github.com/advisories/GHSA-c859-jr93-m5j4) | `>=7.4.0,<=11.0.7` | clear | clear |
| minimatch | [GHSA-cf2h-pxjq-68xw](https://github.com/advisories/GHSA-cf2h-pxjq-68xw) | `>=11.0.0,<=11.0.6` | clear | clear |
| minimatch | [GHSA-f8q6-p94x-37v3](https://github.com/advisories/GHSA-f8q6-p94x-37v3) | `<3.0.5` | clear | clear |
| minimatch | [GHSA-g3hv-75wg-m249](https://github.com/advisories/GHSA-g3hv-75wg-m249) | `>=7.0.0,<11.0.1` | clear | clear |
| minimatch | [GHSA-hqmv-qgp3-jx75](https://github.com/advisories/GHSA-hqmv-qgp3-jx75) | `>=11.0.3,<=11.0.7` | clear | clear |
| minimatch | [GHSA-hxm2-r34f-qmc5](https://github.com/advisories/GHSA-hxm2-r34f-qmc5) | `<3.0.2` | clear | clear |
| minimatch | [GHSA-p9q2-3w37-w9wr](https://github.com/advisories/GHSA-p9q2-3w37-w9wr) | `>=11.0.0,<11.0.25` | affected | clear |
| minimatch | [GHSA-x3pc-7mcg-p4r2](https://github.com/advisories/GHSA-x3pc-7mcg-p4r2) | `>=11.0.8,<11.0.14` | affected | clear |
| pyarrow | [GHSA-5wvp-7f3h-6wmm](https://github.com/advisories/GHSA-5wvp-7f3h-6wmm) | `>=0.14.0,<14.0.1` | clear | clear |
| pyarrow | [GHSA-8cw2-jv5c-c825](https://github.com/advisories/GHSA-8cw2-jv5c-c825) | `>=0.14.0,<0.15.1` | clear | clear |
| pyarrow | [GHSA-9v8h-qqgm-4m35](https://github.com/advisories/GHSA-9v8h-qqgm-4m35) | `>=0.14.0,<26.0.1` | affected | clear |
| pyarrow | [GHSA-cjw4-2w9r-r8mv](https://github.com/advisories/GHSA-cjw4-2w9r-r8mv) | `>=0.12.0,<0.15.1` | clear | clear |
| pyarrow | [GHSA-rgxp-2hwp-jwgg](https://github.com/advisories/GHSA-rgxp-2hwp-jwgg) | `>=15.0.0,<23.0.1` | clear | clear |
| ws | [GHSA-25qv-j4h4-x525](https://github.com/advisories/GHSA-25qv-j4h4-x525) | `>=2.0.0,<5.2.10` or `>=6.0.0,<6.2.9` or `>=7.0.0,<7.5.16` or `>=8.0.0,<8.23.4` | affected | clear |
| ws | [GHSA-2mhh-w6q8-5hxw](https://github.com/advisories/GHSA-2mhh-w6q8-5hxw) | `<1.0.1` | clear | clear |
| ws | [GHSA-37g9-w4hg-h9qr](https://github.com/advisories/GHSA-37g9-w4hg-h9qr) | `<5.2.8` or `>=6.0.0,<6.2.7` or `>=7.0.0,<7.5.14` or `>=8.0.0,<8.23.0` | clear | clear |
| ws | [GHSA-3h5v-q93c-6h6q](https://github.com/advisories/GHSA-3h5v-q93c-6h6q) | `>=2.1.0,<5.2.4` or `>=6.0.0,<6.2.3` or `>=7.0.0,<7.5.10` or `>=8.0.0,<8.17.1` | clear | clear |
| ws | [GHSA-58qx-3vcg-4xpx](https://github.com/advisories/GHSA-58qx-3vcg-4xpx) | `>=8.0.0,<8.20.1` | clear | clear |
| ws | [GHSA-5v72-xg48-5rpm](https://github.com/advisories/GHSA-5v72-xg48-5rpm) | `>=2.0.0,<3.3.1` or `>=0.6.0,<1.1.5` | clear | clear |
| ws | [GHSA-6663-c963-2gqg](https://github.com/advisories/GHSA-6663-c963-2gqg) | `<1.1.1` | clear | clear |
| ws | [GHSA-6fc8-4gx4-v693](https://github.com/advisories/GHSA-6fc8-4gx4-v693) | `>=7.0.0,<7.4.6` or `>=6.0.0,<6.2.2` or `>=5.0.0,<5.2.3` | clear | clear |
| ws | [GHSA-8862-65x6-997w](https://github.com/advisories/GHSA-8862-65x6-997w) | `>=2.0.0,<5.2.10` or `>=6.0.0,<6.2.9` or `>=7.0.0,<7.5.16` or `>=8.0.0,<8.23.4` | affected | clear |
| ws | [GHSA-96hv-2xvq-fx4p](https://github.com/advisories/GHSA-96hv-2xvq-fx4p) | `>=1.1.0,<5.2.5` or `>=6.0.0,<6.2.4` or `>=7.0.0,<7.5.11` or `>=8.0.0,<8.21.0` | clear | clear |
| ws | [GHSA-rx28-c24h-x234](https://github.com/advisories/GHSA-rx28-c24h-x234) | `<5.2.9` or `>=6.0.0,<6.2.8` or `>=7.0.0,<7.5.15` or `>=8.0.0,<8.23.2` | affected | clear |
| ws | [GHSA-w7p6-25gg-jppr](https://github.com/advisories/GHSA-w7p6-25gg-jppr) | `>=5.0.0,<5.2.9` or `>=6.0.0,<6.2.8` or `>=7.0.0,<7.5.15` or `>=8.0.0,<8.23.2` | affected | clear |
