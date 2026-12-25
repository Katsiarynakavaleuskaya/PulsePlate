#!/usr/bin/env python3
"""Bind one staging dispatch to the published CD pair before any host contact."""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess  # nosec B404: native Git ancestry and authenticated gh API require CLIs (remove-by: 2027-01-31, ref: OPS-03A-STAGING-01)
import sys
import tempfile
from typing import Any
import zipfile

ROOT = Path(__file__).resolve().parents[2]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from scripts.ci import check_docker_provenance_attestation as native
from scripts.ci.check_pgvector_attestations import loads
from scripts.ops import staging_runtime_diagnostics as observer

REPOSITORY = "Katsiarynakavaleuskaya/PulsePlate"
REPOSITORY_ID = 1043311030
REF = "refs/heads/main"
WORKFLOW = ".github/workflows/cd.yml"
SOURCE = "1bdcd7fc0fb91cb7b2726f923169fc00760b697a"  # pragma: allowlist secret - public PR 2507 SHA
RUN = 50776573645
BUILD = 156727697305
ARTIFACT = 17433281613
ARCHIVE_DIGEST = "sha256:5cdc800100a3137c47bf0c42cd72c05eb989c3468cc1d08bc07bc7dc3d86bb32"
ARCHIVE_SIZE = 2332
IMAGES = {"backend": observer.BACKEND_REF, "caddy": observer.CADDY_REF}
PREDICATES = {"provenance": native.PROVENANCE_PREDICATE_TYPE, "sbom": native.SBOM_PREDICATE_TYPE}
SYSTEM_PATH = "/usr/local/bin:/usr/bin:/bin"

# Source paths from cd.yml's staging-contract step. Two installed names differ
# beyond removal of the deploy/ prefix (see docs/deploy/STAGING.md).
SOURCES = (
    "scripts/deploy.sh",
    "deploy/docker-compose.staging.yaml",
    "deploy/prometheus/prometheus.yml",
    "deploy/prometheus/alias-alerts.yml",
    "deploy/prometheus/image-manifest.json",
    "scripts/ci/prometheus_source_image.py",
    "scripts/ci/fetch_docker_source_artifacts.py",
    "deploy/alertmanager/alertmanager.yml",
    "deploy/alertmanager/trivy-ignore.yaml",
    "deploy/postgres-pgvector/image-manifest.json",
    "deploy/Caddyfile",
    "scripts/ops/postgres_backup.sh",
    "scripts/ops/postgres_restore.sh",
    "scripts/ops/check_staging_security.py",
    "scripts/ci/check_pgvector_attestations.py",
    "scripts/ci/check_docker_provenance_attestation.py",
    "deploy/postgres-pgvector/pg_hba.conf",
    "deploy/systemd/pulseplate-staging-storage.conf",
    "deploy/systemd/pulseplate-staging-postgres-backup.service.example",
    "scripts/verify_premium_alias_telemetry.py",
    "scripts/ops/notify_premium_alias_checkpoint_failure.py",
    "deploy/systemd/pulseplate-premium-alias-checkpoint.service.example",
    "deploy/systemd/pulseplate-premium-alias-checkpoint.timer.example",
    "deploy/systemd/pulseplate-premium-alias-checkpoint-failure.service.example",
    "deploy/systemd/pulseplate-postgres-backup.timer.example",
)
# The installed contract remains the original release. Pin the two reviewed
# controller-only changes separately so a later change cannot enter this release.
CONTROLLER_FILES = {
    "scripts/deploy.sh": (
        "100755",
        "cf12c27b0c97517f6b8504f36e035e2cf574d157339bc3f97b2c6ef6ef085e23",  # pragma: allowlist secret - public file digest
    ),
    "scripts/ci/fetch_docker_source_artifacts.py": (
        "100644",
        "897e0b219941293363166466086687702aed2e64aabf89eb87c47b683621c777",  # pragma: allowlist secret - public file digest
    ),
}
RENAMES = {
    "scripts/deploy.sh": "deploy.sh",
    "deploy/systemd/pulseplate-staging-postgres-backup.service.example": (
        "systemd/pulseplate-postgres-backup.service.example"
    ),
}


class Rejected(ValueError):
    """A fixed, safe diagnostic without API, command or credential content."""


def _require(condition: bool, reason: str) -> None:
    if not condition:
        raise Rejected(reason)


def _command(tool: str, *args: str) -> bytes:
    binary = shutil.which(tool, path=SYSTEM_PATH)
    if not binary or not Path(binary).is_absolute():
        raise Rejected("missing executable")
    env = {"PATH": SYSTEM_PATH, "LC_ALL": "C"}
    if tool == "gh":
        env.update(GH_TOKEN=os.environ["GH_TOKEN"], GITHUB_TOKEN=os.environ["GITHUB_TOKEN"])
    else:
        env.update(
            GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null", GIT_NO_REPLACE_OBJECTS="1"
        )
    with tempfile.TemporaryDirectory() as home, tempfile.TemporaryFile() as output:
        env["HOME"] = home
        subprocess.run(  # nosec B603: fixed native binary search, shell-free bounded argv, isolated env (remove-by: 2027-01-31, ref: OPS-03A-STAGING-01)
            [binary, *args],
            cwd=ROOT,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.DEVNULL,
            timeout=30,
            check=True,
        )
        _require(output.tell() <= 2**21, "oversized response")
        output.seek(0)
        return output.read()


def _api(endpoint: str) -> bytes:
    return _command("gh", "api", "--hostname", "github.com", f"repos/{REPOSITORY}/{endpoint}")


def _expect(value: object, reason: str, **expected: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise Rejected(reason)
    for key, wanted in expected.items():
        if type(value.get(key)) is not type(wanted) or value[key] != wanted:
            raise Rejected(reason)
    return value


def _check_build() -> None:
    identity = {"id": REPOSITORY_ID, "full_name": REPOSITORY}
    success = {"status": "completed", "conclusion": "success", "head_sha": SOURCE}
    run = _expect(
        loads(_api(f"actions/runs/{RUN}")),
        "source CD run",
        id=RUN,
        name="CD",
        event="push",
        path=WORKFLOW,
        head_branch="main",
        run_attempt=1,
        **success,
    )
    for key in ("repository", "head_repository"):
        _expect(run[key], "source repository", **identity)
    job = _expect(
        loads(_api(f"actions/jobs/{BUILD}")),
        "source build",
        id=BUILD,
        run_id=RUN,
        name="build",
        **success,
    )
    steps = job["steps"]
    _require(isinstance(steps, list), "build steps")
    required = [
        "Bind backend checkout to its revision",
        "Verify immutable backend revision",
        "Validate immutable staging image references",
        "Upload staging attestation verification artifact",
    ]
    for name in ("backend", "Caddy"):
        required.extend(
            [
                f"Build & Push {name} image (staging)",
                f"Attest staged {name} image provenance",
                f"Generate staged {name} image SBOM",
                f"Attest staged {name} image SBOM",
                f"Verify staged {name} image attestations",
                f"Scan staged {name} image",
            ]
        )
    for name in required:
        matches = [step for step in steps if step["name"] == name]
        _require(len(matches) == 1, "ambiguous build step")
        _expect(matches[0], "unsuccessful build step", status="completed", conclusion="success")


def _check_report(raw: bytes, ref: str) -> None:
    report = _expect(
        loads(raw),
        "attestation subject",
        artifact_uri=f"oci://{ref}",
        bundle_source=native.BUNDLE_SOURCE,
        passed=True,
        repo=REPOSITORY,
        signer_workflow=f"{REPOSITORY}/{WORKFLOW}",
        source_ref=REF,
    )
    for name, kind in PREDICATES.items():
        evidence = _expect(
            report[name], "predicate", name=name, predicate_type=kind, attestation_count=1
        )
        results = evidence["verification_result"]
        _require(isinstance(results, list) and len(results) == 1, "predicate results")
        statement = results[0]["verificationResult"]["statement"]
        _expect(statement, "statement type", predicateType=kind)
        digest = statement["redacted_statement_summary_sha256"]
        _require(bool(re.fullmatch("[0-9a-f]{64}", digest)), "statement digest")


def _check_artifact() -> None:
    endpoint = f"actions/artifacts/{ARTIFACT}"
    meta = _expect(
        loads(_api(endpoint)),
        "artifact metadata",
        id=ARTIFACT,
        name="docker-provenance-attestation-check-cd-staging",
        digest=ARCHIVE_DIGEST,
        expired=False,
        size_in_bytes=ARCHIVE_SIZE,
    )
    _expect(
        meta["workflow_run"],
        "artifact run",
        id=RUN,
        head_sha=SOURCE,
        head_branch="main",
        repository_id=REPOSITORY_ID,
        head_repository_id=REPOSITORY_ID,
    )
    data = _api(f"{endpoint}/zip")
    _require(len(data) == ARCHIVE_SIZE, "archive size")
    _require(f"sha256:{hashlib.sha256(data).hexdigest()}" == ARCHIVE_DIGEST, "archive digest")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        stems = {f"{name}-provenance-attestation-check": ref for name, ref in IMAGES.items()}
        names = sorted(f"{stem}.{ext}" for stem in stems for ext in ("json", "md"))
        _require(sorted(archive.namelist()) == names, "archive members")
        for stem, ref in stems.items():
            _check_report(archive.read(f"{stem}.json"), ref)


def _bundle(controller: str) -> str:
    _require(_command("git", "rev-parse", "HEAD") == f"{controller}\n".encode(), "checkout")
    _command("git", "merge-base", "--is-ancestor", SOURCE, controller)
    unchanged = [source for source in SOURCES if source not in CONTROLLER_FILES]
    _command("git", "diff", "--quiet", "--no-ext-diff", SOURCE, controller, "--", *unchanged)
    sums: dict[str, str] = {}
    for source in SOURCES:
        path = ROOT / source
        _require(path.resolve(strict=True) == path and path.is_file(), "bundle path")
        release_blob = _command("git", "cat-file", "blob", f"{SOURCE}:{source}")
        if source in CONTROLLER_FILES:
            mode, digest = CONTROLLER_FILES[source]
            entry = _command("git", "ls-tree", "-z", controller, "--", source)
            _require(
                re.fullmatch(
                    mode.encode()
                    + rb" blob [0-9a-f]{40}\t"
                    + re.escape(source.encode())
                    + rb"\x00",
                    entry,
                )
                is not None,
                "controller mode",
            )
            controller_blob = _command("git", "cat-file", "blob", f"{controller}:{source}")
            _require(
                hashlib.sha256(controller_blob).hexdigest() == digest
                and path.read_bytes() == controller_blob,
                "controller drift",
            )
        else:
            _require(path.read_bytes() == release_blob, "bundle drift")
        dest = RENAMES.get(source, source.removeprefix("deploy/"))
        # run_manual_staging.sh checks all 25 files already installed from SOURCE.
        # The two controller-only revisions stay on the runner and are never copied.
        sums[dest] = hashlib.sha256(release_blob).hexdigest()
    _require(len(sums) == 25, "bundle inventory")
    lines = "".join(f"{sums[name]}  {name}\n" for name in sorted(sums))
    return base64.b64encode(lines.encode("ascii")).decode("ascii")


def main(argv: list[str] | None = None) -> int:
    """Publish only the checked immutable pair and the installed-file checksum list."""
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--controller-sha", required=True)
    parser.add_argument("--source-run", required=True)
    parser.add_argument("--github-output", required=True)
    args = parser.parse_args(argv)
    try:
        controller = args.controller_sha
        _require(bool(re.fullmatch("[0-9a-f]{40}", controller)), "controller SHA")
        _require(args.source_run == str(RUN), "source selection")
        expected = {
            "GITHUB_REPOSITORY": REPOSITORY,
            "GITHUB_EVENT_NAME": "workflow_dispatch",
            "GITHUB_REF": REF,
            "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_SHA": controller,
            "GITHUB_OUTPUT": args.github_output,
        }
        _require(all(os.getenv(k) == v for k, v in expected.items()), "dispatch context")
        token = os.getenv("GH_TOKEN")
        _require(bool(token) and token == os.getenv("GITHUB_TOKEN"), "GitHub credentials")
        bundle = _bundle(controller)
        _check_build()
        _check_artifact()
        branch = _expect(
            loads(_api("branches/main")), "protected branch", name="main", protected=True
        )
        _expect(branch["commit"], "current main", sha=controller)
        output = Path(args.github_output)
        _require(output.is_absolute() and output.is_file() and not output.is_symlink(), "output")
        fd = os.open(output, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "a", encoding="ascii") as stream:
            entry = os.fstat(fd)
            _require(
                stat.S_ISREG(entry.st_mode) and entry.st_nlink == 1 and entry.st_size == 0,
                "output",
            )
            stream.write(
                f"backend_ref={IMAGES['backend']}\ncaddy_ref={IMAGES['caddy']}\n"
                f"bundle_sha256={bundle}\n"
            )
    except Rejected as exc:
        print(f"Staging verification failed: {exc}", file=sys.stderr)
        return 1
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        RecursionError,
        subprocess.SubprocessError,
        zipfile.BadZipFile,
    ):
        print("Staging verification failed: evidence unavailable or malformed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
