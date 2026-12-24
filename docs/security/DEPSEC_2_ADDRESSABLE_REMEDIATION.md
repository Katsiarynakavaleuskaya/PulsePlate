# DEPSEC-2 · Addressable in the iOS Fastlane bundle

## Scope and evidence

The change replaces one RubyGems identity, `addressable`. It carries the lock
change from [#2509](https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2509)
at `fdfe0e7c896f119ecde40fb67737c1d50e848294` and adds checks for affected versions
that the previous guard accepted. No other dependency, suppression, signing
setting or deployment workflow changes.

The reference commit is `c448ad0a9e89d2b2a0bcec98b3afab0d5a0e0d21`.
The base and candidate each have the same two tracked Ruby dependency files,
`ios/Gemfile` and `ios/Gemfile.lock`. The manifest pins the maintained Fastlane
fork and commit. Its SHA-256 remains
`4c79eec9ddee1b8be23e7c8a1673903c7a47349cbbf7ebcb8698799c46631cc9`.
The only changed lock entry is `ios/Gemfile.lock:63`, from 2.9.1 to 2.10.0.
There is one registry spec on the ruby platform at both endpoints. The direct
edge in `ios/Gemfile.lock:9` permits versions from 2.9.0 up to, excluding, 3.0.0.

## Advisory inventory

The [reviewed GitHub advisories for Addressable](https://api.github.com/advisories?ecosystem=rubygems&affects=addressable&type=reviewed&per_page=100)
were collected between 11:56:38 and 11:56:47 UTC on 2026-12-21.
The paginated JSON array has SHA-256 `d853ed3c9b48c86c279447049aca001fdae17e47b2a6fecd0e46786f3552ee80`.
The refreshed 24 December snapshot at 15:41 UTC contains the same 22
records and affected intervals. Its SHA-256 is
`ecb83bc15f577ad7f3ff3d8050dedec1095eab82d4fc5cd6c00909b6a8aebace`
for the merged page arrays emitted by `gh api --paginate --slurp` piped
through `jq add` with the query above. The first fixed version for each
of the fourteen applicable records is 2.10.0. The earlier run with RubyZip
3.7.0 and 114 fixtures is historical evidence only.
Each range below was checked against the base and the selected lock entry.
The first fourteen records correspond to Dependabot alerts #800 through #813.
The remaining eight end before 2.9.1. They stay in the candidate check.

| Advisory | Affected versions | Base 2.9.1 | Candidate 2.10.0 |
| --- | --- | --- | --- |
| [GHSA-cwmp-x65r-27fv](https://github.com/advisories/GHSA-cwmp-x65r-27fv) | `>= 2.4.0, <= 2.9.2` | Affected | Outside range |
| [GHSA-qg8x-qm93-fw27](https://github.com/advisories/GHSA-qg8x-qm93-fw27) | `>= 2.1.2, <= 2.9.2` | Affected | Outside range |
| [GHSA-c7j3-jq7p-v3pr](https://github.com/advisories/GHSA-c7j3-jq7p-v3pr) | `>= 2.3.5, <= 2.9.2` | Affected | Outside range |
| [GHSA-v6hg-69pc-4f3f](https://github.com/advisories/GHSA-v6hg-69pc-4f3f) | `>= 2.0.0, <= 2.9.2` | Affected | Outside range |
| [GHSA-qrq6-rcpx-pmm6](https://github.com/advisories/GHSA-qrq6-rcpx-pmm6) | `>= 2.0.0, <= 2.9.2` | Affected | Outside range |
| [GHSA-mrrj-5mhw-rcf2](https://github.com/advisories/GHSA-mrrj-5mhw-rcf2) | `>= 2.2.5, <= 2.9.2` | Affected | Outside range |
| [GHSA-x378-rg7m-2c49](https://github.com/advisories/GHSA-x378-rg7m-2c49) | `>= 2.0.0, <= 2.9.2` | Affected | Outside range |
| [GHSA-h78h-gj97-g737](https://github.com/advisories/GHSA-h78h-gj97-g737) | `>= 2.9.1, <= 2.9.2` | Affected | Outside range |
| [GHSA-xj9m-f88p-5j38](https://github.com/advisories/GHSA-xj9m-f88p-5j38) | `>= 2.3.0, <= 2.9.2` | Affected | Outside range |
| [GHSA-xfg6-27c4-wr4r](https://github.com/advisories/GHSA-xfg6-27c4-wr4r) | `>= 2.3.0, <= 2.9.2` | Affected | Outside range |
| [GHSA-grhv-8jgq-r74x](https://github.com/advisories/GHSA-grhv-8jgq-r74x) | `>= 2.3.0, <= 2.9.2` | Affected | Outside range |
| [GHSA-jrfq-gw62-2f3j](https://github.com/advisories/GHSA-jrfq-gw62-2f3j) | `>= 2.9.1, <= 2.9.2` | Affected | Outside range |
| [GHSA-q5vw-6v74-fg2g](https://github.com/advisories/GHSA-q5vw-6v74-fg2g) | `>= 2.3.0, <= 2.9.2` | Affected | Outside range |
| [GHSA-fccw-gx6q-mh6c](https://github.com/advisories/GHSA-fccw-gx6q-mh6c) | `>= 2.0.0, <= 2.9.2` | Affected | Outside range |
| [GHSA-9crm-g4mf-wc5j](https://github.com/advisories/GHSA-9crm-g4mf-wc5j) | `>= 2.0.0, < 2.9.1` | Outside range | Outside range |
| [GHSA-539f-xcgw-2gjg](https://github.com/advisories/GHSA-539f-xcgw-2gjg) | `>= 2.0.0, < 2.9.1` | Outside range | Outside range |
| [GHSA-qq38-m9mg-xjj5](https://github.com/advisories/GHSA-qq38-m9mg-xjj5) | `< 2.9.1` | Outside range | Outside range |
| [GHSA-j82w-28jv-3pmj](https://github.com/advisories/GHSA-j82w-28jv-3pmj) | `>= 2.3.0, < 2.9.1` | Outside range | Outside range |
| [GHSA-9f42-57jx-vpp3](https://github.com/advisories/GHSA-9f42-57jx-vpp3) | `>= 2.3.0, < 2.9.1` | Outside range | Outside range |
| [GHSA-8gmh-2hhj-2hv9](https://github.com/advisories/GHSA-8gmh-2hhj-2hv9) | `>= 2.2.5, < 2.9.1` | Outside range | Outside range |
| [GHSA-h27x-rffw-24p4](https://github.com/advisories/GHSA-h27x-rffw-24p4) | `>= 2.3.0, < 2.9.0` | Outside range | Outside range |
| [GHSA-jxhc-q857-3j6g](https://github.com/advisories/GHSA-jxhc-q857-3j6g) | `>= 2.3.0, <= 2.7.0` | Outside range | Outside range |

## Reproduction and acceptance

Run `bundle _2.4.22_ lock --update addressable --conservative` in `ios/`
on the reference files, with Ruby 3.4.10 on Linux amd64. The VPS solver
produced exactly the same bytes as the bot lock. The complete delta is the
one version substitution above. The resolver changed no other record.
Later releases can change the solver result. Require both hashes below
and the one-line delta. For installation, use the recorded candidate lock
with `BUNDLE_FROZEN=true` and `bundle _2.4.22_ install` in a clean environment.

| File | SHA-256 |
| --- | --- |
| Base lock | `d1af6b39e15d5eec8d4e839265632aa26a22336890cee04c545c7877f3865dc6` |
| Resolved and frozen lock | `0cd7dd2a37cc80356e58cf4a15c84f311c33869896104274e55206eff73edf6e` |

A separate frozen install with the bundle outside the checkout installed 97 gems.
`bundle _2.4.22_ check` succeeded and `bundle _2.4.22_ exec fastlane --version`
reported 2.237.0. The loaded versions included Addressable 2.10.0,
RubyZip 3.9.0, JWT 3.2.0 and public_suffix 7.0.5. Both file hashes
were unchanged by installation. No signing, upload or app release ran.

With the updated guard,
`ruby scripts/ci/check_rubyzip_fastlane.rb` on the original lock returned
exit 1 with `HOLD:addressable_affected:GHSA-cwmp-x65r-27fv`.
The candidate guard returned exit 0 and `ruby tests/test_rubyzip_fastlane.rb`
passed 139 cases. The first run passed 131 cases but accepted a Linux-only
public_suffix for a lock that also selected the generic Ruby platform.
The updated check requires a compatible Fastlane, Addressable and public_suffix
on every locked platform. Separate cases reject Linux-only coverage for the
generic platform and verify three advisory diagnostics outside the first
affected range. Four of the cases exercise a missing, duplicated or
weakened public_suffix dependency on Addressable 2.10.0, including a
secondary platform. The independent JWT suite passed 30 tests. The guard checks
every selected platform against every retained advisory and requires an actual
Fastlane edge. A missing spec cannot give a vacuous pass.

On a compatibility regression, hold the next release and revert this change
as a unit through review. Reverting to 2.9.1 restores all fourteen findings.
Check alert status again after merge before reporting remediation.
