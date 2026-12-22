# RubyZip for the staging delivery checks in PR #2523

## Scope and original finding

The owner authorized fixing applicable delivery blockers in
[PR #2523](https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2523).
This amendment replaces one RubyGems dependency, `pkg:gem/rubyzip`, with
the official 3.9.0 release. It grants no scanner exception or batch authority.

The [filesystem scan](https://github.com/Katsiarynakavaleuskaya/PulsePlate/actions/runs/51173266446/job/158054322004)
failed on 22 December 2026. Trivy 0.74.0 analysis `2466894119` at 21:31:19 UTC
contained exactly one HIGH result for GHSA-fmhr-2h97-2qjq in
`ios/Gemfile.lock:207`. Its synthetic commit
`ab3fb1e0e79f1e70321a1f3a93b2256995634a2b` had the original main base
`1bdcd7fc0fb91cb7b2726f923169fc00760b697a` and PR revision
`6893158f4364fbefcc37936333840c17a12ee4a4` as parents. Its tree matched
that PR revision. The retained SARIF download has SHA-256
`8a8d4c03f16512c6a9016cc8f716f75459d0bf7f403959588e95ee1a2c9d3376`.

## Reconciled advisories

At the 22 December cutoff, the [RubySec snapshot](https://github.com/rubysec/ruby-advisory-db/tree/a07e0103decfb6670508f343abb428d34b0f8120/gems/rubyzip)
and [maintainer advisories](https://github.com/rubyzip/rubyzip/security/advisories)
cover seven independent records. The [withdrawn duplicate](https://github.com/advisories/GHSA-3q5q-f79q-7hr2)
remains a separately checked historical record. The table uses RubySec's
stable-release boundaries. The maintainer's affected endpoints for the three
recent advisories are 3.8.0, 3.7.0 and 3.7.0 respectively.

| Advisory | Affected versions | Base 3.7.0 | Head 3.9.0 |
| --- | --- | --- | --- |
| GHSA-fmhr-2h97-2qjq | <3.9.0 | affected | clear |
| GHSA-52ff-mjh2-chm5 | >=3.1.0 and <3.7.1 | affected | clear |
| GHSA-8r6w-687c-6m4x | <3.7.1 | affected | clear |
| CVE-2017-5946 | <1.2.1 | above range | clear |
| CVE-2018-1000544 | <1.2.2 | above range | clear |
| CVE-2019-16892 | <1.3.0 | above range | clear |
| CVE-2026-85396 | <3.4.0 | above range | clear |
| GHSA-3q5q-f79q-7hr2 | <1.2.1 | withdrawn, above range | clear |

The guard uses native RubyGems requirements at
`scripts/ci/check_rubyzip_fastlane.rb:20` and checks every selected version
at `scripts/ci/check_rubyzip_fastlane.rb:200`. The base fails with all three
applicable IDs. All eight predicates clear the adopted version. The tests at
`tests/test_rubyzip_fastlane.rb:124` distinguish the three affected records
from the single remaining failure at 3.7.1 and 3.8.0.

## Resolver and surface evidence

The base, scanned revision and candidate have exactly two tracked Bundler
surfaces, `ios/Gemfile` and `ios/Gemfile.lock`. The base and scanned blobs
match. The sole authored action changes the exact RubyZip pin at
`ios/Gemfile:10` from 3.7.0 to 3.9.0. Two fresh copies of the base lock on
RDEV used Ruby 3.4.10 and `bundle _2.4.22_ lock` in `ios/` with that manifest.
The generated outputs matched byte for byte. The only two changed lock lines
are the selected spec at line 207 and direct requirement at line 247.
There is no additional solver delta. The existing Fastlane fork revision
`1ac01395d37bf7e6b88b3d0bcba5f84af841fcbc` and its declared RubyZip range
`>=3.4.0, <4.0.0` remain unchanged.

| Input or output | SHA-256 |
| --- | --- |
| Base manifest | `c2bbbb9f87c8eb16f8d031d8f714202846daca301414d6d14a0e2e6cb01d2525` |
| Base lock | `47cecbe273e94180d37be47ab25c286a5b3e1ef7122d033fa8b57d5c7b605faf` |
| Candidate manifest | `4c79eec9ddee1b8be23e7c8a1673903c7a47349cbbf7ebcb8698799c46631cc9` |
| Both generated locks | `d1af6b39e15d5eec8d4e839265632aa26a22336890cee04c545c7877f3865dc6` |
| [RubyGems release](https://rubygems.org/gems/rubyzip/versions/3.9.0) and installed gem archive | `e5087dd0f4604ae37a55b09b6f9fdc88b276e7c8fe057137591693da5639bf90` |

## Runtime and scanner evidence

The native suite passed 99 cases. The frozen install and Bundler check
succeeded. The installed Fastlane IPA reader loaded RubyZip 3.9.0 and read
two fixture IPAs and four generated archives with XML or binary plists,
ordinary or ZIP64 entries and frozen non-ASCII paths. Missing and malformed
controls behaved as expected. The six generated inputs retained their hashes.
The first metadata harness omitted three localized InfoPlist files. Including
the original tracked files corrected the harness. The offline command
`bundle _2.4.22_ exec fastlane ios validate_metadata_package` passed both
metadata and HealthKit copy checks.

RDEV used Trivy 0.74.0 with database SHA-256
`3d722a5a2192b1a39411b646612664a501b88ab6a289274db4d358e6d7785fa0`.
The HIGH/CRITICAL filesystem scan of the published source reproduced exactly
the original finding and exited 1. The same scan with the four Ruby changes
and package inventory enabled identified all six dependency files and
RubyZip 3.9.0, reported zero findings and exited 0. The checked-in ignore
file and shared Rego policy were identical for both scans. Hosted acceptance
requires its own scan of the published candidate.

If the corrected version becomes unavailable or incompatible, hold release
and requalify a fixed version with the native guards and IPA checks. Keep
the [fork retirement](../roadmap/BACKLOG_LEDGER.md#ledger-p1-fastlane-rubyzip-return-to-official)
separate. Do not restore the affected pin or suppress the finding.
