# PR 2513 Filelock Remediation

This record owns the authorized PyPI `filelock` remediation in [PR #2513](https://github.com/Katsiarynakavaleuskaya/PulsePlate/pull/2513). The operator approved including this one identity and the `4.3.0` replacement once in this PR. The [December npm record](PR_2513_NPM_TRIVY_REMEDIATION.md) owns its dependency identities and evidence separately.

## Source and applicability

The governed base is `828b282673a6ecb12c64c7bbc02881f38c8d7453`. Published PR source `26eaee6c63037f104cf8fef2990a59b98d6639f5` retains the same filelock inputs and pins. Canonical [CI security job 145809270181](https://github.com/Katsiarynakavaleuskaya/PulsePlate/actions/runs/47562294130/job/145809270181) retained artifact [15950174024](https://github.com/Katsiarynakavaleuskaya/PulsePlate/actions/runs/47562294130/artifacts/15950174024). The archive SHA-256 is `62521b165763a77384fd82573b0d4e588ee3c9ab03eb11642aeba828aff95225`. Both vector reports list the same 30 CVEs against `4.2.1`. The two reports are independent profile witnesses for the same advisory set.

The 30 authenticated GitHub advisory responses identify the PyPI package and the affected ranges below. The original scanner listed `4.3.0` as the sole fix for 29 advisories and `4.2.12` for the remaining one. `4.2.1` satisfies all 30 affected ranges. `4.3.0` is outside each range. The current guard also retains the three independently reconciled ranges from the [October remediation](PYTHON_STABILIZATION_2026_10.md).

| Advisory | PyPI affected range | First fixed | Base `4.2.1` | Candidate `4.3.0` |
| --- | --- | --- | --- | --- |
| [CVE-2026-144333](https://github.com/advisories/GHSA-f65c-c2qh-wf3m) | `<4.3.0` | `4.3.0` | affected | outside range |
| [CVE-2026-144334](https://github.com/advisories/GHSA-fmp2-7mgr-gp5h) | `<4.3.0` | `4.3.0` | affected | outside range |
| [CVE-2026-144335](https://github.com/advisories/GHSA-cx2x-xp53-fq3w) | `<4.3.0` | `4.3.0` | affected | outside range |
| [CVE-2026-144336](https://github.com/advisories/GHSA-qg3h-xpfc-449f) | `<4.3.0` | `4.3.0` | affected | outside range |
| [CVE-2026-144338](https://github.com/advisories/GHSA-5qxg-3g64-7g62) | `<4.3.0` | `4.3.0` | affected | outside range |
| [CVE-2026-144339](https://github.com/advisories/GHSA-57mc-wxv7-332q) | `<4.3.0` | `4.3.0` | affected | outside range |
| [CVE-2026-144340](https://github.com/advisories/GHSA-c7vg-7rqj-fjhq) | `<4.3.0` | `4.3.0` | affected | outside range |
| [CVE-2026-144342](https://github.com/advisories/GHSA-jcqr-c9r9-vgjh) | `<4.3.0` | `4.3.0` | affected | outside range |
| [CVE-2026-144349](https://github.com/advisories/GHSA-jcf5-mpj4-xfg8) | `>=4.2.1,<=4.2.12` | `4.3.0` | affected | outside range |
| [CVE-2026-144350](https://github.com/advisories/GHSA-gvhc-qmqx-22pq) | `>=4.2.1,<=4.2.12` | `4.3.0` | affected | outside range |
| [CVE-2026-144351](https://github.com/advisories/GHSA-69rv-9gxw-r2jh) | `>=4.2.1,<=4.2.12` | `4.3.0` | affected | outside range |
| [CVE-2026-144352](https://github.com/advisories/GHSA-v72p-9mx4-gh3c) | `<4.3.0` | `4.3.0` | affected | outside range |
| [CVE-2026-144353](https://github.com/advisories/GHSA-hjx8-83j4-9x3q) | `<4.3.0` | `4.3.0` | affected | outside range |
| [CVE-2026-144381](https://github.com/advisories/GHSA-gqj6-5294-r46r) | `<4.3.0` | `4.3.0` | affected | outside range |
| [CVE-2026-144382](https://github.com/advisories/GHSA-7mx6-8qvh-pvc4) | `<4.3.0` | `4.3.0` | affected | outside range |
| [CVE-2026-144383](https://github.com/advisories/GHSA-8gxc-gmm5-cjc4) | `<4.3.0` | `4.3.0` | affected | outside range |
| [CVE-2026-144384](https://github.com/advisories/GHSA-h4mc-mqxc-5vrm) | `<4.3.0` | `4.3.0` | affected | outside range |
| [CVE-2026-144385](https://github.com/advisories/GHSA-vggp-mrgc-7g8j) | `<4.3.0` | `4.3.0` | affected | outside range |
| [CVE-2026-144386](https://github.com/advisories/GHSA-x3f4-g3q6-f985) | `<4.3.0` | `4.3.0` | affected | outside range |
| [CVE-2026-144387](https://github.com/advisories/GHSA-j77v-qg7h-37qr) | `<4.3.0` | `4.3.0` | affected | outside range |
| [CVE-2026-144388](https://github.com/advisories/GHSA-8f2v-28m2-26xx) | `<4.3.0` | `4.3.0` | affected | outside range |
| [CVE-2026-144389](https://github.com/advisories/GHSA-6hxh-7x44-pwfg) | `<4.3.0` | `4.3.0` | affected | outside range |
| [CVE-2026-144391](https://github.com/advisories/GHSA-q5j8-xrw5-8mhf) | `<4.3.0` | `4.3.0` | affected | outside range |
| [CVE-2026-144392](https://github.com/advisories/GHSA-f37p-fqrx-f498) | `<4.3.0` | `4.3.0` | affected | outside range |
| [CVE-2026-144393](https://github.com/advisories/GHSA-jw9g-h6rh-jp8v) | `<4.3.0` | `4.3.0` | affected | outside range |
| [CVE-2026-144394](https://github.com/advisories/GHSA-fff3-xpx8-wvvv) | `<4.3.0` | `4.3.0` | affected | outside range |
| [CVE-2026-144395](https://github.com/advisories/GHSA-22wc-j8c9-7gxg) | `<4.3.0` | `4.3.0` | affected | outside range |
| [CVE-2026-144403](https://github.com/advisories/GHSA-6w8w-m5rc-xhvp) | `<4.3.0` | `4.3.0` | affected | outside range |
| [CVE-2026-144404](https://github.com/advisories/GHSA-qhq2-c99f-cqjv) | `<4.3.0` | `4.3.0` | affected | outside range |
| [CVE-2026-144405](https://github.com/advisories/GHSA-386w-3w6q-9c53) | `>=3.13.2,<=4.2.11` | `4.2.12` | affected | outside range |

## Governed surfaces

The earlier GitHub advisories [GHSA-567q-5qvw-pf92](https://github.com/advisories/GHSA-567q-5qvw-pf92),
[GHSA-9vhv-jxww-xfm5](https://github.com/advisories/GHSA-9vhv-jxww-xfm5), and
[GHSA-v4x8-3wr5-3wq8](https://github.com/advisories/GHSA-v4x8-3wr5-3wq8) each
have an upper bound of `4.2.0`. The base `4.2.1` is outside those ranges, and
`4.3.0` satisfies their continuing head postconditions.

The repository requirement inventory and compiled-profile registry identify four source inputs, one constraint and five generated lockfiles with this identity. The originating audit reported the two vector locks. The CI-lite, dev and aggregate locks independently contain the same affected pin. The runtime, Docker runtime, test, data and eval locks have no filelock entry. The aggregate compiler uses `requirements-dev.in` and `requirements.in`. The separate legacy convenience file `requirements-all.txt` has no direct filelock declaration.

| Profile | Source | Lock | Base | Target |
| --- | --- | --- | --- | --- |
| CI-lite | `requirements-ci-lite.in` | `requirements-ci-lite.txt` | `4.2.1` | `4.3.0` |
| Dev | `requirements-dev.in` | `requirements-dev.txt` | `4.2.1` | `4.3.0` |
| Aggregate | Dev declaration | `requirements-lock.txt` | `4.2.1` | `4.3.0` |
| RAG vector | `requirements-rag-vector.in` | `requirements-rag-vector.txt` | `4.2.1` | `4.3.0` |
| RAG vector CPU | `requirements-rag-vector-cpu.in` | `requirements-rag-vector-cpu.txt` | `4.2.1` | `4.3.0` |
| Shared constraint | `constraints.txt` | Applies to existing consuming profiles | `>=4.2.1` | `>=4.3.0` |

The four direct input floors retain their existing `<5.0.0` limit. The existing guard compares all governed occurrences per advisory and accepts future comparable versions that meet the floor and remain outside the affected ranges. The October source proof, old compiler admissions and older artifact pins describe historical material and remain unchanged.

Repository enforcement starts at `tests/test_dependency_security_guard.py:251` and `tests/fixtures/dependency_security_schema.json:30`. The current PR-specific Git recognizers admit only the designated source set and the one added regular Python evidence document during corrected preparation.

## Resolver and verification

The governed source and unchanged lock seeds are provided to the canonical resolver through the approved private Python proxy on the stock Linux amd64 execution plane. The compiler owns its own child pip settings. The original input hashes and raw attempts are retained with packet `4a3b7405f777`.

```bash
env -u PIP_CONFIG_FILE \
  PULSEPLATE_PYTHON_INDEX_URL=https://packages.pulseplate.app/root/pulseplate/+simple/ \
  LOCK_PROFILES="ci-lite dev rag-vector rag-vector-cpu aggregate" \
  UPGRADE_PACKAGES=filelock==4.3.0 make requirements-locks
```

The first canonical run exited zero on the qualified Linux amd64 stock image `sha256:6d6ad4fec1cb22af021dd5acd2b70e363fdbc1b928327d398990224c4b45a445`, CPython 3.13.14, pip 26.2.2 and pip-tools 7.6.1. The lock validator independently compared each entire normalized dependency map with its exact base. Each profile changed only the existing `filelock` pin from `4.2.1` to `4.3.0`. The registry and tracked source inventory independently accounted for all ten original occurrences and every absent carrier. The proposed source and locks satisfy the thirty December comparisons and the retained October ranges.

| Generated lock | Output SHA-256 | Normalized dependency change |
| --- | --- | --- |
| `requirements-ci-lite.txt` | `5630cd5b713d0b20957fc19d36997cefd7ae801361ed82affeed8a79f9800eee` | `filelock 4.2.1 → 4.3.0` |
| `requirements-dev.txt` | `1c1045a62ed6272c35ce354c29c66a793b7cdef389fb239f8f764e519d9738d1` | `filelock 4.2.1 → 4.3.0` |
| `requirements-lock.txt` | `a39c06845e1f2c520de64cc0f54f77c93588f2dc504203acf93be30d4ddd848d` | `filelock 4.2.1 → 4.3.0` |
| `requirements-rag-vector-cpu.txt` | `1dabf57f7f19078f4402a0323a529ae44a53513b2919d268a803879b7ec0fcf4` | `filelock 4.2.1 → 4.3.0` |
| `requirements-rag-vector.txt` | `b05db49ba66c53b6654112253dc4d2338c6c9d358a211ed0ff44d9100987cfb0` | `filelock 4.2.1 → 4.3.0` |

The default route timed out for exact project-page reads. A metadata sweep admitted 148 of 150 projects before the compiler was rerun. Both remaining pages passed on one publicly advertised A address of the approved proxy. The task-owned disposable Docker copy added only a hostname/address entry for resolver and replay verification. The actual guest verified the standard certificate chain and hostname with TLS and canonical Simple API wheel hashes before Make. The module and index remained unchanged.

The independent replay restored all five original lock seeds, checked the five
authored inputs and repeated the same Make invocation in a fresh disposable
guest. All five output files matched the first run byte-for-byte. In each lock
the only changed line replaced `filelock==4.2.1` with `filelock==4.3.0`.

The VPS then ran `scripts/ci_pip_audit.sh` with pip-audit 2.10.1 on the
ordinary proxy route. It exited 0. All six reports contained zero findings and
zero skipped packages. Both RAG reports listed `filelock` at 4.3.0 and
included the upstream FastEmbed comparison required by the existing audit.
The original two failing reports, earlier resolver errors and successful
replay are retained separately.
