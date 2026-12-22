#!/usr/bin/env python3
"""Prepare and validate one strict advisory query; the shell owns scanner execution.

Only the byte-proven FastEmbed compatibility wheel may use upstream 0.8.0 as
an explicit advisory comparand. No private-version or universal safety claim
follows from that comparison. Intermediate files carry bytes, not authority.
"""

from __future__ import annotations

import argparse
import base64
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
from urllib.parse import unquote, urljoin, urlparse

from packaging.version import Version

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.ci import build_fastembed_compat_wheel as builder
from scripts.ci.compile_locked_python_requirements import _exact_pin_map
from scripts.ci.check_private_python_proxy_health import (
    _parse_simple_page_anchors,
    fetch_project_page,
    project_page_url,
    trusted_exact_pin_wheel_hashes,
    validate_index_url,
)
from scripts.ci.install_locked_python_requirements import (
    _admit_private_proxy_netrc_auth,
    resolve_private_proxy_settings,
)

PRIVATE_VERSION = "0.8.0+pulseplate.1"
SOURCE_SHA256 = "40bee672657574a1009e35ec50030a55f2b426842cb011845379817641bbbbd0"
PRIVATE_SHA256 = "3dd7642eb4d7ceecf208df4c9e290b08f14f28007b056ff81488810b9a366a45"
RECIPE_SHA256 = "d8c1f34ee1097236614913442b51156926d1bb6c15f854d429f95d72c94c8d41"
LOCK_LIMIT = 500_000
REPORT_LIMIT = 16 * 1024 * 1024


class AuditFailure(ValueError):
    """A constant diagnostic without credentials or untrusted payload text."""


def _hash(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _new_bytes(path: Path, content: bytes) -> None:
    parent = builder._directory_fd(path.parent)
    try:
        descriptor = os.open(
            path.name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
            dir_fd=parent,
        )
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
    finally:
        os.close(parent)


def _projection(content: bytes) -> tuple[bytes, dict[str, str], dict[str, str], bool]:
    try:
        text = content.decode("utf-8")
        if any(line.split("#", 1)[0].strip().startswith("-") for line in text.splitlines()):
            raise AuditFailure("unsupported_requirement_directive")
        pins = _exact_pin_map(text, label="audit input")
    except (RuntimeError, UnicodeError, ValueError) as exc:
        raise AuditFailure("invalid_exact_requirement_inventory") from exc
    private = False
    original: dict[str, str] = {}
    for name, pin in pins.items():
        version = Version(pin.version)
        if pin.marker is not None or pin.url is not None:
            raise AuditFailure("unsupported_requirement_metadata")
        if version.local is not None:
            if name != "fastembed" or pin.version != PRIVATE_VERSION or pin.extras:
                raise AuditFailure("unsupported_private_dependency")
            private = True
        original[name] = str(version)
    comparand = dict(original)
    if private:
        lines = text.splitlines(keepends=True)
        selected = [
            i
            for i, line in enumerate(lines)
            if line.split("#", 1)[0].strip() == f"fastembed=={PRIVATE_VERSION}"
        ]
        if len(selected) != 1:
            raise AuditFailure("unsupported_private_requirement_carrier")
        index = selected[0]
        lines[index] = lines[index].replace(f"fastembed=={PRIVATE_VERSION}", "fastembed==0.8.0", 1)
        text = "".join(lines)
        comparand["fastembed"] = "0.8.0"
    return text.encode("utf-8"), original, comparand, private


def _acquire_pair(work_dir: Path) -> None:
    index, trusted_host = resolve_private_proxy_settings(index_url=None, trusted_host=None)
    index = validate_index_url(index)
    if trusted_host is not None:
        raise AuditFailure("verified_https_required")
    page = project_page_url(index, "fastembed")
    authorization = _admit_private_proxy_netrc_auth(parsed_url=urlparse(page), trusted_host=None)
    status, body = fetch_project_page(
        page, timeout_seconds=60, max_bytes=REPORT_LIMIT, authorization_header=authorization
    )
    if status != 200 or len(body) > REPORT_LIMIT:
        raise AuditFailure("private_project_page_failed")
    anchors, malformed = _parse_simple_page_anchors(body)
    if malformed:
        raise AuditFailure("private_project_page_malformed")
    for version, filename, size, digest in (
        ("0.8.0", builder.SOURCE_FILENAME, 116572, SOURCE_SHA256),
        (PRIVATE_VERSION, builder.OUTPUT_FILENAME, 116726, PRIVATE_SHA256),
    ):
        hashes = trusted_exact_pin_wheel_hashes(
            body=body, project_url=page, normalized_project="fastembed", expected_version=version
        )
        if hashes.get(filename.lower()) != digest:
            raise AuditFailure("private_wheel_advertised_digest_mismatch")
        links = [
            urljoin(page, anchor.href).split("#", 1)[0]
            for anchor in anchors
            if unquote(urlparse(anchor.href).path.rsplit("/", 1)[-1]).lower() == filename.lower()
        ]
        if len(links) != 1:
            raise AuditFailure("private_wheel_link_cardinality")
        status, wheel = fetch_project_page(
            links[0], timeout_seconds=60, max_bytes=size, authorization_header=authorization
        )
        if status != 200 or len(wheel) != size or _hash(wheel) != digest:
            raise AuditFailure("private_wheel_bytes_mismatch")
        _new_bytes(work_dir / filename, wheel)


def _prove_pair(work_dir: Path) -> dict[str, str]:
    recipe = builder._read_regular(builder.RECIPE_PATH, 8192)
    if _hash(recipe) != RECIPE_SHA256:
        raise AuditFailure("compat_recipe_changed")
    source = builder._read_regular(work_dir / builder.SOURCE_FILENAME, 116572)
    private = builder._read_regular(work_dir / builder.OUTPUT_FILENAME, 116726)
    if _hash(source) != SOURCE_SHA256 or _hash(private) != PRIVATE_SHA256:
        raise AuditFailure("compat_wheel_identity_changed")
    if builder._transform(source, builder._load_recipe()) != private:
        raise AuditFailure("compat_wheel_derivation_mismatch")
    if builder._read_regular(builder.RECIPE_PATH, 8192) != recipe:
        raise AuditFailure("compat_recipe_changed")
    return {
        "source_wheel_sha256": SOURCE_SHA256,
        "private_wheel_sha256": PRIVATE_SHA256,
        "recipe_sha256": RECIPE_SHA256,
    }


def prepare(manifest: Path, output: Path, work_dir: Path) -> None:
    """Capture original and query bytes; reserve fresh scanner output paths."""
    if any(
        os.path.lexists(path)
        for path in (
            output,
            output.with_suffix(".stderr.log"),
            output.with_suffix(".evidence.json"),
        )
    ):
        raise AuditFailure("stale_audit_output_exists")
    descriptor = builder._directory_fd(work_dir)
    try:
        if os.fstat(descriptor).st_mode & 0o077:
            raise AuditFailure("private_work_directory_required")
    finally:
        os.close(descriptor)
    original = builder._read_regular(manifest, LOCK_LIMIT)
    query, _, _, private = _projection(original)
    _new_bytes(work_dir / "original.txt", original)
    if private:
        _acquire_pair(work_dir)
        _prove_pair(work_dir)
    _new_bytes(work_dir / "comparand.txt", query)
    if builder._read_regular(manifest, LOCK_LIMIT) != original:
        raise AuditFailure("original_manifest_changed")
    _new_bytes(output, b"")
    _new_bytes(output.with_suffix(".stderr.log"), b"")
    home = work_dir / "scanner-home"
    home.mkdir(mode=0o700)


def _report_inventory(raw: bytes, expected: dict[str, str]) -> int:
    try:
        document = json.loads(
            raw,
            object_pairs_hook=builder._json_object,
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError()),
        )
    except (ValueError, UnicodeError) as exc:
        raise AuditFailure("invalid_scanner_json") from exc
    if (
        type(document) is not dict
        or set(document) != {"dependencies", "fixes"}
        or document["fixes"] != []
        or type(document["dependencies"]) is not list
    ):
        raise AuditFailure("invalid_scanner_report_shape")
    actual: dict[str, str] = {}
    findings = 0
    for row in document["dependencies"]:
        if (
            type(row) is not dict
            or set(row) != {"name", "version", "vulns"}
            or type(row["name"]) is not str
            or type(row["version"]) is not str
            or type(row["vulns"]) is not list
        ):
            raise AuditFailure("skipped_or_malformed_scanner_dependency")
        name, version = row["name"], row["version"]
        if name not in expected or name in actual or version != expected[name]:
            raise AuditFailure("scanner_inventory_mismatch")
        actual[name] = version
        for vulnerability in row["vulns"]:
            if (
                type(vulnerability) is not dict
                or not {"id", "fix_versions"} <= set(vulnerability)
                or not set(vulnerability) <= {"id", "fix_versions", "aliases", "description"}
            ):
                raise AuditFailure("malformed_scanner_finding")
            if (
                type(vulnerability["id"]) is not str
                or not vulnerability["id"]
                or type(vulnerability["fix_versions"]) is not list
                or any(type(value) is not str for value in vulnerability["fix_versions"])
            ):
                raise AuditFailure("malformed_scanner_finding")
            if "aliases" in vulnerability and (
                type(vulnerability["aliases"]) is not list
                or any(type(value) is not str for value in vulnerability["aliases"])
            ):
                raise AuditFailure("malformed_scanner_finding")
            if "description" in vulnerability and type(vulnerability["description"]) is not str:
                raise AuditFailure("malformed_scanner_finding")
            findings += 1
    if actual != expected:
        raise AuditFailure("scanner_inventory_mismatch")
    return findings


# One owner-accepted risk. Neither a general allowlist nor an installer source.
_PILLOW_CUTOFF = datetime(2027, 1, 21, 21, tzinfo=timezone.utc)
_PILLOW_METADATA = "https://pypi.org/pypi/pillow/json"
_PILLOW_RELEASES = "390e0677a7fbe71d335b9fb6c78129b96a2ce44b411dc218e67545bf3547ae45"  # pragma: allowlist secret - public PyPI release inventory
_PILLOW_STDERR = "ee67b66c3ace0de4bd58b5a34234200dfaac5263b567946194b24b09a99d127d"  # pragma: allowlist secret - native scanner stderr
_PILLOW_INPUTS = {
    "requirements.txt": "0259c31274fcc0f38d7cca9976a9accdf2396f67c9a74a268365e6dc714fa25c",  # pragma: allowlist secret - public lockfile SHA-256
    "requirements-docker-runtime.txt": "b114aa67db3a17054c6602999796678acd318228dfe4f75e39bf376d0ef64cc4",  # pragma: allowlist secret - public lockfile SHA-256
    "requirements-rag-vector.txt": "b05db49ba66c53b6654112253dc4d2338c6c9d358a211ed0ff44d9100987cfb0",  # pragma: allowlist secret - public lockfile SHA-256
    "requirements-rag-vector-cpu.txt": "1dabf57f7f19078f4402a0323a529ae44a53513b2919d268a803879b7ec0fcf4",  # pragma: allowlist secret - public lockfile SHA-256
}
_PILLOW_CVE = "CVE-2026-137940"
_PILLOW_ALIAS = "GHSA-rr9w-vmjp-9cg9"


def _audit_now() -> datetime:
    return datetime.now(timezone.utc)


def _pillow_observation() -> dict[str, str] | None:
    """Require the complete observed release inventory. Even unrelated drift stops this path."""
    status, raw = fetch_project_page(_PILLOW_METADATA, timeout_seconds=15, max_bytes=REPORT_LIMIT)
    if status != 200 or not 0 < len(raw) <= REPORT_LIMIT:
        return None
    page = json.loads(
        raw,
        object_pairs_hook=builder._json_object,
        parse_constant=lambda _: (_ for _ in ()).throw(ValueError()),
    )
    releases = json.dumps(page["releases"], sort_keys=True, separators=(",", ":")).encode()
    info = page["info"]
    advisories = page["vulnerabilities"]
    if not (
        info["name"] == "pillow"
        and info["version"] == "13.0.0"
        and info["yanked"] is False
        and _hash(releases) == _PILLOW_RELEASES
        and type(advisories) is list
        and len(advisories) == 1
        and advisories[0]["id"] == _PILLOW_ALIAS
        and advisories[0]["aliases"] == [_PILLOW_CVE]
        and advisories[0]["fixed_in"] == []
    ):
        return None
    now = _audit_now()
    if now >= _PILLOW_CUTOFF:
        return None
    return {
        "observed_at": now.isoformat(),
        "source": _PILLOW_METADATA,
        "metadata_sha256": _hash(raw),
        "releases_sha256": _PILLOW_RELEASES,
        "expires_at": _PILLOW_CUTOFF.isoformat(),
    }


def _pillow_risk(
    manifest: Path, original: bytes, raw: bytes, stderr: bytes
) -> dict[str, str] | None:
    """Only called after strict full inventory and FastEmbed provenance validation."""
    if (
        manifest.parent != Path(".")
        or _PILLOW_INPUTS.get(manifest.name) != _hash(original)
        or _hash(stderr) != _PILLOW_STDERR
        or _audit_now() >= _PILLOW_CUTOFF
    ):
        return None
    findings = [
        (dep["name"], dep["version"], vuln["id"], vuln.get("aliases"), vuln["fix_versions"])
        for dep in json.loads(raw)["dependencies"]
        for vuln in dep["vulns"]
    ]
    if findings != [("pillow", "13.0.0", _PILLOW_CVE, [_PILLOW_ALIAS], [])]:
        return None
    return _pillow_observation()


def validate(
    manifest: Path,
    output: Path,
    work_dir: Path,
    *,
    scanner_exit: int,
    scanner_version: str,
    auditor: str,
    profile: str = "hosted",
) -> bool:
    """Rebind actual inputs/provenance and raw report; never trust a prepared verdict."""
    if profile not in ("hosted", "pre-push") or (
        profile == "pre-push" and manifest != Path("requirements.txt")
    ):
        raise AuditFailure("audit_profile_mismatch")
    original = builder._read_regular(work_dir / "original.txt", LOCK_LIMIT)
    if builder._read_regular(manifest, LOCK_LIMIT) != original:
        raise AuditFailure("original_manifest_changed")
    query, original_pins, query_pins, private = _projection(original)
    if builder._read_regular(work_dir / "comparand.txt", LOCK_LIMIT) != query:
        raise AuditFailure("comparand_bytes_changed")
    provenance = _prove_pair(work_dir) if private else None
    version_prefix = "pip-audit "
    if not scanner_version.startswith(version_prefix) or len(scanner_version) > 100:
        raise AuditFailure("scanner_version_unavailable")
    Version(scanner_version[len(version_prefix) :])
    raw = builder._read_regular(output, REPORT_LIMIT)
    stderr = builder._read_regular(output.with_suffix(".stderr.log"), REPORT_LIMIT)
    findings: int | None = None
    error: str | None = None
    try:
        findings = _report_inventory(raw, query_pins)
    except AuditFailure as exc:
        error = str(exc)
    passed = scanner_exit == 0 and error is None and findings == 0
    accepted = None
    policy_error = None
    if (
        error is None
        and findings == 1
        and type(scanner_exit) is int
        and scanner_exit == 1
        and scanner_version == "pip-audit 2.10.1"
    ):
        try:
            accepted = _pillow_risk(manifest, original, raw, stderr)
            if accepted is None:
                policy_error = "temporary_risk_not_eligible"
            if accepted is not None and (
                builder._read_regular(manifest, LOCK_LIMIT) != original
                or builder._read_regular(output, REPORT_LIMIT) != raw
                or builder._read_regular(output.with_suffix(".stderr.log"), REPORT_LIMIT) != stderr
                or builder._read_regular(work_dir / "comparand.txt", LOCK_LIMIT) != query
                or (private and _prove_pair(work_dir) != provenance)
                or _audit_now() >= _PILLOW_CUTOFF
            ):
                raise AuditFailure("evidence_changed_before_policy_decision")
        except Exception as exc:
            policy_error = (
                "evidence_changed_before_policy_decision"
                if accepted is not None
                else "release_observation_unavailable"
            )
            accepted = None
            print(f"[ci_pip_audit] {policy_error} ({type(exc).__name__})", file=sys.stderr)
    evidence = {
        "asset_type": "python_dependency_advisory_comparison",
        "policy_version": "fastembed-0.8.0-pulseplate.1-v1",
        "original_input_sha256": _hash(original),
        "comparand_input_sha256": _hash(query),
        "original_coordinates": original_pins,
        "query_coordinates": query_pins,
        "upstream_comparison": private,
        "private_version_directly_audited": False,
        "provenance": provenance,
        "scanner_version": scanner_version,
        "scanner_exit": scanner_exit,
        "scanner_argv": [
            auditor,
            "-r",
            str(work_dir / "comparand.txt"),
            "--no-deps",
            "--disable-pip",
            "--strict",
            "-f",
            "json",
            "-o",
            str(output),
            *(["--timeout", "60"] if profile == "pre-push" else []),
        ],
        "raw_report_sha256": _hash(raw),
        "raw_stderr_sha256": _hash(stderr),
        "inventory_validation_error": error,
        "findings": findings,
        "passed": passed,
        "replay_admission": "new-output-only; existing output paths fail closed",
        "execution_evidence": "shell-reported exit; no independent execution attestation",
    }
    upstream_assets = [_hash(original), _hash(query), _hash(raw), _hash(stderr)]
    if policy_error:
        evidence["policy_error"] = policy_error
        if policy_error == "evidence_changed_before_policy_decision":
            evidence["original_report_base64"] = base64.b64encode(raw).decode("ascii")
        if _hash(stderr) == _PILLOW_STDERR:
            evidence["native_stderr"] = stderr.decode("ascii")
    if accepted is not None:
        evidence["temporary_risk"] = {
            **accepted,
            "package": "pillow",
            "version": "13.0.0",
            "id": _PILLOW_CVE,
            "alias": _PILLOW_ALIAS,
            "native_stderr": stderr.decode("ascii"),
        }
        upstream_assets.append(accepted["metadata_sha256"])
    if provenance is not None:
        upstream_assets.extend(provenance.values())
    evidence["upstream_assets"] = upstream_assets
    evidence["idempotency_key"] = _hash(
        json.dumps(evidence, sort_keys=True, separators=(",", ":")).encode()
    )
    evidence["fingerprint"] = _hash(
        json.dumps(evidence, sort_keys=True, separators=(",", ":")).encode()
    )
    _new_bytes(
        output.with_suffix(".evidence.json"),
        (json.dumps(evidence, sort_keys=True, indent=2) + "\n").encode(),
    )
    if accepted is not None:
        if _audit_now() >= _PILLOW_CUTOFF:
            raise AuditFailure("temporary_risk_expired")
        print(
            f"[ci_pip_audit] TEMPORARY RISK {_PILLOW_CVE} Pillow 13.0.0, "
            f"native exit 1, expires {accepted['expires_at']} or earlier release. Evidence {output}",
            file=sys.stderr,
        )
    return passed or accepted is not None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "validate"))
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--work-dir", required=True, type=Path)
    parser.add_argument("--scanner-exit", type=int)
    parser.add_argument("--scanner-version")
    parser.add_argument("--auditor")
    parser.add_argument("--profile", choices=("hosted", "pre-push"), default="hosted")
    args = parser.parse_args(argv)
    try:
        if args.phase == "prepare":
            if any(
                value is not None
                for value in (args.scanner_exit, args.scanner_version, args.auditor)
            ):
                raise AuditFailure("prepare_rejects_terminal_metadata")
            prepare(args.manifest, args.output, args.work_dir)
            return 0
        if args.scanner_exit is None or args.scanner_version is None or args.auditor is None:
            raise AuditFailure("scanner_terminal_metadata_required")
        return (
            0
            if validate(
                args.manifest,
                args.output,
                args.work_dir,
                scanner_exit=args.scanner_exit,
                scanner_version=args.scanner_version,
                auditor=args.auditor,
                profile=args.profile,
            )
            else 1
        )
    except Exception as exc:
        detail = str(exc) if isinstance(exc, AuditFailure) else type(exc).__name__
        print(f"[ci_pip_audit] ERROR: comparison validation failed: {detail}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
