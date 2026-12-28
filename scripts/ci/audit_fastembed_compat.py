#!/usr/bin/env python3
"""Prepare and validate one strict advisory query; the shell owns scanner execution.

Only the byte-proven FastEmbed and Pillow builds use upstream comparands.
Each comparison preserves the scanner's actual exit and raw findings. The
Pillow backport decision is separate from the upstream scanner result.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import sys
from urllib.parse import unquote, urljoin, urlparse
import zipfile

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
    PILLOW_BACKPORT_EXPIRY,
    PILLOW_BACKPORT_INDEX,
    PILLOW_BACKPORTS,
    PILLOW_PRIVATE_VERSION,
    _admit_private_proxy_netrc_auth,
    fetch_pillow_backport_wheel,
    pillow_backport_links,
    require_current_pillow_backport,
    resolve_private_proxy_settings,
)

PRIVATE_VERSION = "0.8.0+pulseplate.1"
SOURCE_SHA256 = "40bee672657574a1009e35ec50030a55f2b426842cb011845379817641bbbbd0"
PRIVATE_SHA256 = "3dd7642eb4d7ceecf208df4c9e290b08f14f28007b056ff81488810b9a366a45"
RECIPE_SHA256 = "d8c1f34ee1097236614913442b51156926d1bb6c15f854d429f95d72c94c8d41"
LOCK_LIMIT = 500_000
REPORT_LIMIT = 16 * 1024 * 1024
PILLOW_CVE = "CVE-2026-137940"
PILLOW_ALIAS = "GHSA-rr9w-vmjp-9cg9"
PILLOW_STDERR = (
    b"WARNING:pip_audit._cli:--no-deps is supported, but users are encouraged to fully hash "
    b"their pinned dependencies\n"
    b"WARNING:pip_audit._cli:Consider using a tool like `pip-compile`: "
    b"https://pip-tools.readthedocs.io/en/latest/#using-hashes\n"
    b"Found 1 known vulnerability in 1 package\n"
)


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
    substitutions: dict[str, str] = {}
    original: dict[str, str] = {}
    for name, pin in pins.items():
        version = Version(pin.version)
        if pin.marker is not None or pin.url is not None:
            raise AuditFailure("unsupported_requirement_metadata")
        if version.local is not None:
            if name == "fastembed" and pin.version == PRIVATE_VERSION and not pin.extras:
                substitutions[name] = "0.8.0"
            elif name == "pillow" and pin.version == PILLOW_PRIVATE_VERSION and not pin.extras:
                substitutions[name] = "13.0.0"
            else:
                raise AuditFailure("unsupported_private_dependency")
        original[name] = str(version)
    lines = text.splitlines(keepends=True)
    for name, upstream in substitutions.items():
        coordinate = f"{name}=={original[name]}"
        selected = [
            i for i, line in enumerate(lines) if line.split("#", 1)[0].strip() == coordinate
        ]
        if len(selected) != 1:
            raise AuditFailure("unsupported_private_requirement_carrier")
        index = selected[0]
        lines[index] = lines[index].replace(coordinate, f"{name}=={upstream}", 1)
    return "".join(lines).encode("utf-8"), original, original | substitutions, bool(substitutions)


def _acquire_pillow(work_dir: Path) -> None:
    """Fetch four pinned wheels once per affected manifest into a new directory."""
    directory = work_dir / "pillow-backport"
    directory.mkdir(mode=0o700)
    for filename, link in pillow_backport_links().items():
        _new_bytes(directory / filename, fetch_pillow_backport_wheel(filename, link))


def _prove_pillow(work_dir: Path) -> dict[str, dict[str, str]]:
    """Rebind every staged wheel to the installer pins without executing native code."""
    require_current_pillow_backport()
    directory = work_dir / "pillow-backport"
    descriptor = builder._directory_fd(directory)
    try:
        if len(PILLOW_BACKPORTS) != 4 or set(os.listdir(descriptor)) != set(PILLOW_BACKPORTS):
            raise AuditFailure("pillow_wheel_inventory")
    finally:
        os.close(descriptor)
    proof: dict[str, dict[str, str]] = {}
    for filename, approved in PILLOW_BACKPORTS.items():
        payload = builder._read_regular(directory / filename, approved.size)
        if len(payload) != approved.size or _hash(payload) != approved.sha256:
            raise AuditFailure("pillow_wheel_identity")
        with zipfile.ZipFile(io.BytesIO(payload)) as wheel:
            if wheel.namelist().count(approved.member) != 1:
                raise AuditFailure("pillow_extension_inventory")
            member = wheel.getinfo(approved.member)
            if (
                member.file_size > 2 * 1024 * 1024
                or _hash(wheel.read(member)) != approved.extension_sha256
            ):
                raise AuditFailure("pillow_extension_identity")
        proof[filename] = {
            "wheel_sha256": approved.sha256,
            "extension_sha256": approved.extension_sha256,
        }
    return proof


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
            output.with_suffix(".failure.json"),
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
    query, pins, _, _ = _projection(original)
    _new_bytes(work_dir / "original.txt", original)
    if pins.get("pillow") == PILLOW_PRIVATE_VERSION:
        _acquire_pillow(work_dir)
        _prove_pillow(work_dir)
    if pins.get("fastembed") == PRIVATE_VERSION:
        _acquire_pair(work_dir)
        _prove_pair(work_dir)
    _new_bytes(work_dir / "comparand.txt", query)
    if builder._read_regular(manifest, LOCK_LIMIT) != original:
        raise AuditFailure("original_manifest_changed")
    _new_bytes(output, b"")
    _new_bytes(output.with_suffix(".stderr.log"), b"")
    home = work_dir / "scanner-home"
    home.mkdir(mode=0o700)


def _report_inventory(
    raw: bytes, expected: dict[str, str], *, require_pillow_finding: bool = False
) -> int:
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
    matches_pillow = False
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
            matches_pillow = (
                name == "pillow"
                and version == "13.0.0"
                and vulnerability["id"] == PILLOW_CVE
                and vulnerability.get("aliases") == [PILLOW_ALIAS]
                and vulnerability["fix_versions"] == []
                and bool(vulnerability.get("description", "").strip())
            )
            findings += 1
    if actual != expected:
        raise AuditFailure("scanner_inventory_mismatch")
    if require_pillow_finding and (findings != 1 or not matches_pillow):
        raise AuditFailure("pillow_advisory_inventory_mismatch")
    return findings


def validate(
    manifest: Path,
    output: Path,
    work_dir: Path,
    *,
    scanner_exit: int,
    scanner_version: str,
    auditor: str,
    pre_push: bool = False,
    emit_decision: bool = False,
) -> bool:
    """Capture scanner bytes before any fallible network or provenance checks."""
    failure = output.with_suffix(".failure.json")
    evidence = output.with_suffix(".evidence.json")
    if os.path.lexists(failure) or os.path.lexists(evidence):
        raise AuditFailure("stale_audit_output_exists")
    stderr: bytes | None = None
    raw: bytes | None = None
    try:
        stderr = builder._read_regular(output.with_suffix(".stderr.log"), REPORT_LIMIT)
        raw = builder._read_regular(output, REPORT_LIMIT)
        return _validate_snapshot(
            manifest,
            output,
            work_dir,
            raw=raw,
            stderr=stderr,
            scanner_exit=scanner_exit,
            scanner_version=scanner_version,
            auditor=auditor,
            pre_push=pre_push,
            emit_decision=emit_decision,
        )
    except Exception:
        if not os.path.lexists(evidence):
            # Never copy the manifest, transport error, environment or credentials.
            diagnostic: dict[str, object] = {
                "scanner_exit": scanner_exit,
                "passed": False,
                "policy_passed": False,
                "diagnostic": "incomplete_validation",
            }
            for name, payload in (("stderr", stderr), ("report", raw)):
                if payload is not None:
                    diagnostic[f"raw_{name}_sha256"] = _hash(payload)
                    diagnostic[f"raw_{name}_base64"] = base64.b64encode(payload).decode("ascii")
            _new_bytes(failure, (json.dumps(diagnostic, sort_keys=True) + "\n").encode())
        raise


def _validate_snapshot(
    manifest: Path,
    output: Path,
    work_dir: Path,
    *,
    raw: bytes,
    stderr: bytes,
    scanner_exit: int,
    scanner_version: str,
    auditor: str,
    pre_push: bool,
    emit_decision: bool,
) -> bool:
    """Rebind actual inputs/provenance and raw report; never trust a prepared verdict."""
    original = builder._read_regular(work_dir / "original.txt", LOCK_LIMIT)
    if builder._read_regular(manifest, LOCK_LIMIT) != original:
        raise AuditFailure("original_manifest_changed")
    query, original_pins, query_pins, private = _projection(original)
    if builder._read_regular(work_dir / "comparand.txt", LOCK_LIMIT) != query:
        raise AuditFailure("comparand_bytes_changed")
    provenance = (
        _prove_pair(work_dir) if original_pins.get("fastembed") == PRIVATE_VERSION else None
    )
    pillow = original_pins.get("pillow") == PILLOW_PRIVATE_VERSION
    if pillow:
        # Recheck the isolated index after the scanner. Reuse only the four
        # downloaded payloads, independently rebound below to the same pins.
        pillow_backport_links()
    pillow_proof = _prove_pillow(work_dir) if pillow else None
    if pre_push and manifest != Path("requirements.txt"):
        raise AuditFailure("pre_push_manifest_mismatch")
    if (
        builder._read_regular(output, REPORT_LIMIT) != raw
        or builder._read_regular(output.with_suffix(".stderr.log"), REPORT_LIMIT) != stderr
        or builder._read_regular(manifest, LOCK_LIMIT) != original
        or builder._read_regular(work_dir / "comparand.txt", LOCK_LIMIT) != query
    ):
        raise AuditFailure("audit_input_changed_during_validation")
    findings: int | None = None
    error: str | None = None
    try:
        version_prefix = "pip-audit "
        if not scanner_version.startswith(version_prefix) or len(scanner_version) > 100:
            raise AuditFailure("scanner_version_unavailable")
        Version(scanner_version[len(version_prefix) :])
        findings = _report_inventory(raw, query_pins, require_pillow_finding=pillow)
    except AuditFailure as exc:
        error = str(exc)
    except ValueError:
        error = "scanner_version_invalid"
    passed = scanner_exit == 0 and error is None and findings == 0
    policy_passed = passed
    if pillow:
        policy_passed = (
            type(scanner_exit) is int
            and scanner_exit == 1
            and scanner_version == "pip-audit 2.10.1"
            and stderr == PILLOW_STDERR
            and error is None
            and findings == 1
        )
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
            *(["--timeout", "60"] if pre_push else []),
            "-f",
            "json",
            "-o",
            str(output),
        ],
        "raw_report_sha256": _hash(raw),
        "raw_stderr_sha256": _hash(stderr),
        "raw_stderr_base64": base64.b64encode(stderr).decode("ascii"),
        "inventory_validation_error": error,
        "findings": findings,
        "passed": passed,
        "replay_admission": "new-output-only; existing output paths fail closed",
        "execution_evidence": "shell-reported exit; no independent execution attestation",
    }
    upstream_assets = [_hash(original), _hash(query), _hash(raw), _hash(stderr)]
    if provenance is not None:
        upstream_assets.extend(provenance.values())
    if pillow_proof is not None:
        require_current_pillow_backport()
        evidence.update(
            {
                "policy_version": "pillow-13.0.0-pulseplate.1-v1",
                "policy_passed": policy_passed,
                "pillow_backport_proof": pillow_proof,
                "pillow_proof_scope": "isolated_index_and_pinned_wheel_bytes",
                "pillow_index": PILLOW_BACKPORT_INDEX,
                "pillow_expires_utc": PILLOW_BACKPORT_EXPIRY.isoformat(),
                "pillow_disposition": PILLOW_CVE if policy_passed else None,
            }
        )
        for identity in pillow_proof.values():
            upstream_assets.extend(identity.values())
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
    if emit_decision and policy_passed:
        decision = "pillow-backport" if pillow_proof is not None else "clean"
        print(f"{decision}:{output}")
    return policy_passed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("phase", choices=("prepare", "validate"))
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--work-dir", required=True, type=Path)
    parser.add_argument("--scanner-exit", type=int)
    parser.add_argument("--scanner-version")
    parser.add_argument("--auditor")
    parser.add_argument("--pre-push", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.phase == "prepare":
            if args.pre_push or any(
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
                pre_push=args.pre_push,
                emit_decision=True,
            )
            else 1
        )
    except Exception as exc:
        detail = str(exc) if isinstance(exc, AuditFailure) else type(exc).__name__
        print(f"[ci_pip_audit] ERROR: comparison validation failed: {detail}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
