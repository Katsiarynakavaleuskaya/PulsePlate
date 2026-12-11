# Fastlane Excon update in PR #2513

## Scope and observed finding

The operator approved one RubyGems dependency, `excon`, within PR #2513 on
2026-12-11. The filesystem scan reported one HIGH finding in
`ios/Gemfile.lock:102`. GitHub analysis 2374783367 belongs to synthetic merge
commit `87cc4f17fc0f2a8e183cc4252cfe6fb0967dc678`, with parents base
`828b282673a6ecb12c64c7bbc02881f38c8d7453` and PR head
`bcb0971063b754d8241cdb64faf3769f3964348d`. [Trivy job](https://github.com/Katsiarynakavaleuskaya/PulsePlate/actions/runs/48777114798/job/149960938696) · [Alert 710](https://github.com/Katsiarynakavaleuskaya/PulsePlate/security/code-scanning/710)

The base and sampled head both contain the same two tracked Bundler surfaces,
`ios/Gemfile` (blob `a3f775344cde8778a6d36045c5aa770980f66597`) and
`ios/Gemfile.lock` (blob `8c9f099062579f6d5053fb254ed0688a796fb6fe`).
There is one registry Excon spec, at 1.5.0 on platform `ruby`.
Fastlane's authenticated source remains its existing fixed fork commit.
It permits Excon `>= 0.71.0, < 2.0.0`.

## Advisory inventory

Reconciliation compared Trivy analysis 2374783367, the repository's Excon
Dependabot inventory, RubySec and the five published advisories from Excon's
authenticated GitHub repository at the 2026-12-11 cutoff. The sorted native
vendor projection of advisory identity, timestamps and vulnerability ranges
has SHA-256 `4134913bf23dd9ce312d0c898cee985c98680fdab18c1116a7f4ea3f138290c2`.

| Advisory | Reviewed affected range | Base 1.5.0 | Candidate 1.12.0 |
| --- | --- | --- | --- |
| [GHSA-h8qf-v835-mx7g](https://rubysec.com/advisories/GHSA-h8qf-v835-mx7g/) | Below 1.9.0 per RubySec patched floor | Affected | Outside range |
| [GHSA-h7w4-52vv-9xpx](https://github.com/excon/excon/security/advisories/GHSA-h7w4-52vv-9xpx) | Vendor reports below 1.9.1 and names 1.10.0 as patched | Affected | At or above the vendor patch |
| [GHSA-p548-38c8-67cr](https://github.com/excon/excon/security/advisories/GHSA-p548-38c8-67cr) | Through 1.11.0 inclusive | Affected | Outside range |
| [GHSA-48rx-c7pg-q66r](https://github.com/excon/excon/security/advisories/GHSA-48rx-c7pg-q66r) / CVE-2026-54171 | Below 1.5.0 using the conservative RubySec floor | Meets the fixed floor | Outside range |
| [GHSA-q58g-455p-8vw9](https://github.com/excon/excon/security/advisories/GHSA-q58g-455p-8vw9) / CVE-2019-16779 | Below 0.71.0 | Meets the fixed floor | Outside range |

## Resolver and assertion

The authored replacement targets Excon 1.12.0, the minimum published version
that meets all five predicates. RubyGems supplies a non-yanked package for
platform `ruby`, requires Ruby 3.3 or higher, and records SHA-256
`ce2f4f12a44278479d132a94db544e42cb0683230a467ce80529b4ac805c579e`.
The locked toolchain uses Ruby 3.4.10 and Bundler 2.4.22.
[Official package](https://rubygems.org/gems/excon/versions/1.12.0)

Two independent native runs on the same base lock added a temporary exact
Excon constraint to Bundler's input, ran `bundle _2.4.22_ lock`, restored the
original Gemfile, and ran the same command again. Both produced lock SHA-256
`47cecbe273e94180d37be47ab25c286a5b3e1ef7122d033fa8b57d5c7b605faf`.
The native before-and-after graph and advisory inventory hash is
`95c4dd3f1c02a2ea2f2063c4348eeb7e55fd127a6021889ecef0a0a8a4476b98`.
The sole resolved change accompanying the new Excon version is removal of
its dependency edge to `logger`. The locked `logger` version remains 1.7.0
for Fastlane and AWS SDK. The committed Gemfile and the Fastlane source
remain byte-identical to their originals.

The existing registry, graph-closure and stable-version checks enforce a
minimum Excon version of 1.12.0 on every occurrence and a compatible Fastlane
constraint. For this exact advisory inventory that floor implies all five
head postconditions. The native fixture exercises rejection of 1.11.0.
See `scripts/ci/check_rubyzip_fastlane.rb:36` and
`tests/test_rubyzip_fastlane.rb:254`. The hosted filesystem scan must confirm
the published head.

## Rollback

If the update causes a release-tooling regression, qualify a compatible
version that satisfies all five predicates and rerun Bundler, the Fastlane
guard and Trivy. Excon 1.5.0 remains affected by the three applicable findings.
