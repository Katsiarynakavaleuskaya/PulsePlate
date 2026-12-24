#!/usr/bin/env python3
"""Verify retired findings, bounded backend rules and strict native Trivy decoding."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import stat
import subprocess  # nosec B404 # B404: native Trivy version and Rego conversion require the process API (remove-by: 2026-11-11, ref: PR-2494)
import sys
import tempfile

REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE_POLICY = REPO_ROOT / "trivy/ignore-policy.rego"
SCAN_POLICY = REPO_ROOT / ".trivy-ignore-policy.rego"
TIMEOUT_SECONDS = 10
LINUX_X86_64_TRIVY_SHA256 = "d89bcc6510a267f11b773398cbf1be5520ce39f9e8b6633178c4487f05b7d791"
TUPLES = (
    ("CVE-2026-27171", "zlib1g", "1:1.2.13.dfsg-1", "1:1.3.dfsg+really1.3.2-3"),
    ("CVE-2025-69720", "libncursesw6", "6.4-4", "6.6+20260608-2"),
    ("CVE-2025-69720", "libtinfo6", "6.4-4", "6.6+20260608-2"),
    ("CVE-2025-69720", "ncurses-base", "6.4-4", "6.6+20260608-2"),
    ("CVE-2025-69720", "ncurses-bin", "6.4-4", "6.6+20260608-2"),
)

OPENSSL_VERSION = "3.0.22-1~deb12u1"
OPENSSL_TUPLES = (
    ("libssl3", "libssl3@3.0.22-1~deb12u1"),
    ("openssl", "openssl@3.0.22-1~deb12u1"),
)


def _policy_bytes(path: Path) -> bytes:
    try:
        metadata = path.lstat()
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
            raise ValueError(f"Trivy policy must be a real single-link file: {path}")
        return path.read_bytes()
    except OSError as exc:
        raise ValueError(f"Unable to read Trivy policy: {path}") from exc


def _verify_policy_copy(source: Path, scan_copy: Path) -> None:
    if _policy_bytes(source) != _policy_bytes(scan_copy):
        raise ValueError("Trivy scan-policy copy differs from tracked policy")


def _trivy_binary() -> str:
    selected = shutil.which("trivy")
    if selected is None:
        raise ValueError("Native Trivy executable is missing")
    try:
        resolved = Path(selected).resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError("Unable to resolve native Trivy executable") from exc
    if not resolved.is_file() or not os.access(resolved, os.X_OK):
        raise ValueError("Native Trivy executable is not an executable file")
    if sys.platform == "linux" and platform.machine() == "x86_64":
        try:
            with resolved.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
        except OSError as exc:
            raise ValueError("Unable to hash native Trivy executable") from exc
        if digest != LINUX_X86_64_TRIVY_SHA256:
            raise ValueError("Native Trivy Linux x86_64 executable SHA-256 differs")
    return str(resolved)


def _invoke(
    argv: list[str], private: Path, *, payload: bytes | None = None
) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(  # nosec B603 # B603: resolved native Trivy, fixed version/convert argv, synthetic stdin and isolated child environment (remove-by: 2026-11-11, ref: PR-2494)
            argv,
            input=payload,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL if payload is None else None,
            cwd=private,
            env={
                "PATH": "/usr/bin:/bin",
                "LANG": "C",
                "LC_ALL": "C",
                "HOME": str(private),
                "XDG_CACHE_HOME": str(private / "cache"),
                "TMPDIR": str(private / "tmp"),
            },
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Native Trivy command timed out") from exc
    except OSError as exc:
        raise ValueError("Native Trivy command could not start") from exc


def _require_version(binary: str, private: Path) -> None:
    result = _invoke([binary, "--version"], private)
    if result.returncode != 0 or result.stdout.splitlines()[:1] != [b"Version: 0.74.0"]:
        raise ValueError("Native Trivy must be exactly version 0.74.0")


def _report_bytes(finding: dict[str, object]) -> bytes:
    report = {
        "SchemaVersion": 2,
        "ArtifactName": "synthetic",
        "ArtifactType": "filesystem",
        "Results": [
            {
                "Target": "fixture",
                "Class": "os-pkgs",
                "Type": "debian",
                "Vulnerabilities": [finding],
            }
        ],
    }
    return (json.dumps(report, sort_keys=True, separators=(",", ":")) + "\n").encode()


def _validate_output(raw: bytes, finding: dict[str, object], expected_count: int) -> None:
    try:
        report = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Native Trivy returned invalid JSON") from exc
    if not isinstance(report, dict) or set(report) != {
        "SchemaVersion",
        "ArtifactName",
        "ArtifactType",
        "Results",
    }:
        raise ValueError("Native Trivy returned an unexpected report shape")
    if (
        type(report["SchemaVersion"]) is not int
        or report["SchemaVersion"] != 2
        or report["ArtifactName"] != "synthetic"
        or report["ArtifactType"] != "filesystem"
        or not isinstance(report["Results"], list)
        or len(report["Results"]) != 1
    ):
        raise ValueError("Native Trivy returned a different report identity")
    row = report["Results"][0]
    if not isinstance(row, dict) or not {"Target", "Class", "Type"} <= set(row):
        raise ValueError("Native Trivy returned an invalid result row")
    if (
        row["Target"] != "fixture"
        or row["Class"] != "os-pkgs"
        or row["Type"] != "debian"
        or set(row) - {"Target", "Class", "Type", "Vulnerabilities"}
    ):
        raise ValueError("Native Trivy returned a different result identity")
    vulnerabilities = row.get("Vulnerabilities", [])
    if not isinstance(vulnerabilities, list) or len(vulnerabilities) != expected_count:
        raise ValueError("Native Trivy returned an unexpected finding count")
    expected_finding = {"Severity": "UNKNOWN", **finding}
    if expected_finding.get("FixedVersion") in (None, ""):
        expected_finding.pop("FixedVersion", None)
    if expected_count == 1 and vulnerabilities != [expected_finding]:
        raise ValueError("Native Trivy returned a different finding identity")


def _cases() -> list[tuple[str, dict[str, object], int | None]]:
    cases: list[tuple[str, dict[str, object], int | None]] = []
    for cve, package, version, fixed in TUPLES:
        exact: dict[str, object] = {
            "VulnerabilityID": cve,
            "PkgName": package,
            "PkgID": f"{package}@{version}",
            "InstalledVersion": version,
            "Severity": "HIGH",
            "Title": "synthetic fixture",
        }
        prefix = f"{cve}/{package}"
        cases.extend(
            (
                (f"{prefix}/missing", exact, 1),
                (f"{prefix}/empty", {**exact, "FixedVersion": ""}, 1),
                (f"{prefix}/null", {**exact, "FixedVersion": None}, 1),
                (f"{prefix}/nonempty", {**exact, "FixedVersion": fixed}, 1),
                (f"{prefix}/wrong-cve", {**exact, "VulnerabilityID": "CVE-0000-0000"}, 1),
                (f"{prefix}/wrong-package", {**exact, "PkgName": "other"}, 1),
                (f"{prefix}/wrong-version", {**exact, "InstalledVersion": "other"}, 1),
                (f"{prefix}/wrong-pkgid", {**exact, "PkgID": "other@0"}, 1),
                (f"{prefix}/integer", {**exact, "FixedVersion": 7}, None),
            )
        )
    return cases


def _openssl_cases() -> list[tuple[str, dict[str, object], int | None]]:
    """Challenge both ordered pairs without interpreting Rego in Python."""
    cases: list[tuple[str, dict[str, object], int | None]] = []
    for package, pkgid in OPENSSL_TUPLES:
        exact: dict[str, object] = {
            "VulnerabilityID": "CVE-2026-84782",
            "PkgName": package,
            "PkgID": pkgid,
            "InstalledVersion": OPENSSL_VERSION,
            "Severity": "HIGH",
            "Title": "synthetic fixture",
        }
        other_pkgid = next(value for name, value in OPENSSL_TUPLES if name != package)
        prefix = f"CVE-2026-84782/{package}"
        cases.extend(
            (
                (f"{prefix}/missing", exact, 1),
                (f"{prefix}/empty", {**exact, "FixedVersion": ""}, 1),
                (f"{prefix}/null", {**exact, "FixedVersion": None}, 1),
                (f"{prefix}/wrong-cve", {**exact, "VulnerabilityID": "CVE-0000-0000"}, 1),
                (f"{prefix}/wrong-package", {**exact, "PkgName": "other"}, 1),
                (f"{prefix}/wrong-version", {**exact, "InstalledVersion": "other"}, 1),
                (f"{prefix}/wrong-pkgid", {**exact, "PkgID": "other@0"}, 1),
                (f"{prefix}/cross-pair", {**exact, "PkgID": other_pkgid}, 1),
                (f"{prefix}/pkgid-prefix", {**exact, "PkgID": f"prefix/{pkgid}"}, 1),
                (f"{prefix}/pkgid-suffix", {**exact, "PkgID": f"{pkgid}:suffix"}, 1),
                (f"{prefix}/pkgid-lookalike", {**exact, "PkgID": f"{pkgid}0"}, 1),
                (f"{prefix}/nonempty", {**exact, "FixedVersion": "3.0.23"}, 1),
                (f"{prefix}/fixed-text", {**exact, "FixedVersion": "fixed metadata"}, 1),
                (f"{prefix}/fixed-whitespace", {**exact, "FixedVersion": " "}, 1),
                (f"{prefix}/critical", {**exact, "Severity": "CRITICAL"}, 1),
                (f"{prefix}/integer", {**exact, "FixedVersion": 7}, None),
                (f"{prefix}/float", {**exact, "FixedVersion": 7.5}, None),
                (f"{prefix}/bool", {**exact, "FixedVersion": True}, None),
                (f"{prefix}/array", {**exact, "FixedVersion": []}, None),
                (f"{prefix}/object", {**exact, "FixedVersion": {}}, None),
            )
        )
    return cases


def _identity_cases() -> list[tuple[str, dict[str, object], int | None]]:
    """Challenge each legacy identity and every ncurses off-diagonal pair."""
    cases: list[tuple[str, dict[str, object], int | None]] = []
    for cve, package, version, _fixed in TUPLES:
        exact: dict[str, object] = {
            "VulnerabilityID": cve,
            "PkgName": package,
            "PkgID": f"{package}@{version}",
            "InstalledVersion": version,
            "Severity": "HIGH",
            "Title": "synthetic fixture",
        }
        pkgid = f"{package}@{version}"
        prefix = f"{cve}/{package}"
        cases.extend(
            (
                (f"{prefix}/pkgid-prefix", {**exact, "PkgID": f"prefix/{pkgid}"}, 1),
                (f"{prefix}/pkgid-suffix", {**exact, "PkgID": f"{pkgid}:suffix"}, 1),
                (f"{prefix}/pkgid-lookalike", {**exact, "PkgID": f"{pkgid}0"}, 1),
            )
        )
        if cve == "CVE-2025-69720":
            for other_cve, other_package, other_version, _ in TUPLES:
                if other_cve == cve and other_package != package:
                    cases.append(
                        (
                            f"{prefix}/cross-pair-{other_package}",
                            {**exact, "PkgID": f"{other_package}@{other_version}"},
                            1,
                        )
                    )
        else:
            cases.append(
                (
                    f"{prefix}/pkgid-combined-affix",
                    {**exact, "PkgID": f"prefix/{pkgid}:suffix"},
                    1,
                )
            )
    return cases


def _retired_util_linux_cases() -> list[tuple[str, dict[str, object], int | None]]:
    """All eight historical Debian tuples must remain visible after retirement."""
    cases: list[tuple[str, dict[str, object], int | None]] = []
    for package in (
        "bsdutils",
        "libblkid1",
        "libmount1",
        "libsmartcols1",
        "libuuid1",
        "mount",
        "util-linux",
        "util-linux-extra",
    ):
        version = "1:2.38.1-5+deb12u3" if package == "bsdutils" else "2.38.1-5+deb12u3"
        finding: dict[str, object] = {
            "VulnerabilityID": "CVE-2026-53615",
            "PkgName": package,
            "PkgID": f"{package}@{version}",
            "InstalledVersion": version,
            "Severity": "HIGH",
            "Title": "synthetic fixture",
        }
        # Omit FixedVersion: native empty/null decoding omits that output field.
        cases.append((f"CVE-2026-53615/{package}/retired", finding, 1))
    return cases


def _visible_source_cases() -> list[tuple[str, dict[str, object], int | None]]:
    """Retain the independently assessed 85091 base finding as visible."""
    return [
        (
            "CVE-2026-85091/zlib1g/visible",
            {
                "VulnerabilityID": "CVE-2026-85091",
                "PkgName": "zlib1g",
                "PkgID": "zlib1g@1:1.2.13.dfsg-1",
                "InstalledVersion": "1:1.2.13.dfsg-1",
                "Severity": "MEDIUM",
                "Title": "synthetic retained base finding",
            },
            1,
        )
    ]


def _run_cases(
    binary: str,
    scan_copy: Path,
    private: Path,
    cases: list[tuple[str, dict[str, object], int | None]],
) -> int:
    argv = [
        binary,
        "convert",
        "--quiet",
        "--format",
        "json",
        "--ignore-policy",
        str(scan_copy),
        "--ignorefile",
        "/dev/null",
        "/dev/stdin",
    ]
    for case_id, finding, expected in cases:
        result = _invoke(argv, private, payload=_report_bytes(finding))
        if expected is None:
            diagnostic = result.stderr.decode("utf-8", errors="replace")
            if (
                result.returncode == 0
                or result.stdout.strip()
                or "json decode error" not in diagnostic
                or "FixedVersion" not in diagnostic
                or "of type string" not in diagnostic
            ):
                raise ValueError(f"{case_id}: expected native FixedVersion type rejection")
            continue
        if result.returncode != 0:
            raise ValueError(f"{case_id}: native Trivy conversion failed")
        try:
            _validate_output(result.stdout, finding, expected)
        except ValueError as exc:
            raise ValueError(f"{case_id}: {exc}") from exc
    return len(cases)


def _run_contract(binary: str, scan_copy: Path, private: Path) -> int:
    cases = (
        _cases()
        + _openssl_cases()
        + _identity_cases()
        + _retired_util_linux_cases()
        + _visible_source_cases()
    )
    return _run_cases(binary, scan_copy, private, cases)


RETIRED_POLICY = b"package trivy\n\nimport rego.v1\n\ndefault ignore := false\n"
SHARED_POLICY_SHA256 = "0dca415c00e84c6797c51122b5a01ed0e6f61f19bc2beca3dd95abda0aa37533"  # pragma: allowlist secret - reviewed shared Rego
_DISABLED = b'backend_scope := "disabled"  # backend-image: disabled\n'
_DPKG = b'backend_scope := "dpkg"  # backend-image: '
_GLIBC = b'backend_scope := "dpkg-glibc"  # backend-image: '


def backend_policy_bytes(shared: bytes, image_id: str, *, glibc: bool = False) -> bytes:
    """Select one reviewed scope for one independently qualified Docker config."""
    if (
        type(shared) is not bytes
        or shared.count(_DISABLED) != 1
        or hashlib.sha256(shared).hexdigest() != SHARED_POLICY_SHA256
    ):
        raise ValueError("Trivy shared policy differs from reviewed source")
    if (
        type(image_id) is not str
        or not image_id.startswith("sha256:")
        or len(image_id) != 71
        or any(char not in "0123456789abcdef" for char in image_id[7:])
    ):
        raise ValueError("Invalid backend image ID")
    if type(glibc) is not bool:
        raise ValueError("Invalid backend policy scope")
    marker = _GLIBC if glibc else _DPKG
    return shared.replace(_DISABLED, marker + image_id.encode("ascii") + b"\n", 1)


def _active_marker(active: bytes) -> bytes:
    if type(active) is not bytes or active.count(_DPKG) + active.count(_GLIBC) != 1:
        raise ValueError("Trivy backend policy differs from expected activation")
    return _GLIBC if _GLIBC in active else _DPKG


def backend_policy_image_id(shared: bytes, active: bytes) -> str:
    """Recover the binding for independent comparison with the inspected and scanned ID."""
    marker = _active_marker(active)
    raw = active.partition(marker)[2].partition(b"\n")[0]
    if not raw.isascii():
        raise ValueError("Invalid backend image ID")
    image_id = raw.decode("ascii")
    if active != backend_policy_bytes(shared, image_id, glibc=marker == _GLIBC):
        raise ValueError("Trivy backend policy differs from expected activation")
    return image_id


def recover_shared_policy(active: bytes) -> bytes:
    """Recover only the reviewed source after setup-trivy removes its checkout."""
    before, _, binding = active.partition(_active_marker(active))
    shared = before + _DISABLED + binding.partition(b"\n")[2]
    # Revalidate the reviewed hash, full ID and exact forward transform.
    backend_policy_image_id(shared, active)
    _verify_tracked_source(shared)
    return shared


def verify_retired_policy(scan: bytes) -> None:
    """Admit only the complete canonical never-ignore policy after retirement."""
    if type(scan) is not bytes or scan != RETIRED_POLICY:
        raise ValueError("Trivy retired policy differs from canonical source")
    _verify_tracked_source(scan)


def _verify_tracked_source(shared: bytes) -> None:
    """Allow setup-trivy checkout removal only after independent byte validation."""
    try:
        if SOURCE_POLICY.parent.is_symlink():
            raise ValueError("Trivy shared policy directory must not be a symlink")
        SOURCE_POLICY.lstat()
    except FileNotFoundError:
        return
    except OSError as exc:
        raise ValueError("Unable to inspect tracked Trivy policy") from exc
    if _policy_bytes(SOURCE_POLICY) != shared:
        raise ValueError("Trivy shared policy differs from reviewed source")


def _active_control_policy(scan_copy: Path, private: Path) -> Path:
    """Bind both disposable convert inputs before invoking either scanner."""
    scanned = _policy_bytes(scan_copy)
    if scanned == RETIRED_POLICY:
        verify_retired_policy(scanned)
        shared = active = scanned
    elif hashlib.sha256(scanned).hexdigest() == SHARED_POLICY_SHA256:
        _verify_policy_copy(SOURCE_POLICY, scan_copy)
        shared = scanned
        # Only the synthetic controls for a generic scan use a fixture ID.
        active = backend_policy_bytes(shared, "sha256:" + "0" * 64)
    else:
        shared = recover_shared_policy(scanned)
        active = scanned
    with (private / "shared-control.rego").open("xb") as stream:
        stream.write(shared)
    policy = private / "backend-control.rego"
    with policy.open("xb") as stream:
        stream.write(active)
    return policy


DPKG_CUTOFF = "2027-01-16T00:00:00Z"
GLIBC_CUTOFF = "2027-01-22T00:00:00Z"


def _fixed_clock(raw: bytes, now_ns: int) -> bytes:
    """Freeze both exact UTC comparisons only in disposable native test inputs."""
    clock = b"time.now_ns()"
    bounds = (DPKG_CUTOFF, GLIBC_CUTOFF)
    if raw.count(clock) != len(bounds) or any(
        raw.count(f'time.now_ns() < time.parse_rfc3339_ns("{bound}")'.encode()) != 1
        for bound in bounds
    ):
        raise ValueError("Expected exact native dpkg and glibc cutoffs")
    return raw.replace(clock, str(now_ns).encode("ascii"))


def _dpkg_finding() -> dict[str, object]:
    identifier = {
        "PURL": "pkg:deb/debian/dpkg@1.21.23?arch=amd64&distro=debian-12.15",
        "UID": "2e1d958a3913bf70",  # pragma: allowlist secret - public W8 package UID
    }
    source = {
        "ID": "debian",
        "Name": "Debian Security Tracker",
        "URL": "https://salsa.debian.org/security-tracker-team/security-tracker",
    }
    layer = {
        "Digest": "sha256:597c6c618d36213af657a6a8444a5d87801f9a219682b206ad21ccb8f3e57bbd",  # pragma: allowlist secret - public W8 layer
        "DiffID": "sha256:81f823b9617547261c907396f63f770deaa554748ff739bedfa650e3bb74595a",  # pragma: allowlist secret - public W8 layer
    }
    return {
        "VulnerabilityID": "CVE-2026-91094",
        "PkgName": "dpkg",
        "PkgID": "dpkg@1.21.23",
        "InstalledVersion": "1.21.23",
        "PkgIdentifier": identifier,
        "Layer": layer,
        "DataSource": source,
        "Severity": "HIGH",
        "Status": "fix_deferred",
    }


def _run_dpkg_contract(binary: str, scan_copy: Path, private: Path) -> int:
    """Challenge the W8 rule against the real scanner, including both sides of its UTC cutoff."""
    from datetime import datetime
    from typing import cast

    policy = _policy_bytes(scan_copy)
    retired = policy == RETIRED_POLICY
    exact = _dpkg_finding()
    identifier = cast(dict[str, str], exact["PkgIdentifier"])
    layer = cast(dict[str, str], exact["Layer"])
    source = cast(dict[str, str], exact["DataSource"])
    visible = int(retired)
    cases: list[tuple[str, dict[str, object], int | None]] = [
        ("dpkg/missing-fix", exact, visible),
        ("dpkg/empty-fix", {**exact, "FixedVersion": ""}, visible),
        ("dpkg/null-fix", {**exact, "FixedVersion": None}, visible),
    ]
    for key, value in (
        ("VulnerabilityID", "CVE-2026-150246"),
        ("PkgName", "dpkg-dev"),
        ("PkgID", "dpkg@1.21.24"),
        ("InstalledVersion", "1.21.24"),
        ("Severity", "CRITICAL"),
        ("Status", "affected"),
        ("FixedVersion", "1.21.24"),
        ("Layer", {**layer, "DiffID": "sha256:" + "0" * 64}),
    ):
        cases.append((f"dpkg/wrong-{key}", {**exact, key: value}, 1))
    cases.append(("dpkg/missing-diff", {**exact, "Layer": {"Digest": layer["Digest"]}}, 1))
    cases.append(("dpkg/whitespace-fix", {**exact, "FixedVersion": " "}, 1))
    for field, part in source.items():
        changed = {**source, field: part + "-different"}
        cases.append((f"dpkg/vendor-{field}", {**exact, "DataSource": changed}, 1))
    for old, new in (("amd64", "arm64"), ("12.15", "12.16"), ("debian/", "ubuntu/")):
        other = {**identifier, "PURL": identifier["PURL"].replace(old, new)}
        cases.append((f"dpkg/purl-{old}", {**exact, "PkgIdentifier": other}, 1))
    malformed_values: tuple[object, ...] = (7, 7.5, True, [], {})
    for malformed in malformed_values:
        label = "dpkg/malformed-" + type(malformed).__name__
        cases.append((label, {**exact, "FixedVersion": malformed}, None))
    if retired:
        return _run_cases(binary, scan_copy, private, cases)

    # Freeze only disposable convert policies. Image scans retain the live UTC clock.
    generic = _policy_bytes(private / "shared-control.rego")
    cutoff = int(datetime.fromisoformat(DPKG_CUTOFF).timestamp()) * 1_000_000_000
    shared = private / "dpkg-shared-before.rego"
    with shared.open("xb") as stream:
        stream.write(_fixed_clock(generic, cutoff - 1))
    count = _run_cases(binary, shared, private, [("dpkg/shared-visible", exact, 1)])
    for offset, expected in ((-1, 0), (0, 1), (1, 1)):
        fixed = private / f"dpkg-clock-{offset}.rego"
        with fixed.open("xb") as stream:
            stream.write(_fixed_clock(policy, cutoff + offset))
        if offset == -1:
            count += _run_cases(binary, fixed, private, cases)
        count += _run_cases(binary, fixed, private, [(f"dpkg/clock-{offset}", exact, expected)])
    return count


def _glibc_finding(package: str) -> dict[str, object]:
    return {
        "VulnerabilityID": "CVE-2026-146838",
        "PkgName": package,
        "PkgID": f"{package}@2.36-9+deb12u15",
        "InstalledVersion": "2.36-9+deb12u15",
        "PkgIdentifier": {
            "PURL": f"pkg:deb/debian/{package}@2.36-9%2Bdeb12u15?arch=amd64&distro=debian-12.15",
        },
        "DataSource": _dpkg_finding()["DataSource"],
        "Severity": "HIGH",
        "Status": "affected",
    }


def _glibc_cases() -> list[tuple[str, dict[str, object], int | None]]:
    """Challenge the exact package pairs with independent one-field mutations."""
    from typing import cast

    cases: list[tuple[str, dict[str, object], int | None]] = []
    for package, other in (("libc6", "libc-bin"), ("libc-bin", "libc6")):
        exact = _glibc_finding(package)
        cross = _glibc_finding(other)
        prefix = f"glibc/{package}"
        cases.extend(
            [
                (f"{prefix}/missing-fix", exact, 0),
                (f"{prefix}/empty-fix", {**exact, "FixedVersion": ""}, 0),
                (f"{prefix}/null-fix", {**exact, "FixedVersion": None}, 0),
                (f"{prefix}/fixed", {**exact, "FixedVersion": "2.36-9+deb12u16"}, 1),
                (f"{prefix}/whitespace", {**exact, "FixedVersion": " "}, 1),
            ]
        )
        for field, replacement in (
            ("VulnerabilityID", "CVE-2026-136270"),
            ("PkgName", other),
            ("PkgID", cross["PkgID"]),
            ("PkgIdentifier", cross["PkgIdentifier"]),
            ("InstalledVersion", "2.36-9+deb12u16"),
            ("Severity", "CRITICAL"),
            ("Status", "fix_deferred"),
        ):
            cases.append((f"{prefix}/wrong-{field}", {**exact, field: replacement}, 1))
            missing = {k: v for k, v in exact.items() if k != field}
            cases.append((f"{prefix}/missing-{field}", missing, 1))
        purl = cast(dict[str, str], exact["PkgIdentifier"])["PURL"]
        for old, new in (("amd64", "arm64"), ("12.15", "12.16"), ("debian/", "ubuntu/")):
            different = {"PURL": purl.replace(old, new)}
            cases.append((f"{prefix}/purl-{old}", {**exact, "PkgIdentifier": different}, 1))
        source = cast(dict[str, str], exact["DataSource"])
        for key, value in source.items():
            changed = {**source, key: value + "-different"}
            omitted = {k: v for k, v in source.items() if k != key}
            cases.append((f"{prefix}/vendor-{key}", {**exact, "DataSource": changed}, 1))
            cases.append((f"{prefix}/missing-{key}", {**exact, "DataSource": omitted}, 1))
        malformed_values: tuple[object, ...] = (7, 7.5, True, [], {})
        for malformed in malformed_values:
            label = f"{prefix}/malformed-{type(malformed).__name__}"
            cases.append((label, {**exact, "FixedVersion": malformed}, None))
    return cases


def _check_glibc_mixed(
    binary: str, policy: Path, private: Path, *, dpkg_visible: bool, glibc_visible: bool
) -> None:
    """Require the complete retained native inventory, including an unrelated secret."""
    dpkg = _dpkg_finding()
    glibc = [_glibc_finding(package) for package in ("libc-bin", "libc6")]
    other = {**_visible_source_cases()[0][1], "Severity": "HIGH"}
    report = json.loads(_report_bytes(other))
    row = report["Results"][0]
    row["Vulnerabilities"] = [dpkg, *glibc, other]
    row["Secrets"] = [
        {
            "RuleID": "synthetic-fixture",
            "Category": "fixture",
            "Severity": "HIGH",
            "Title": "synthetic finding",
            "StartLine": 1,
            "EndLine": 1,
            "Code": {"Lines": None},
            "Match": "synthetic only",
        }
    ]
    result = _invoke(
        [
            binary,
            "convert",
            "--quiet",
            "--format",
            "json",
            "--ignore-policy",
            str(policy),
            "--ignorefile",
            "/dev/null",
            "/dev/stdin",
        ],
        private,
        payload=json.dumps(report).encode(),
    )
    if result.returncode != 0:
        raise ValueError("glibc mixed report: native Trivy conversion failed")
    row["Vulnerabilities"] = (
        ([dpkg] if dpkg_visible else []) + (glibc if glibc_visible else []) + [other]
    )
    if json.loads(result.stdout) != report:
        raise ValueError("glibc mixed report: unexpected finding or secret inventory")


def _run_glibc_contract(binary: str, scan_copy: Path, private: Path) -> int:
    """Check both independent UTC boundaries on disposable, config-bound policies."""
    from datetime import datetime

    shared = _policy_bytes(private / "shared-control.rego")
    if shared == RETIRED_POLICY:
        return 0
    image_id = backend_policy_image_id(shared, _policy_bytes(scan_copy))
    dpkg = backend_policy_bytes(shared, image_id)
    qualified = backend_policy_bytes(shared, image_id, glibc=True)
    jan16 = int(datetime.fromisoformat(DPKG_CUTOFF).timestamp()) * 1_000_000_000
    jan22 = int(datetime.fromisoformat(GLIBC_CUTOFF).timestamp()) * 1_000_000_000
    count = 0
    for label, policy, tick, dpkg_visible, glibc_visible in (
        ("shared", shared, jan16 - 1, True, True),
        ("dpkg", dpkg, jan16 - 1, False, True),
        ("before-dpkg", qualified, jan16 - 1, False, False),
        ("at-dpkg", qualified, jan16, True, False),
        ("after-dpkg", qualified, jan16 + 1, True, False),
        ("before-glibc", qualified, jan22 - 1, True, False),
        ("at-glibc", qualified, jan22, True, True),
        ("after-glibc", qualified, jan22 + 1, True, True),
    ):
        fixed = private / f"glibc-{label}.rego"
        with fixed.open("xb") as stream:
            stream.write(_fixed_clock(policy, tick))
        _check_glibc_mixed(
            binary, fixed, private, dpkg_visible=dpkg_visible, glibc_visible=glibc_visible
        )
        count += 1
        if label == "before-glibc":
            count += _run_cases(binary, fixed, private, _glibc_cases())
    return count


def main() -> int:
    try:
        with tempfile.TemporaryDirectory(prefix="pulseplate-trivy-convert-") as directory:
            private = Path(directory).resolve(strict=True)
            (private / "tmp").mkdir(mode=0o700)
            (private / "cache").mkdir(mode=0o700)
            control = _active_control_policy(SCAN_POLICY, private)
            binary = _trivy_binary()
            _require_version(binary, private)
            case_count = _run_contract(binary, control, private)
            dpkg_count = _run_dpkg_contract(binary, control, private)
            glibc_count = _run_glibc_contract(binary, control, private)
    except (ValueError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(f"Native Trivy retirement contract passed: {case_count} cases")
    print(f"Native Trivy dpkg contract passed: {dpkg_count} cases")
    print(f"Native Trivy glibc contract passed: {glibc_count} cases")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
