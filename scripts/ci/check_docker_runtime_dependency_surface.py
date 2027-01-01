#!/usr/bin/env python3
"""Check the production Docker image dependency surface.

RU: Проверяет, что production Docker image не содержит CI/dev tooling или
optional vector/ML packages.
EN: Verifies that the production Docker image excludes CI/dev tooling and
optional vector/ML packages.
"""

from __future__ import annotations

import argparse
from collections import Counter
import copy
import os
import time
import tempfile
import math
from contextlib import contextmanager
from typing import Iterator
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import re
import stat
import subprocess  # nosec B404 # B404: subprocess is required for bounded local Docker inspection; owned call sites individually reviewed (remove-by: 2027-01-31, ref: PR-docker-runtime-slimming)
import sys
from typing import Any, BinaryIO, Callable
import uuid

DOCKER_BINARY = shutil.which("docker")
DOCKER_TIMEOUT_SECONDS = 60
_CADDY_REMAINING: Callable[[float], float] | None = None
DEFAULT_BLOCKED_PREFIXES: tuple[str, ...] = (
    "bandit",
    "coverage",
    "cuda-",
    "diff-cover",
    "faker",
    "huggingface-hub",
    "hypothesis",
    "mypy",
    "nvidia-",
    "pgvector",
    "pip-audit",
    "pre-commit",
    "pytest",
    "pytest-",
    "ruff",
    "scikit-learn",
    "scipy",
    "sentence-transformers",
    "tokenizers",
    "torch",
    "transformers",
    "triton",
)


@dataclass(frozen=True)
class DependencySurfaceResult:
    """Normalized Docker runtime dependency-surface report."""

    image: str
    installed_count: int
    blocked: tuple[str, ...]
    passed: bool
    installed_debian_count: int = 0
    blocked_debian_packages: tuple[str, ...] = ()


def normalize_package_name(name: str) -> str:
    """Normalize package names to pip-comparison form."""

    return name.strip().lower().replace("_", "-")


def normalize_debian_package_name(name: str) -> str:
    """Normalize Debian package names and drop optional architecture qualifiers."""

    return normalize_package_name(name).split(":", 1)[0]


def parse_installed_packages(payload: str) -> tuple[str, ...]:
    """Parse the image-side JSON package inventory."""

    data = json.loads(payload)
    if not isinstance(data, list) or not all(isinstance(item, str) for item in data):
        raise ValueError("Image package inventory must be a JSON list of strings.")
    return tuple(sorted({normalize_package_name(item) for item in data}))


def parse_installed_debian_packages(payload: str) -> dict[str, str]:
    """Parse the image-side dpkg package inventory."""

    installed: dict[str, str] = {}
    for line in payload.splitlines():
        if not line.strip():
            continue
        try:
            status, name, version = line.split("\t", 2)
        except ValueError as exc:
            raise ValueError(
                "Debian package inventory must be '<status>\\t<name>\\t<version>' lines."
            ) from exc
        if not status.startswith("ii"):
            continue
        normalized = normalize_debian_package_name(name)
        if not normalized or not version.strip():
            raise ValueError("Debian package inventory contains an empty name or version.")
        installed[normalized] = version.strip()
    return dict(sorted(installed.items()))


def find_blocked_packages(
    installed_packages: tuple[str, ...], blocked_prefixes: tuple[str, ...]
) -> tuple[str, ...]:
    """Return installed packages matching blocked runtime prefixes."""

    normalized_prefixes = tuple(normalize_package_name(item) for item in blocked_prefixes)
    blocked = [package for package in installed_packages if package.startswith(normalized_prefixes)]
    return tuple(sorted(set(blocked)))


def find_blocked_debian_packages(
    installed_packages: dict[str, str],
    blocked_packages: tuple[str, ...],
    blocked_prefixes: tuple[str, ...] = (),
) -> tuple[str, ...]:
    """Return Debian packages that must not exist in the production image."""

    normalized_blocked = {normalize_debian_package_name(item) for item in blocked_packages}
    normalized_prefixes = tuple(
        normalize_debian_package_name(item) for item in blocked_prefixes if item.strip()
    )
    blocked = [
        f"{name}={version}"
        for name, version in installed_packages.items()
        if name in normalized_blocked
        or (normalized_prefixes and name.startswith(normalized_prefixes))
    ]
    return tuple(sorted(blocked))


def _run_docker(
    args: list[str], *, preserve_newlines: bool = False
) -> subprocess.CompletedProcess[str]:
    """Run Docker with a resolved binary path and fixed argv."""

    if DOCKER_BINARY is None:
        raise RuntimeError(
            "docker binary is not available on PATH; run this check in a Docker-enabled "
            "environment."
        )
    try:
        result = subprocess.run(  # nosec B603 # B603: resolved Docker for fixed run inventory or image inspect calls; 60-second timeout and no shell; timeout and failure controls reviewed (remove-by: 2027-01-31, ref: PR-docker-runtime-slimming)
            [DOCKER_BINARY, *args],
            check=True,
            capture_output=True,
            text=not preserve_newlines,
            timeout=(
                _CADDY_REMAINING(DOCKER_TIMEOUT_SECONDS)
                if _CADDY_REMAINING
                else DOCKER_TIMEOUT_SECONDS
            ),
        )
        if preserve_newlines:
            try:
                return subprocess.CompletedProcess(
                    result.args,
                    result.returncode,
                    stdout=result.stdout.decode("utf-8"),
                    stderr=result.stderr.decode("utf-8"),
                )
            except UnicodeDecodeError:
                failure = RuntimeError("Docker output is not valid UTF-8")
                for channel, output in (("stdout", result.stdout), ("stderr", result.stderr)):
                    failure.add_note(
                        "Docker "
                        + channel
                        + " bytes="
                        + str(len(output))
                        + " sha256="
                        + hashlib.sha256(output).hexdigest()
                    )
                raise failure from None
        return result
    except subprocess.TimeoutExpired as exc:
        if preserve_newlines:
            failure = RuntimeError(
                f"docker command timed out after {DOCKER_TIMEOUT_SECONDS}s: {' '.join(args)}"
            )
            for channel, output in (("stdout", exc.stdout), ("stderr", exc.stderr)):
                if isinstance(output, bytes):
                    failure.add_note(
                        "Docker "
                        + channel
                        + " bytes="
                        + str(len(output))
                        + " sha256="
                        + hashlib.sha256(output).hexdigest()
                    )
                else:
                    failure.add_note("Docker " + channel + " capture unavailable")
            raise failure from None
        raise RuntimeError(
            f"docker command timed out after {DOCKER_TIMEOUT_SECONDS}s: {' '.join(args)}"
        ) from exc
    except subprocess.CalledProcessError as exc:
        if preserve_newlines:
            failure = RuntimeError(
                f"docker command failed (returncode={exc.returncode}, args={' '.join(args)})"
            )
            for channel, output in (("stdout", exc.stdout), ("stderr", exc.stderr)):
                if isinstance(output, bytes):
                    failure.add_note(
                        "Docker "
                        + channel
                        + " bytes="
                        + str(len(output))
                        + " sha256="
                        + hashlib.sha256(output).hexdigest()
                    )
                else:
                    failure.add_note("Docker " + channel + " capture unavailable")
            raise failure from None
        stderr = (exc.stderr or "").strip()
        stderr_suffix = f", stderr={stderr}" if stderr else ""
        raise RuntimeError(
            "docker command failed "
            f"(returncode={exc.returncode}, args={' '.join(args)}{stderr_suffix})"
        ) from exc


def inspect_image_packages(image: str) -> tuple[str, ...]:
    """Inspect installed package names inside the target image."""

    snippet = (
        "import importlib.metadata as m, json; "
        "print(json.dumps(sorted(d.metadata['Name'] for d in m.distributions())))"
    )
    result = _run_docker(["run", "--rm", image, "python", "-c", snippet])
    return parse_installed_packages(result.stdout)


def inspect_image_debian_packages(image: str) -> dict[str, str]:
    """Inspect installed Debian package names and versions inside the target image."""

    snippet = "dpkg-query -W -f='${db:Status-Abbrev}\\t${Package}\\t${Version}\\n'"
    result = _run_docker(["run", "--rm", image, "sh", "-c", snippet])
    return parse_installed_debian_packages(result.stdout)


def build_result(
    image: str,
    blocked_prefixes: tuple[str, ...],
    blocked_debian_packages: tuple[str, ...] = (),
    blocked_debian_prefixes: tuple[str, ...] = (),
) -> DependencySurfaceResult:
    """Build the normalized dependency-surface result for an image."""

    installed = inspect_image_packages(image)
    blocked = find_blocked_packages(installed, blocked_prefixes)
    installed_debian = (
        inspect_image_debian_packages(image)
        if blocked_debian_packages or blocked_debian_prefixes
        else {}
    )
    blocked_debian = find_blocked_debian_packages(
        installed_debian,
        blocked_debian_packages,
        blocked_debian_prefixes,
    )
    return DependencySurfaceResult(
        image=image,
        installed_count=len(installed),
        blocked=blocked,
        passed=not blocked and not blocked_debian,
        installed_debian_count=len(installed_debian),
        blocked_debian_packages=blocked_debian,
    )


def _read_trivy_image_report(image: str, report_path: Path) -> dict[str, Any]:
    """Bind the native Trivy v2 image report to this local Docker image.

    This checks the finite image/report projection, not the entire Trivy schema
    or vulnerability semantics. Trivy owns scanning and JSON-to-SARIF conversion.
    """
    if report_path.is_symlink():
        raise ValueError("Trivy image report must not be a symlink.")
    metadata = report_path.stat()
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_size == 0:
        raise ValueError("Trivy image report must be a nonempty regular file.")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if (
        not isinstance(report, dict)
        or type(report.get("SchemaVersion")) is not int
        or report["SchemaVersion"] != 2
    ):
        raise ValueError("Expected a native Trivy schema version 2 report.")
    if report.get("ArtifactType") != "container_image" or report.get("ArtifactName") != image:
        raise ValueError("Trivy report does not describe the selected container image.")
    image_metadata = report.get("Metadata")
    if not isinstance(image_metadata, dict):
        raise ValueError("Trivy image metadata is missing.")
    image_id = _run_docker(["image", "inspect", "--format", "{{.Id}}", image]).stdout.strip()
    if not image_id.startswith("sha256:") or image_metadata.get("ImageID") != image_id:
        raise ValueError("Trivy report image ID differs from the inspected Docker image.")
    results = report.get("Results")
    if not isinstance(results, list) or not results:
        raise ValueError("Trivy image report has no package scan results.")
    has_os_result = False
    for result in results:
        if not isinstance(result, dict):
            raise ValueError("Trivy scan result must be an object.")
        if not all(
            isinstance(result.get(key), str) and result[key] for key in ("Target", "Class", "Type")
        ):
            raise ValueError("Trivy scan result identity is missing.")
        has_os_result = has_os_result or result["Class"] == "os-pkgs"
        if "Vulnerabilities" in result:
            findings = result["Vulnerabilities"]
            if not isinstance(findings, list) or not all(isinstance(v, dict) for v in findings):
                raise ValueError("Trivy vulnerability results must be an array of objects.")
    if not has_os_result:
        raise ValueError("Trivy production image report is missing its OS package scan.")

    return report


def validate_trivy_image_report(image: str, report_path: Path) -> None:
    """Validate the structural image projection only; retain the public None contract."""
    _read_trivy_image_report(image, report_path)


# Historical Go1.26.11 metadata: seed2.11.4 and selected2.11.9 before local v3 replacement.
# Actual baseline/incumbent raw bindings; final/offline/A-B proof remains separately required.
CADDY_XNET062_INCUMBENT_FILES = {
    "baseline-go.mod": "e85dc5d385d444fc90eb5a35ba42eb3fe404515c9a66fcdcea5aa3e61472a603",
    "baseline-go.sum": "912171681209ea4fcc6c3f2571307a16dfccb77ac88eb4ec6e1246329a1e23df",
    "baseline-modules.json": "940262f6c6411705a735cdd2a4fe07910a90d7963807152164a316a77c77fe32",
    "baseline-module-graph.txt": "3cbdbceb9b1e4b9d81b22583172692ff9090d386f6f67836e01324a3a6675cc8",
    "baseline-packages.json": "1a973a0b318f58e0a30c7c9aea831a7cd6794ee61fae489734cf5f42b6e69bab",
    "baseline-verify.txt": "b4537ed75f533f993f371954de47e42a793b8e5b0587577de7e27fb3e50696bd",
    "incumbent-go.mod": "4a11def21d6670163e30e911b160c48f1ad5af8eb946a4388b86d60c473f7bda",
    "incumbent-go.sum": "bc1def232f1f0a8d205b39c38fa9b0159d481c05f90933bc975659ec0c0317c8",
    "incumbent-modules.json": "350ebc67daf202a4f184a940a1459e7c02ef07a677048498d1d8905bb95f090d",
    "incumbent-module-graph.txt": (
        "a1631c64f483398286ca2eda8d9d36dc1889163e63df4572a8f153d1b68b0cd2"
    ),
    "incumbent-packages.json": "cc45b9153ba630ef3cb65da4419358bc0bcba666779714e57b6b49f4306a77db",
    "incumbent-verify.txt": "b4537ed75f533f993f371954de47e42a793b8e5b0587577de7e27fb3e50696bd",
}
CADDY_XNET062_METADATA_EPOCH = "caddy2.11.9-xnet062-metadata"
CADDY_XNET062_METADATA_SUCCESS = "observed_xnet062_metadata_only"
CADDY_COMPRESS_RECIPE_SHA256 = "6818105cae7a4f0bc883ecd6f41a7d2952e384e5060181d38ba19ddeaf28f1f2"  # pragma: allowlist secret - public Dockerfile digest
CADDY_COMPRESS_METADATA_EPOCH = "caddy2.11.9-compress1202-metadata"
CADDY_COMPRESS_METADATA_SUCCESS = "observed_compress1202_metadata_only"
CADDY_COMPRESS_LOCKS = {
    "final-go.mod": "2fe5b4ec98da3f364435b074d4a031c14848fa49e688b726ecc6a9fd1b09f70d",  # pragma: allowlist secret - verified public Go lock checksum
    "final-go.sum": "be8f44f7e591bcaa54412fe5f3061235596be2faf9bd3f5fdece0106fea45338",  # pragma: allowlist secret - verified public Go lock checksum
    "terminal-go.mod": "af366d9945fc033d0db042786a43cb41d264f766f169730faf088bcbb10b1cb2",  # pragma: allowlist secret - verified public Go lock checksum
    "terminal-go.sum": "5ae27e6dd16a06f51f10b330e05ac06cd1aff0dc2541c36427403ec6eea2bf0f",  # pragma: allowlist secret - verified public Go lock checksum
}

# Ordered Go 1.26.12 rehearsal, before the local go-jose replacement.
CADDY_XNET064_METADATA_EPOCH = "caddy2.11.9-xnet064-metadata"
CADDY_XNET064_METADATA_SUCCESS = "observed_xnet064_metadata_only"
CADDY_XNET064_LOCKS = {
    "final-go.mod": "3372f7c85eeed1d9c373085f3591fac26eebaab3697a7bdcef0efe5138842e12",  # pragma: allowlist secret - verified public Go lock checksum
    "final-go.sum": "be8f44f7e591bcaa54412fe5f3061235596be2faf9bd3f5fdece0106fea45338",  # pragma: allowlist secret - verified public Go lock checksum
    "terminal-go.mod": "e6bb5736796fee9db72cf1306e990744ea77ffad67e94d88b92a4333eeb8c071",  # pragma: allowlist secret - verified public Go lock checksum
    "terminal-go.sum": "5ae27e6dd16a06f51f10b330e05ac06cd1aff0dc2541c36427403ec6eea2bf0f",  # pragma: allowlist secret - verified public Go lock checksum
    "xnet064-go.mod": "1221f1483e28f8c70fe669641fe85187e610fa98b8254b7097d6a47e555366f7",  # pragma: allowlist secret - verified public Go lock checksum
    "xnet064-go.sum": "620c6071eb02ecd06b76314e608a46bf216b09f05c7ee5cef4b9527181e0708e",  # pragma: allowlist secret - verified public Go lock checksum
    "xnet064-postget-go.sum": "a879b6cb7b7953edd90c4a5de07019899be23a9a540121997e0d68ed5de8f172",  # pragma: allowlist secret - verified public Go lock checksum
}
CADDY_XNET064_TRANSITIONS = {
    "golang.org/x/crypto": ("v0.58.0", "v0.60.0"),
    "golang.org/x/mod": ("v0.41.0", "v0.42.0"),
    "golang.org/x/net": ("v0.62.0", "v0.64.0"),
    "golang.org/x/sync": ("v0.24.0", "v0.25.0"),
    "golang.org/x/sys": ("v0.49.0", "v0.50.0"),
    "golang.org/x/telemetry": (
        "v0.0.0-20260924152758-ed294f943157",
        "v0.0.0-20261009151841-97e8ea77aa2a",
    ),
    "golang.org/x/term": ("v0.47.0", "v0.48.0"),
    "golang.org/x/text": ("v0.43.0", "v0.44.0"),
    "golang.org/x/tools": ("v0.51.0", "v0.52.0"),
}
CADDY_XNET064_RECIPE_SHA256 = "d6d4403f1a74d06e46fb8f2e8f5001f9cd1cdfc391f6c88c2a6b54aa9e4fc4a8"  # pragma: allowlist secret - public Dockerfile digest

CADDY_XNET064_INCUMBENT_FILES = {
    "baseline-go.mod": "fc3fca1f28fc1d89be1172fa9d1bf879431778d35c01fd98a9d6c34a631625e9",  # pragma: allowlist secret - observed Caddy metadata checksum
    "baseline-go.sum": "912171681209ea4fcc6c3f2571307a16dfccb77ac88eb4ec6e1246329a1e23df",  # pragma: allowlist secret - observed Caddy metadata checksum
    "baseline-module-graph.txt": "840acf62f651b342939f312134bbb36a37cbe3406842776cb9b056a00515036c",  # pragma: allowlist secret - observed Caddy metadata checksum
    "baseline-modules.json": "c2fbeb5453dd1da453e00b876ab462dfd6a0089b336f3779e7e5956af4e63d6c",  # pragma: allowlist secret - observed Caddy metadata checksum
    "baseline-packages.json": "448fc229be325ed15c88be307df123ef88a15de89bc3a17e30b807e8ecb2415a",  # pragma: allowlist secret - observed Caddy metadata checksum
    "baseline-verify.txt": "b4537ed75f533f993f371954de47e42a793b8e5b0587577de7e27fb3e50696bd",  # pragma: allowlist secret - observed Caddy metadata checksum
    "incumbent-go.mod": "e01c2f452e3f7ac531c6aa4b53319fa3355292c78019c2cdc54bcad274f88c4c",  # pragma: allowlist secret - observed Caddy metadata checksum
    "incumbent-go.sum": "bc1def232f1f0a8d205b39c38fa9b0159d481c05f90933bc975659ec0c0317c8",  # pragma: allowlist secret - observed Caddy metadata checksum
    "incumbent-module-graph.txt": "9467664afbb589dece78b0a81d2d9d23221c161a9f4a10c8facf4d3d4205704a",  # pragma: allowlist secret - observed Caddy metadata checksum
    "incumbent-modules.json": "886921aa1a748754c8027dc8f88a9dbd71de85e40938d9745630c1f2f40cac20",  # pragma: allowlist secret - observed Caddy metadata checksum
    "incumbent-packages.json": "76f8ec0801156d4d9fd35e7493db5e7f64adc0a416437566e2b80b72b3ffac20",  # pragma: allowlist secret - observed Caddy metadata checksum
    "incumbent-verify.txt": "b4537ed75f533f993f371954de47e42a793b8e5b0587577de7e27fb3e50696bd",  # pragma: allowlist secret - observed Caddy metadata checksum
}
# Each profile includes its retained predecessors and requires independent native replay.
CADDY_XNET064_BEFORE_COMPRESS_SHA256 = "62e57761574f1753c07998afc57bdb49507fd6254dd15cdd1514f07d7c3b0629"  # pragma: allowlist secret - public metadata profile
CADDY_XNET064_BEFORE_GET_SHA256 = "e9b9a52bedaf2c3c08bb0bfe952ac3a3c11d29c2fbcea826b4871717e23dcfd9"  # pragma: allowlist secret - public metadata profile
CADDY_XNET064_PROFILE_SHA256 = "9e3bb960e93dc7e50673311201b40db63ce972d9f30d5e6f15376dd320fa0f02"  # pragma: allowlist secret - public metadata profile

# One authored action on the complete Go 1.26.12 x/net 0.64.0 predecessor.
CADDY_OTEL_METADATA_EPOCH = "caddy2.11.9-otel147-metadata"
CADDY_OTEL_METADATA_SUCCESS = "observed_otel147_metadata_only"
CADDY_OTEL_RECIPE_SHA256 = "54abb4fcbf07a9068099555969f5afc1fb0b6f2dcade7237b204e10a079e4ddc"  # pragma: allowlist secret - public Dockerfile digest
CADDY_OTEL_MODULES_SHA256 = "07fa418d59df8d7b6e2676cd88aa87f800d7af8c1fcacf7b3d3d3ecef440474f"  # pragma: allowlist secret - public Go inventory digest
CADDY_OTEL_LINKED_SHA256 = "fce5f78fb43a2fc2c3b331b7cdad577f0346c91d2159f8c29912ca7f0ec9e478"  # pragma: allowlist secret - public Go inventory digest
CADDY_OTEL_PATCHED_MOD_SHA256 = "70e3c61810f92ab892292b4e0383d5b88c44afc3a89e97ca9c335f0183be1f0c"  # pragma: allowlist secret - verified public Go lock checksum
CADDY_OTEL_PROFILE_SHA256 = "4229809a0b67c135f6d45c47dcef840347e2dc47d315174b30a375f0a5772e1b"  # pragma: allowlist secret - public metadata profile
_CADDY_REPLAY_MAX_BYTES = 64 * 1024**2
_CADDY_OTEL_MAX_BYTES = 16 * 1024**2
_CADDY_REPLAY_SUFFIXES = (
    "go.mod",
    "go.sum",
    "modules.json",
    "module-graph.txt",
    "packages.json",
    "verify.txt",
)
_CADDY_OTEL_MEMBERS = frozenset(
    prefix + suffix for prefix in ("otel-", "otel-offline-") for suffix in _CADDY_REPLAY_SUFFIXES
) | {"otel-postget-go.mod", "otel-postget-go.sum", "otel-delta.json"}
CADDY_OTEL_AUTHORED = (
    "go.opentelemetry.io/otel/sdk",
    "go.opentelemetry.io/otel/trace",
    "go.opentelemetry.io/otel/sdk/log",
)
CADDY_OTEL_ACTION = " ".join(path + "@v1.47.0" for path in CADDY_OTEL_AUTHORED)
CADDY_OTEL_LOCKS = {
    "otel-postget-go.sum": "bd086257a22d59454c82205069fb743f1713ba4b0c455c7e46e3894448342155",  # pragma: allowlist secret - verified public Go lock checksum
    "otel-go.mod": "0aff67de9b1165fbdc332aaa15ccd8776fee83b34b1c926a8eddb4a4feb550d4",  # pragma: allowlist secret - verified public Go lock checksum
    "otel-go.sum": "454e0275f0a0b1dd6e84ed95fffb1a698cb8bdc7f45e2589995422663a41e4e3",  # pragma: allowlist secret - verified public Go lock checksum
}
CADDY_OTEL_TRANSITIONS = {
    "go.opentelemetry.io/otel": ("v1.46.0", "v1.47.0"),
    "go.opentelemetry.io/otel/log": ("v0.22.0", "v1.47.0"),
    "go.opentelemetry.io/otel/metric": ("v1.46.0", "v1.47.0"),
    "go.opentelemetry.io/otel/metric/x": ("v0.68.0", "v0.69.0"),
    "go.opentelemetry.io/otel/sdk": ("v1.46.0", "v1.47.0"),
    "go.opentelemetry.io/otel/sdk/log": ("v0.22.0", "v1.47.0"),
    "go.opentelemetry.io/otel/sdk/metric": ("v1.46.0", "v1.47.0"),
    "go.opentelemetry.io/otel/trace": ("v1.46.0", "v1.47.0"),
}

_CADDY_STOCK_RECIPE = "5c3425b7d668dd4a768ddca65f4b483b97c3dfdf8735bfb2a0520b711e68540c"
_CADDY_MAINTAINED_RECIPE = "5925aea3c1420a977e58393647bcb49a1514c30ff53669f84e813da0c80f0ab6"  # pragma: allowlist secret - public Dockerfile digest
_CADDY_METADATA_NEVER_STARTED = "0001-01-01T00:00:00Z"


def _caddy_metadata_mounts_by_destination(mounts: Any) -> dict[str, dict[str, Any]]:
    """Index the owned Caddy mounts without changing any row or path."""
    if type(mounts) is not list:
        raise ValueError("Caddy metadata Mounts must be a list")
    by_destination: dict[str, dict[str, Any]] = {}
    for row in mounts:
        if type(row) is not dict:
            raise ValueError("Caddy metadata mount must be an object")
        destination = row.get("Destination")
        if (
            type(destination) is not str
            or not destination.startswith("/")
            or "\0" in destination
            or any(part in ("", ".", "..") for part in destination[1:].split("/"))
        ):
            raise ValueError("Caddy metadata mount destination must be a canonical absolute path")
        if destination in by_destination:
            raise ValueError("Caddy metadata mount destination is duplicated")
        by_destination[destination] = row
    return by_destination


def validate_caddy_metadata_custody(
    before: dict[str, Any], actual: dict[str, Any], *, started_id: str | None
) -> None:
    """Bind a Caddy compiler or resolver container to its owned prestart profile."""
    from scripts.ci.prometheus_source_image import exact_data

    container_id = before.get("Id")
    if not isinstance(container_id, str) or re.fullmatch(r"[0-9a-f]{64}", container_id) is None:
        raise ValueError("Caddy metadata custody requires a full container ID")
    if started_id is not None and started_id != container_id:
        raise ValueError("Caddy metadata start belongs to another container")
    for field in ("Id", "Name", "Image", "Config"):
        exact_data(actual[field], before[field])
    exact_data(
        _caddy_metadata_mounts_by_destination(actual.get("Mounts")),
        _caddy_metadata_mounts_by_destination(before.get("Mounts")),
    )
    original, state = before["State"], actual["State"]
    if (
        original.get("Status") != "created"
        or original.get("Running") is not False
        or original.get("StartedAt") != _CADDY_METADATA_NEVER_STARTED
    ):
        raise ValueError("Caddy metadata prestart state differs")
    started_at = state.get("StartedAt")
    started = (state.get("Status") == "running" and state.get("Running") is True) or (
        state.get("Status") == "exited" and state.get("Running") is False
    )
    if started:
        if (
            started_id is None
            or not isinstance(started_at, str)
            or re.fullmatch(
                r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,9})?Z",
                started_at,
            )
            is None
        ):
            raise ValueError("Caddy metadata actual start is unproved")
        try:
            parsed_start = datetime.fromisoformat(started_at)
        except ValueError as error:
            raise ValueError("Caddy metadata actual start is unproved") from error
        if parsed_start.year <= 1:
            raise ValueError("Caddy metadata actual start is unproved")
    elif (
        state.get("Status") != "created"
        or state.get("Running") is not False
        or started_at != _CADDY_METADATA_NEVER_STARTED
    ):
        raise ValueError("Caddy metadata current state differs")

    old_host, new_host = before["HostConfig"], actual["HostConfig"]
    if (
        started
        and old_host.get("OomKillDisable") is False
        and "OomKillDisable" in new_host
        and new_host["OomKillDisable"] is None
    ):
        new_host = {**new_host, "OomKillDisable": False}
    exact_data(new_host, old_host)


def caddy_metadata_requires_compress(recipe: str) -> bool:
    """Select the complete replay from the reviewed Dockerfile, never from the report."""
    if recipe in (
        CADDY_COMPRESS_RECIPE_SHA256,
        CADDY_XNET064_RECIPE_SHA256,
        CADDY_OTEL_RECIPE_SHA256,
    ):
        return True
    if recipe in (_CADDY_STOCK_RECIPE, _CADDY_MAINTAINED_RECIPE):
        return False
    raise ValueError("Caddy qualification identity or cleanup differs")


def _caddy_replay_phases(compress: bool, xnet064: bool, otel: bool) -> tuple[str, ...]:
    if otel and not xnet064:
        raise ValueError("Caddy OTel requires the xnet064 predecessor")
    if xnet064:
        if not compress:
            raise ValueError("Caddy xnet064 requires the compress predecessor")
        prior = ("incumbent", "final", "terminal", "xnet064")
        return (*prior, "otel") if otel else prior
    return ("incumbent", "final", "terminal") if compress else ("incumbent", "final")


def _validate_caddy_otel_inventory(modules: dict[str, dict[str, Any]], linked: set[str]) -> None:
    """Match the 598 selections and 160 command modules before and after the v3 patch."""
    from scripts.ci.prometheus_source_image import canonical_data

    root = "pulseplate.local/caddy-build"
    original = "github.com/go-jose/go-jose/v3"
    if (
        modules.get(root, {}).get("Main") is not True
        or root in linked
        or original not in linked
        or not linked <= modules.keys()
    ):
        raise ValueError("Caddy OTel command module ownership differs")
    # The local root has no Sum. The version-qualified go-jose replacement has
    # independent source and binary witnesses and cannot carry the upstream Sum.
    for names, expected in (
        (modules.keys() - {root, original}, CADDY_OTEL_MODULES_SHA256),
        (linked - {original}, CADDY_OTEL_LINKED_SHA256),
    ):
        rows = [
            [name, modules[name].get("Version"), modules[name].get("Sum")] for name in sorted(names)
        ]
        if hashlib.sha256(canonical_data(rows)).hexdigest() != expected:
            raise ValueError("Caddy OTel selected or linked module inventory differs")


def validate_caddy_xnet062_metadata(
    output: Path,
    *,
    deadline: float | None = None,
    compress: bool = False,
    xnet064: bool = False,
    otel: bool = False,
) -> dict[str, Any]:
    """Inspect one complete new-action replay; no build/profile adoption or native call."""
    from scripts.ci.prometheus_source_image import (
        _xnet062_member,
        decode_objects,
        decode_selected_modules,
    )

    if not stat.S_ISDIR(output.lstat().st_mode):
        raise ValueError("Caddy metadata output must be a real directory")
    suffixes = _CADDY_REPLAY_SUFFIXES
    raw: dict[str, bytes] = {}
    replay = _caddy_replay_phases(compress, xnet064, otel)
    for phase in ("baseline", *replay, *(name + "-offline" for name in replay)):
        for suffix in suffixes:
            name = phase + "-" + suffix
            path = output / name
            info = path.lstat()
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or not 0 < info.st_size <= 32 * 1024**2
            ):
                raise ValueError("Caddy metadata member type/size differs")
            data = _xnet062_member(output, name, deadline)
            if len(data) != info.st_size:
                raise ValueError("Caddy metadata member changed during read")
            raw[name] = data
    incumbent = CADDY_XNET064_INCUMBENT_FILES if xnet064 else CADDY_XNET062_INCUMBENT_FILES
    for name, digest in incumbent.items():
        if hashlib.sha256(raw[name]).hexdigest() != digest:
            raise ValueError("Caddy retained incumbent metadata differs: " + name)
    for phase in replay:
        for suffix in suffixes:
            if raw[phase + "-" + suffix] != raw[phase + "-offline-" + suffix]:
                raise ValueError("Caddy online/offline metadata differs")
    phases: dict[str, dict[str, Any]] = {}
    root = "github.com/caddyserver/caddy/v2"
    command = root + "/cmd/caddy"
    for phase in ("baseline", *replay):
        modules = decode_selected_modules(
            raw[phase + "-modules.json"], root_module="pulseplate.local/caddy-build"
        )
        if any("Replace" in row for row in modules.values()):
            raise ValueError("Caddy metadata replacement is unqualified")
        packages = decode_objects(raw[phase + "-packages.json"])
        indexed = {row.get("ImportPath"): row for row in packages}
        if (
            len(indexed) != len(packages)
            or any(not isinstance(name, str) or not name for name in indexed)
            or indexed.get(command, {}).get("Name") != "main"
            or any(
                row.get("Error") or row.get("DepsErrors") or row.get("Incomplete")
                for row in packages
            )
        ):
            raise ValueError("Caddy complete command metadata differs")
        for row in packages:
            mapping = row.get("ImportMap", {})
            if any(mapping.get(path, path) not in indexed for path in row.get("Imports", [])):
                raise ValueError("Caddy command import closure incomplete")
        graph = raw[phase + "-module-graph.txt"].splitlines()
        if (
            not graph
            or len(graph) != len(set(graph))
            or any(len(row.split()) != 2 for row in graph)
        ):
            raise ValueError("Caddy complete module edges malformed")
        expected_root = "v2.11.4" if phase == "baseline" else "v2.11.9"
        if modules.get(root, {}).get("Version") != expected_root:
            raise ValueError("Caddy original/incumbent root identity differs")
        phases[phase] = {"modules": modules, "packages": len(packages)}
    before, after = phases["incumbent"]["modules"], phases["final"]["modules"]
    target = "golang.org/x/net"
    if (
        before.get(target, {}).get("Version") != "v0.60.0"
        or after.get(target, {}).get("Version") != "v0.62.0"
    ):
        raise ValueError("Caddy xnet062 authored selection differs")
    if all(raw["incumbent-" + name] == raw["final-" + name] for name in ("go.mod", "go.sum")):
        raise ValueError("Caddy xnet062 lock delta is empty")
    delta = [
        {
            "path": path,
            "before": before.get(path),
            "after": after.get(path),
            "class": "I_R" if path == target else "C_R_candidate",
        }
        for path in sorted(set(before) | set(after))
        if before.get(path) != after.get(path)
    ]
    original = phases["baseline"]["modules"]
    historical = [
        {
            "path": path,
            "before": original.get(path),
            "after": before.get(path),
            "class": "historical_Caddy_intent" if path == root else "historical_Caddy_closure",
        }
        for path in sorted(set(original) | set(before))
        if original.get(path) != before.get(path)
    ]
    result: dict[str, Any] = {
        "epoch": CADDY_XNET062_METADATA_EPOCH,
        "phases": phases,
        "historical_caddy_delta": historical,
        "complete_delta": delta,
        "build_profile_admission": "HOLD pending actual closure/fullF and output-profile adoption",
    }

    if compress:
        module = "github.com/klauspost/compress"
        terminal = phases["terminal"]["modules"]
        if (
            after.get(module, {}).get("Version") != "v1.20.1"
            or terminal.get(module, {}).get("Version") != "v1.20.2"
            or terminal != {**after, module: terminal[module]}
        ):
            raise ValueError("Caddy terminal compress selection or closure differs")
        locks = CADDY_XNET064_LOCKS if xnet064 else CADDY_COMPRESS_LOCKS
        if xnet064:
            raw["xnet064-postget-go.sum"] = _xnet062_member(
                output, "xnet064-postget-go.sum", deadline
            )
            if _xnet062_member(output, "xnet064-postget-go.mod", deadline) != raw["xnet064-go.mod"]:
                raise ValueError("Caddy xnet064 post-get go.mod differs")
        if any(
            hashlib.sha256(raw[name]).hexdigest() != digest for name, digest in locks.items()
        ) or any(
            _xnet062_member(output, "terminal-postget-" + name, deadline) != raw["terminal-" + name]
            for name in ("go.mod", "go.sum")
        ):
            raise ValueError(
                "Caddy xnet064 lock transition differs"
                if xnet064
                else "Caddy terminal compress lock transition differs"
            )
        result["epoch"] = CADDY_COMPRESS_METADATA_EPOCH
        result["terminal_delta"] = [
            {"path": module, "before": after[module], "after": terminal[module], "class": "I_R"}
        ]
        if xnet064:
            selected = phases["xnet064"]["modules"]
            changed = {
                path
                for path in set(terminal) | set(selected)
                if terminal.get(path) != selected.get(path)
            }
            if changed != set(CADDY_XNET064_TRANSITIONS) or any(
                (terminal.get(path, {}).get("Version"), selected.get(path, {}).get("Version"))
                != versions
                for path, versions in CADDY_XNET064_TRANSITIONS.items()
            ):
                raise ValueError("Caddy xnet064 selection or closure differs")
            result["epoch"] = CADDY_XNET064_METADATA_EPOCH
            result["xnet064_delta"] = [
                {
                    "path": path,
                    "before": terminal[path],
                    "after": selected[path],
                    "class": "I_R" if path == target else "C_R_candidate",
                }
                for path in sorted(changed)
            ]
    if otel:
        raw["otel-postget-go.sum"] = _xnet062_member(output, "otel-postget-go.sum", deadline)
        if _xnet062_member(output, "otel-postget-go.mod", deadline) != raw["otel-go.mod"] or any(
            hashlib.sha256(raw[name]).hexdigest() != digest
            for name, digest in CADDY_OTEL_LOCKS.items()
        ):
            raise ValueError("Caddy OTel lock transition differs")
        previous = phases["xnet064"]["modules"]
        current = phases["otel"]["modules"]
        changed = {
            path for path in set(previous) | set(current) if previous.get(path) != current.get(path)
        }
        if changed != set(CADDY_OTEL_TRANSITIONS) or any(
            (previous.get(path, {}).get("Version"), current.get(path, {}).get("Version"))
            != versions
            for path, versions in CADDY_OTEL_TRANSITIONS.items()
        ):
            raise ValueError("Caddy OTel selection or closure differs")
        packages = decode_objects(raw["otel-packages.json"])
        linked: set[str] = set()
        for package in packages:
            if "Module" not in package:
                continue
            owner = package["Module"]
            module_name = owner.get("Path") if type(owner) is dict else None
            if (
                type(module_name) is not str
                or module_name not in current
                or "Replace" in owner
                or (owner.get("Version"), owner.get("Sum"))
                != (current[module_name].get("Version"), current[module_name].get("Sum"))
            ):
                raise ValueError("Caddy OTel command package module differs")
            linked.add(module_name)
        _validate_caddy_otel_inventory(current, linked)
        result["epoch"] = CADDY_OTEL_METADATA_EPOCH
        result["otel_delta"] = [
            {
                "path": path,
                "before": previous[path],
                "after": current[path],
                "class": "I_R" if path in CADDY_OTEL_AUTHORED else "C_R_candidate",
            }
            for path in sorted(changed)
        ]
    return result


# Historical anchor: metadata run 42614729223, artifact 13672158177.
# Historical Go1.26.11 DATA projection includes required future offline lock equality.
# Same profile algorithm; all39/native/offline/A-B observations remain required.
CADDY_XNET062_PROFILE_SHA256 = "3c20d7520c469a5f5d02fee4c12205a434e9e22088320791c45e95a4f5f50b74"


CADDY_COMPRESS_PROFILE_SHA256 = "e6d73103071fdd0588b591cd4ad19c86924f236c79e0b0491a450bf26af8cc22"  # pragma: allowlist secret - reviewed Caddy metadata profile


def _caddy_xnet062_profile(
    output: Path, inventory: list[dict[str, Any]], derivation: dict[str, Any], deadline: float
) -> str:
    from scripts.ci.prometheus_source_image import _xnet062_member, canonical_data, decode_objects

    digests = {row["path"]: row["sha256"] for row in inventory}

    def member(name: str) -> bytes:
        raw: bytes = _xnet062_member(output, name, deadline)
        if hashlib.sha256(raw).hexdigest() != digests[name]:
            raise ValueError("Caddy semantic input changed after inventory")
        return raw

    stable = {
        row["path"]: row["sha256"]
        for row in inventory
        if not row["path"].endswith(
            ("-modules.json", "-packages.json", "-delta.json", "-module-graph.txt")
        )
    }

    def facts(module: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in module.items() if k not in ("Dir", "GoMod")}

    phases = {}
    for phase, data in derivation["phases"].items():
        modules = {path: facts(module) for path, module in data["modules"].items()}
        packages = {}
        for row in decode_objects(member(phase + "-packages.json")):
            module = row.get("Module", {})
            packages[row["ImportPath"]] = [
                row["Name"],
                row.get("Standard", False),
                facts(module),
                sorted(row.get("Imports", [])),
                row.get("ImportMap", {}),
            ]
        edges = sorted(member(phase + "-module-graph.txt").decode().splitlines())
        phases[phase] = {"modules": modules, "edges": edges, "command_packages": packages}
    profile: dict[str, Any] = {
        "members": [row["path"] for row in inventory],
        "stable": stable,
        "phases": phases,
    }
    profile["transitions"] = {
        kind: [[row["path"], row["class"]] for row in derivation[kind]]
        for kind in ("complete_delta", "historical_caddy_delta")
    }
    if "terminal" in phases:
        transitions = ["complete_delta", "historical_caddy_delta", "terminal_delta"]
        if "xnet064" in phases:
            transitions.append("xnet064_delta")
        if "otel" in phases:
            transitions.append("otel_delta")
        for kind in transitions:
            if member(kind.replace("_", "-") + ".json") != canonical_data(derivation[kind]):
                raise ValueError("Caddy retained transition differs")

        # Check each full predecessor projection under the same observed compiler.
        predecessors = [("terminal", CADDY_XNET062_PROFILE_SHA256)]
        if "xnet064" in phases:
            predecessors = [
                ("terminal", CADDY_XNET064_BEFORE_COMPRESS_SHA256),
                ("xnet064", CADDY_XNET064_BEFORE_GET_SHA256),
            ]
        if "otel" in phases:
            predecessors.append(("otel", CADDY_XNET064_PROFILE_SHA256))
        for index, (phase, expected) in enumerate(predecessors):
            omitted = tuple(name + "-" for name, _ in predecessors[index:])
            prior = {
                "members": [name for name in profile["members"] if not name.startswith(omitted)],
                "stable": {k: v for k, v in stable.items() if not k.startswith(omitted)},
                "phases": {k: v for k, v in phases.items() if not (k + "-").startswith(omitted)},
                "transitions": profile["transitions"],
            }
            if hashlib.sha256(canonical_data(prior)).hexdigest() != expected:
                raise ValueError("Caddy historical selected-source profile differs")
            kind = phase + "_delta"
            profile["transitions"][kind] = [[row["path"], row["class"]] for row in derivation[kind]]
    if "otel" in phases:
        # The independently checked #2508 projection binds all 69 earlier members.
        # Bind only the additional 15 here, with the same semantic normalization.
        profile = {
            "predecessor": CADDY_XNET064_PROFILE_SHA256,
            "members": [name for name in profile["members"] if name.startswith("otel-")],
            "stable": {k: v for k, v in stable.items() if k.startswith("otel-")},
            "phases": {"otel": phases["otel"]},
            "transitions": {"otel_delta": profile["transitions"]["otel_delta"]},
        }
    return hashlib.sha256(canonical_data(profile)).hexdigest()


CADDY_ORIGINAL_BRANCH = "codex/dependency-alertmanager-remediation"
CADDY_TRANSITION_BRANCH = "codex/alertmanager-controller-transition"
CADDY_COPY_BRANCH = "codex/alertmanager-oras-copy-fix"
CADDY_COPY_BASE = "29c1eeaf2ab32d36abe00718e7fdd9e8db861dca"
CADDY_PR_NUMBERS: dict[str, int | None] = {
    "codex/cab07c-eslint-pages-features": 2484,
    CADDY_ORIGINAL_BRANCH: 2494,
    "codex/npm-braces-build-prerequisite": 2495,
    CADDY_TRANSITION_BRANCH: 2501,
    CADDY_COPY_BRANCH: None,
}
CADDY_REPOSITORY = "Katsiarynakavaleuskaya/PulsePlate"


_REPAIR_SHA = r"[0-9a-f]{40}"
_REPAIR_DIGEST = r"sha256:[0-9a-f]{64}"
_REPAIR_ID = r"[1-9][0-9]{0,18}"
_REPAIR_UTC = r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z"
_REPAIR_WINDOW = timedelta(days=1)
_REPAIR_CADDY_WORKFLOW = 196310935
_REPAIR_ARCHIVE_MAX = 256 * 1024**2


_PUBLISHER_REPAIR_CONTROLS = frozenset(
    {
        ".github/workflows/ci.yml",
        ".github/workflows/cd.yml",
        "scripts/ci/check_docker_runtime_dependency_surface.py",
        "scripts/ci/fetch_docker_source_artifacts.py",
    }
)
_PUBLISHER_REPAIR_FILES = _PUBLISHER_REPAIR_CONTROLS | {
    ".github/workflows/frontend-ci.yml",
    ".secrets.baseline",
    "AGENTS.md",
    "scripts/AGENTS.md",
    "scripts/deploy.sh",
    "scripts/deploy_production.sh",
    "docs/security/CVE-2026-84445-alertmanager.md",
    "docs/roadmap/BACKLOG_LEDGER.md",
    "tests/test_caddy_deploy_provenance.py",
    "tests/test_ci_workflow_pr_size_governance_contract.py",
    "tests/test_cd_workflow_production_deploy_gate.py",
    "tests/test_deploy_contract_scripts.py",
    "tests/test_docker_runtime_dependency_surface.py",
    "tests/test_docker_workflow_build_path_contract.py",
}


# Public repository objects from the designated Prometheus repair and reviewed G3 implementation.
_PROM_REPAIR_BRANCH = "codex/prometheus-published-reader-repair"
_PROM_REPAIR_BASE = "563dc8689f4d5cef73f769addf56ba9fb00558a2"  # pragma: allowlist secret - reviewed public Git object ID
_PROM_REPAIR_HOOK = "3e498c215f546387860d85323a3da21bc84b24a5"  # pragma: allowlist secret - reviewed public Git object ID
_PROM_REPAIR_SOURCE = "ab43f352eb1206b091f01f03338bb83a222027d5"  # pragma: allowlist secret - reviewed public Git object ID
_PROM_SOURCE = "scripts/ci/prometheus_source_image.py"
_PROM_TEST = "tests/test_prometheus_source_image.py"
_PROM_REPAIR_SOURCE_BLOBS = {
    _PROM_SOURCE: "25198549a3e142d1271da8fdbe59afefb32949fc",  # pragma: allowlist secret - reviewed public Git object ID
    _PROM_TEST: "30fb44cead52a17a5443aefde48bb722c9327ad0",  # pragma: allowlist secret - reviewed public Git object ID
}
_PROM_HARNESS = "tests/test_notify_premium_alias_checkpoint_failure.py"
# The published first K/W pair is the only boundary that advances the accepted harness.
_PROM_FIRST_CONTROLLER = "4d19165b65a3afa3836c5421c52f81d9526d53cd"  # pragma: allowlist secret - reviewed public Git object ID
_PROM_FIRST_CALLERS = "60af5b11dcc4657513a68c1cae311d29d9ddce5c"  # pragma: allowlist secret - reviewed public Git object ID
_PROM_FIRST_HARNESS = "a27163601493acec88d8558e9b7a4a65f44b35e2"  # pragma: allowlist secret - reviewed public Git object ID
_PROM_REPAIR_CALLER_BLOBS = {
    ".github/workflows/ci.yml": "64be9916d8a9a1ecf168183df2620861dcafb1bb",  # pragma: allowlist secret - reviewed public Git object ID
    ".github/workflows/cd.yml": "0cc4aa075fac10c430cb477c7240a9f3227d09ef",  # pragma: allowlist secret - reviewed public Git object ID
    _PROM_HARNESS: "d48f002ee444226ea005ac90bee7d10ce7eef4c6",  # pragma: allowlist secret - reviewed public Git object ID
}
_PROM_REPAIR_WRAPPERS = (
    "scripts/deploy.sh",
    "scripts/deploy_production.sh",
    "scripts/QUICK_FIX_PRODUCTION.sh",
)
_PROM_NIGHTLY = ".github/workflows/nightly-tests.yml"
# The repair's mutable implementations and their scoped regression suites, in stable order.
_PROM_REPAIR_CORRECTION_PATHS = (
    "scripts/ci/check_docker_runtime_dependency_surface.py",
    "scripts/ci/fetch_docker_source_artifacts.py",
    "tests/test_docker_runtime_dependency_surface.py",
    "tests/test_docker_workflow_build_path_contract.py",
    "tests/test_caddy_deploy_provenance.py",
    "tests/test_deploy_contract_scripts.py",
)
_PROM_REPAIR_PATHS = frozenset(
    {
        *_PROM_REPAIR_SOURCE_BLOBS,
        *_PROM_REPAIR_CALLER_BLOBS,
        *_PROM_REPAIR_WRAPPERS,
        _PROM_NIGHTLY,
        ".secrets.baseline",
        *_PROM_REPAIR_CORRECTION_PATHS,
        "scripts/AGENTS.md",
        "docs/roadmap/BACKLOG_LEDGER.md",
    }
)
_PublisherEntry = tuple[str, str]
_PublisherDelta = dict[str, tuple[_PublisherEntry | None, _PublisherEntry | None]]


def require_publisher_repair_paths(changed: set[str]) -> None:
    from scripts.ci.prometheus_source_image import require

    require(
        bool(changed & _PUBLISHER_REPAIR_CONTROLS) and changed <= _PUBLISHER_REPAIR_FILES,
        "publisher_repair_complete_maintenance_delta",
    )


def _publisher_git_blob(read: Callable[[str], Any], oid: str) -> bytes:
    """Authenticate bounded regular source bytes against the already-bound Git blob OID."""
    import base64
    from scripts.ci.prometheus_source_image import require

    blob = read("/git/blobs/" + oid)
    require(
        blob["sha"] == oid
        and blob["encoding"] == "base64"
        and type(blob["size"]) is int
        and 0 < blob["size"] <= 1024**2,
        "publisher_repair_baseline_blob",
    )
    raw = base64.b64decode(blob["content"].replace("\n", ""), validate=True)
    require(
        len(raw) == blob["size"]
        and hashlib.sha1(
            b"blob " + str(len(raw)).encode() + b"\0" + raw, usedforsecurity=False
        ).hexdigest()
        == oid,
        "publisher_repair_baseline_blob",
    )
    return raw


def _publisher_baseline_projection(read: Callable[[str], Any], oid: str) -> bytes:
    """Preserve all finding fields and configuration except generated time and line position."""
    from scripts.ci.prometheus_source_image import native_baseline_projection

    projection: object = native_baseline_projection(_publisher_git_blob(read, oid))
    if not isinstance(projection, bytes):
        raise ValueError("publisher_repair_baseline_schema")
    return projection


def _publisher_baseline_change(
    read: Callable[[str], Any], changed: dict[str, tuple[str, str]]
) -> None:
    """Only the two retired public helper-pin rows may disappear when the native hook trims them."""
    from scripts.ci.prometheus_source_image import canonical_data, one_object, require

    prior, current = (
        _publisher_baseline_projection(read, oid) for oid in changed[".secrets.baseline"]
    )
    if prior == current:
        return
    helper = "scripts/ci/fetch_docker_source_artifacts.py"
    wrappers = ("scripts/deploy.sh", "scripts/deploy_production.sh")
    diagnostic = "publisher_repair_baseline_finding_or_policy_changed"
    require(all(path in changed for path in (helper, *wrappers)), diagnostic)
    old_digest, new_digest = (
        hashlib.sha256(_publisher_git_blob(read, oid)).hexdigest() for oid in changed[helper]
    )
    require(old_digest != new_digest, diagnostic)
    original = one_object(prior)
    old_pin = f'ALERTMANAGER_CONTRACT_HELPER_SHA256="{old_digest}"'.encode()
    new_pin = (
        f'ALERTMANAGER_CONTRACT_HELPER_SHA256="{new_digest}"'
        "  # pragma: allowlist secret - public AM helper SHA-256"
    ).encode()
    fingerprint = hashlib.sha1(old_digest.encode("ascii"), usedforsecurity=False).hexdigest()
    for path in wrappers:
        old_wrapper, new_wrapper = (_publisher_git_blob(read, oid) for oid in changed[path])
        require(
            old_wrapper.splitlines().count(old_pin) == 1
            and old_wrapper.count(old_digest.encode()) == 1
            and old_wrapper.replace(old_pin, new_pin, 1) == new_wrapper,
            diagnostic,
        )
        expected = {
            "filename": path,
            "type": "Hex High Entropy String",
            "hashed_secret": fingerprint,
            "is_verified": False,
        }
        rows = original["results"].get(path)
        require(type(rows) is list, diagnostic)
        matching = [
            i for i, row in enumerate(rows) if canonical_data(row) == canonical_data(expected)
        ]
        require(len(matching) == 1, diagnostic)
        del rows[matching[0]]
    require(canonical_data(original) == current, diagnostic)


def _publisher_tree_delta(
    read: Callable[[str], Any], base: str, controller: str, allowed: frozenset[str] | set[str]
) -> _PublisherDelta:
    """Walk both complete trees, rejecting every unlisted or nonregular changed leaf."""
    from scripts.ci.prometheus_source_image import require

    def root(revision: str) -> str:
        commit = read("/git/commits/" + revision)
        oid = commit["tree"]["sha"]
        require(
            commit["sha"] == revision
            and isinstance(oid, str)
            and re.fullmatch(_REPAIR_SHA, oid) is not None,
            "publisher_repair_commit_tree",
        )
        return str(oid)

    def entries(oid: str | None) -> dict[str, tuple[str, str]]:
        if oid is None:
            return {}
        tree = read("/git/trees/" + oid)
        require(
            tree["sha"] == oid
            and tree["truncated"] is False
            and type(tree["tree"]) is list
            and len(tree["tree"]) <= 25000,
            "publisher_repair_complete_directory",
        )
        rows: dict[str, tuple[str, str]] = {}
        kinds = {
            "040000": "tree",
            "100644": "blob",
            "100755": "blob",
            "120000": "blob",
            "160000": "commit",
        }
        for row in tree["tree"]:
            name, mode, sha = row["path"], row["mode"], row["sha"]
            require(
                isinstance(name, str)
                and name not in ("", ".", "..")
                and "/" not in name
                and "\\" not in name
                and "\x00" not in name
                and name not in rows
                and mode in kinds
                and row["type"] == kinds[mode]
                and isinstance(sha, str)
                and re.fullmatch(_REPAIR_SHA, sha) is not None,
                "publisher_repair_tree_entry",
            )
            rows[name] = (mode, sha)
        return rows

    pending: list[tuple[str, str | None, str | None]] = [("", root(base), root(controller))]
    delta: _PublisherDelta = {}
    structural: set[str] = set()
    while pending:
        parent, before, after = pending.pop()
        if before == after:
            continue
        left, right = entries(before), entries(after)
        for name in left.keys() | right.keys():
            old, new = left.get(name), right.get(name)
            if old == new:
                continue
            path = parent + name
            modes = {row[0] for row in (old, new) if row is not None}
            if modes == {"040000"} and any(p.startswith(path + "/") for p in allowed):
                structural.add(path + "/")
                pending.append((path + "/", old[1] if old else None, new[1] if new else None))
                continue
            require(
                path in allowed and len(modes) == 1 and modes <= {"100644", "100755"},
                "publisher_repair_complete_maintenance_delta",
            )
            if path == ".secrets.baseline":
                require(
                    old is not None and new is not None and modes == {"100644"},
                    "publisher_repair_existing_regular_baseline",
                )
            delta[path] = (old, new)
    require(
        all(any(path.startswith(directory) for path in delta) for directory in structural),
        "publisher_repair_empty_directory_delta",
    )
    return delta


def _prometheus_repair_parent(read: Callable[[str], Any], revision: str) -> str:
    from scripts.ci.prometheus_source_image import require

    node = read("/git/commits/" + revision)
    parents = node["parents"]
    require(
        node["sha"] == revision
        and type(parents) is list
        and len(parents) == 1
        and re.fullmatch(_REPAIR_SHA, parents[0]["sha"]) is not None,
        "publisher_prometheus_direct_parent",
    )
    return str(parents[0]["sha"])


def _prometheus_test_control_source(
    read: Callable[[str], Any], blobs: dict[str, tuple[str, str]]
) -> bytes:
    """Bind CI's annotated YAML alias and the sole public Git prefetch substitution in Nightly."""
    from scripts.ci.prometheus_source_image import require, verify_prometheus_nightly_operand

    diagnostic = "publisher_prometheus_baseline_alias"
    before, after = (_publisher_git_blob(read, oid) for oid in blobs[".github/workflows/ci.yml"])
    alias = b"          CONTROLLER_SHA: *prometheus_test_revision"
    marker = b"# pragma: allowlist secret - public trusted control commit"
    anchor = (
        rb"^          ref: &prometheus_test_revision ([0-9a-f]{40}) " + re.escape(marker) + b"$"
    )
    old_refs = re.findall(anchor, before, re.MULTILINE)
    require(
        len(old_refs) == 1
        and old_refs[0] != _PROM_REPAIR_SOURCE.encode("ascii")
        and re.findall(anchor, after, re.MULTILINE) == [_PROM_REPAIR_SOURCE.encode("ascii")]
        and before.splitlines().count(alias) == 1
        and after.splitlines().count(alias + b"  " + marker) == 1,
        diagnostic,
    )
    old: bytes = old_refs[0]
    prior, current = (_publisher_git_blob(read, oid) for oid in blobs[_PROM_NIGHTLY])
    verify_prometheus_nightly_operand(prior, current, old.decode("ascii"), _PROM_REPAIR_SOURCE)
    return old


def _prometheus_retired_alias_baseline(original: bytes, old_ref: bytes) -> bytes:
    """Remove exactly the unverified fingerprint of the independently selected old CI operand."""
    from scripts.ci.prometheus_source_image import canonical_data, one_object, require

    diagnostic = "publisher_prometheus_baseline_alias"
    filename = ".github/workflows/ci.yml"
    data = one_object(original)
    rows = data["results"].get(filename)
    fingerprint = hashlib.sha1(old_ref, usedforsecurity=False).hexdigest()
    expected = canonical_data(
        {
            "filename": filename,
            "type": "Hex High Entropy String",
            "hashed_secret": fingerprint,
            "is_verified": False,
        }
    )
    require(type(rows) is list, diagnostic)
    matching = [i for i, row in enumerate(rows) if canonical_data(row) == expected]
    require(len(matching) == 1, diagnostic)
    del rows[matching[0]]
    normalized: bytes = canonical_data(data)
    return normalized


def _prometheus_repair_material(
    read: Callable[[str], Any],
    base: str,
    controller: str,
    callers: str,
    pr: dict[str, Any],
    ancestors: set[str],
) -> None:
    """Bind this one Git transition; the independent native dispatch still decides authority."""
    from functools import cache
    from scripts.ci.prometheus_source_image import require

    h, p = _PROM_REPAIR_HOOK, _PROM_REPAIR_SOURCE
    require(
        base == _PROM_REPAIR_BASE
        and _prometheus_repair_parent(read, h) == base
        and _prometheus_repair_parent(read, p) == h,
        "publisher_prometheus_designated_topology",
    )
    hook = _publisher_tree_delta(read, base, h, {".secrets.baseline"})
    require(set(hook) == {".secrets.baseline"}, "publisher_prometheus_hook_delta")
    pair = _publisher_tree_delta(read, h, p, set(_PROM_REPAIR_SOURCE_BLOBS))
    require(
        set(pair) == set(_PROM_REPAIR_SOURCE_BLOBS)
        and all(
            old and old[0] == "100644" and new == ("100644", _PROM_REPAIR_SOURCE_BLOBS[path])
            for path, (old, new) in pair.items()
        ),
        "publisher_prometheus_designated_source",
    )

    material = _publisher_tree_delta(read, base, controller, _PROM_REPAIR_PATHS)
    require(set(material) == _PROM_REPAIR_PATHS, "publisher_prometheus_exact_material")
    blobs: dict[str, tuple[str, str]] = {}
    for path, (old, new) in material.items():
        mode = "100755" if path in _PROM_REPAIR_WRAPPERS else "100644"
        if old is None or new is None or old[0] != mode or new[0] != mode:
            raise ValueError("publisher_prometheus_existing_regular_material")
        blobs[path] = (old[1], new[1])
    expected_blobs = {**_PROM_REPAIR_SOURCE_BLOBS, **_PROM_REPAIR_CALLER_BLOBS}
    if (controller, callers) == (_PROM_FIRST_CONTROLLER, _PROM_FIRST_CALLERS):
        expected_blobs[_PROM_HARNESS] = _PROM_FIRST_HARNESS
    for path, expected in expected_blobs.items():
        require(blobs[path][1] == expected, "publisher_prometheus_exact_source_or_caller")

    # Replay the independently bounded linear commit inventory in publication order.
    edges = []
    current = controller
    while current != p:
        require(current in ancestors and current != h, "publisher_prometheus_source_ancestry")
        ancestors.remove(current)
        parent = _prometheus_repair_parent(read, current)
        edges.append((parent, current))
        current = parent
    require(ancestors == {h, p}, "publisher_prometheus_source_ancestry")

    @cache
    def projection(oid: str) -> bytes:
        return _publisher_baseline_projection(read, oid)

    baseline_path = ".secrets.baseline"
    original = projection(blobs[baseline_path][0])
    old_ref = _prometheus_test_control_source(read, blobs)
    retired = _prometheus_retired_alias_baseline(original, old_ref)
    hook_leaf = hook[baseline_path][1]
    if hook_leaf is None or projection(hook_leaf[1]) != original:
        raise ValueError("publisher_prometheus_hook_delta")
    require(
        projection(blobs[baseline_path][1]) == retired, "publisher_prometheus_baseline_findings"
    )

    def baseline(before: str, after: str) -> None:
        old, new = projection(before), projection(after)
        require(
            (old == original and new in (original, retired)) or (old == retired and new == retired),
            "publisher_prometheus_baseline_findings",
        )

    _prometheus_repair_edges(read, base, blobs, hook_leaf[1], reversed(edges), baseline)

    caller_paths = {".github/workflows/ci.yml", ".github/workflows/cd.yml"}
    require(
        _prometheus_repair_parent(read, callers) == controller
        and set(_publisher_tree_delta(read, controller, callers, caller_paths)) == caller_paths,
        "publisher_prometheus_direct_callers",
    )
    final = pr["head"]["sha"]
    if final != callers:
        mapping = f"docs/review/PR_{pr['number']}_FIXED_MAPPING.md"
        require(
            _prometheus_repair_parent(read, final) == callers
            and set(_publisher_tree_delta(read, callers, final, {mapping})) == {mapping},
            "publisher_prometheus_mapping_only",
        )


def _prometheus_repair_edges(
    read: Callable[[str], Any],
    base: str,
    blobs: dict[str, tuple[str, str]],
    hook_blob: str,
    edges: Iterator[tuple[str, str]],
    baseline: Callable[[str, str], None],
) -> None:
    """Keep review corrections inside the admitted history; former caller pins grant no authority."""
    from functools import cache
    from scripts.ci.prometheus_source_image import require

    callers = {".github/workflows/ci.yml", ".github/workflows/cd.yml"}
    expected_harness = _PROM_FIRST_HARNESS
    am = "scripts/ci/fetch_docker_source_artifacts.py"
    allowed = _PROM_REPAIR_PATHS - _PROM_REPAIR_SOURCE_BLOBS.keys()
    current = {path: before for path, (before, _) in blobs.items()}
    current.update(_PROM_REPAIR_SOURCE_BLOBS)
    current[".secrets.baseline"] = hook_blob
    seen = {path: {oid} for path, oid in current.items()}

    @cache
    def digest(oid: str) -> bytes:
        return hashlib.sha256(_publisher_git_blob(read, oid)).hexdigest().encode()

    @cache
    def wrapper_bytes(wrapper: str, am_blob: str) -> bytes:
        raw = _publisher_git_blob(read, blobs[wrapper][0])
        pins = [("PROMETHEUS", _PROM_SOURCE, blobs[_PROM_SOURCE][1])]
        if wrapper != "scripts/QUICK_FIX_PRODUCTION.sh":
            pins.append(("ALERTMANAGER", am, am_blob))
        for key, path, selected in pins:
            prefix = key.encode() + b'_CONTRACT_HELPER_SHA256="'
            before = prefix + digest(blobs[path][0]) + b'"'
            require(raw.count(before) == 1, "publisher_prometheus_wrapper_pin")
            raw = raw.replace(before, prefix + digest(selected) + b'"', 1)
        return raw

    def correction_blobs() -> tuple[str, ...]:
        return tuple(current[path] for path in _PROM_REPAIR_CORRECTION_PATHS)

    pending_restore = False
    prior_correction_blobs: tuple[str, ...] | None = None
    for parent, revision in edges:
        delta = _publisher_tree_delta(read, parent, revision, allowed)
        require(bool(delta), "publisher_prometheus_empty_edge")
        for path, (old, new) in delta.items():
            mode = "100755" if path in _PROM_REPAIR_WRAPPERS else "100644"
            if old != (mode, current[path]) or new is None or new[0] != mode:
                raise ValueError("publisher_prometheus_existing_regular_material")
            oid = new[1]
            if path == ".secrets.baseline":
                baseline(current[path], oid)
            elif path not in callers:
                require(oid not in seen[path], "publisher_prometheus_transient_material")
                seen[path].add(oid)
            if path == _PROM_NIGHTLY:
                require(oid == blobs[path][1], "publisher_prometheus_nightly_operand")
            if path == _PROM_HARNESS:
                require(
                    oid == expected_harness,
                    "publisher_prometheus_exact_source_or_caller",
                )
            current[path] = oid

        # An activated wrapper must match this revision's actual AM and designated Prom bytes.
        if delta.keys() & {*_PROM_REPAIR_WRAPPERS, am}:
            for wrapper in _PROM_REPAIR_WRAPPERS:
                if current[wrapper] != blobs[wrapper][0]:
                    require(
                        _publisher_git_blob(read, current[wrapper])
                        == wrapper_bytes(wrapper, current[am]),
                        "publisher_prometheus_wrapper_pin",
                    )

        touched = delta.keys() & callers
        if not touched:
            continue
        frozen = all(current[path] == _PROM_REPAIR_CALLER_BLOBS[path] for path in touched)
        if pending_restore:
            require(touched == callers and frozen, "publisher_prometheus_coordinated_restore")
            pending_restore = False
        elif not frozen:
            # Only a direct two-caller W1 on the reviewed K1 may introduce a prior pin.
            require(
                set(delta) == callers
                and all(
                    delta[path][0] == ("100644", _PROM_REPAIR_CALLER_BLOBS[path])
                    for path in callers
                )
                and current[_PROM_HARNESS] == expected_harness
                and all(current[path] != blobs[path][0] for path in _PROM_REPAIR_WRAPPERS)
                and correction_blobs() != prior_correction_blobs,
                "publisher_prometheus_prior_caller_edge",
            )
            _publisher_git_inputs(read, base, parent, revision)
            if (parent, revision) == (_PROM_FIRST_CONTROLLER, _PROM_FIRST_CALLERS):
                expected_harness = _PROM_REPAIR_CALLER_BLOBS[_PROM_HARNESS]
            pending_restore = True
            prior_correction_blobs = correction_blobs()
    require(
        not pending_restore and correction_blobs() != prior_correction_blobs,
        "publisher_prometheus_distinct_correction",
    )
    require(
        all(current[path] == endpoint for path, (_, endpoint) in blobs.items()),
        "publisher_prometheus_exact_material",
    )


_STABILIZATION_PR = 2513
_STABILIZATION_BRANCH = "codex/stabilize-main-docker-proxy-20261204"
_STABILIZATION_BASE = (
    "828b282673a6ecb12c64c7bbc02881f38c8d7453"  # pragma: allowlist secret - public Git object
)
_STABILIZATION_PREDECESSOR = "9b0a3e9d1354b78f177e50d182f40153cd00612d"  # pragma: allowlist secret - previously reviewed public callers
_STABILIZATION_TECHNICAL = "e6520acc653d933c30756b7e59565fa60f3cf442"  # pragma: allowlist secret
_STABILIZATION_SOURCE_DIGEST = "96d6b2b4fb746f6c19b6b3f8cbba6a662246eb1b274a4ff3677f626978859945"  # pragma: allowlist secret - reviewed Git blob inventory
_STABILIZATION_BASELINE = "23b766192d96ea4402f5852fd4689c4251d13f0e"  # pragma: allowlist secret - reviewed generated Git blob
_STABILIZATION_CHECKER = "scripts/ci/check_docker_runtime_dependency_surface.py"
_STABILIZATION_CHECKPOINT_P0 = (
    "5fc718106f31d01b4e38eab78618e44d9eabc1b3"  # pragma: allowlist secret - published source
)
_STABILIZATION_CHECKPOINT_P2 = "45b55e4a88506a945b50399f9f6e1494ec4c2df4"  # pragma: allowlist secret - fill from the actual selected source
_STABILIZATION_CHECKPOINT_BLOBS = {
    "docs/security/MAIN_RECOVERY_1_CONTAINER_PUBLICATION.md": "21d05213a5323aef8dcb3046476ce7c6a12df4b2",  # pragma: allowlist secret - reviewed public Git blob
    "scripts/AGENTS.md": "aea750b8764d7ceafe36b60e90dfd2c1d4a9217d",  # pragma: allowlist secret - reviewed public Git blob
    "tests/test_prometheus_source_image.py": "b3086629c94689b295ab2170c792ddfef5709606",  # pragma: allowlist secret - reviewed public Git blob
}
_STABILIZATION_NPM_OWNER = "docs/security/PR_2513_NPM_TRIVY_REMEDIATION.md"
_STABILIZATION_CALLERS = frozenset({".github/workflows/ci.yml", ".github/workflows/cd.yml"})
_STABILIZATION_SOURCES = frozenset(
    {
        *_STABILIZATION_CALLERS,
        _PROM_NIGHTLY,
        _STABILIZATION_NPM_OWNER,
        ".dockerignore",
        ".github/workflows/build.yml",
        "AGENTS.md",
        "Dockerfile",
        "RUNBOOK_AGENT.md",
        "docs/orchestration/PR_ORCHESTRATION_CONTRACT_MATRIX.md",
        "docs/roadmap/BACKLOG_LEDGER.md",
        "deploy/prometheus/image-manifest.json",
        "docs/security/MAIN_RECOVERY_1_CONTAINER_PUBLICATION.md",
        "docs/security/CVE-2026-sqlite-runtime-removal.md",
        "frontend/package-lock.json",
        "frontend/package.json",
        "scripts/ci/check_jwt_fastlane_unblock.py",
        "scripts/ci/check_pr_merge_readiness.py",
        "scripts/ci/check_private_python_proxy_health.py",
        "scripts/ci/docker_source_artifacts.json",
        "scripts/ci/fetch_docker_source_artifacts.py",
        "scripts/deploy.sh",
        "scripts/deploy_production.sh",
        "scripts/orchestration/pr_review_evidence.py",
        "scripts/orchestration/review_mapping_artifact.py",
        "scripts/playwright_mcp.py",
        "scripts/ci/prometheus_source_image.py",
        "scripts/QUICK_FIX_PRODUCTION.sh",
        "tests/helpers/prometheus_control.py",
        "tests/test_cd_workflow_production_deploy_gate.py",
        "tests/test_ci_workflow_pr_size_governance_contract.py",
        "tests/test_docker_workflow_build_path_contract.py",
        "tests/test_frontend_dependency_guards.py",
        "tests/test_jwt_fastlane_unblock_guard.py",
        "tests/test_pr_merge_readiness_gate.py",
        "tests/test_pr_review_material_seal.py",
        "tests/test_private_python_proxy_health.py",
        "tests/test_review_mapping_artifact.py",
        "tests/test_prometheus_source_image.py",
        "tests/test_root_npm_dependency_guards.py",
        "tests/test_trivy_ignore_policy_expiry.py",
    }
)
_STABILIZATION_NOSEC = "tests/guards/fixtures/nosec_policy_allowlist.txt"
_STABILIZATION_COMPANIONS = {
    _STABILIZATION_NOSEC,
    ".secrets.baseline",
    "scripts/AGENTS.md",
    _STABILIZATION_CHECKER,
    "tests/test_docker_runtime_dependency_surface.py",
}


# #2513 alone can extend the reviewed W through the following closed Git history.
_STABILIZATION_FIRST_K = (
    "84f721bdef5096d98294ec37da989e08066cd6c6"  # pragma: allowlist secret - published Git commit
)
_STABILIZATION_FIRST_W = (
    "66bb4cf281ca4291d8339c73cb9323c12de11e04"  # pragma: allowlist secret - published Git commit
)
_STABILIZATION_PACKAGE_PATHS = frozenset(
    {
        ".dockerignore",
        "Dockerfile",
        "docs/roadmap/BACKLOG_LEDGER.md",
        "docs/security/CVE-2026-124851-libzstd.md",
        "docs/security/MAIN_RECOVERY_1_CONTAINER_PUBLICATION.md",
        "scripts/AGENTS.md",
        "scripts/ci/build_bookworm_libzstd.sh",
        "tests/test_docker_workflow_build_path_contract.py",
        "trivy/ignore-policy.rego",
    }
)
# Each pair binds the single commit and the hash of its complete path -> (old,new)
# mode/blob delta. A missing designation leaves the new generation inadmissible.
_STABILIZATION_SUCCESSOR_EDGES = (
    (
        "1537db7f87f1d363f425aef4098036997807960a",  # pragma: allowlist secret - reviewed Git commit
        "c081bd43d1b8eef18af309054cada3913d257772bb1528cfc6be967bfa9fcfa0",  # pragma: allowlist secret - reviewed delta
        frozenset({"Dockerfile", "tests/test_docker_workflow_build_path_contract.py"}),
    ),
    (
        "27f3ca03e3872aa1029e3898579ea705f301a042",  # pragma: allowlist secret - reviewed Git commit
        "b81c43c1f2dfd3d719e2b506108926d5700cc5b962bf41021a7ada9a3dfd7d52",  # pragma: allowlist secret - reviewed delta
        frozenset(
            {
                "docs/orchestration/PR_ORCHESTRATION_CONTRACT_MATRIX.md",
                "scripts/ci/check_pr_merge_readiness.py",
                "scripts/orchestration/pr_review_evidence.py",
                "tests/test_pr_merge_readiness_gate.py",
                "tests/test_pr_review_material_seal.py",
            }
        ),
    ),
    (
        "c8e3219b57b636a8fc0d8ded56536dde369d7562",  # pragma: allowlist secret - stock package baseline commit
        "78014c9457abed54bb58fc2e513657cf563f780239e3b8ac4ca927cc0ac8bd3f",  # pragma: allowlist secret - reviewed regular baseline delta
        frozenset({".secrets.baseline"}),
    ),
    (
        "9c1057a9b6a9c9b24fb7ebe6b936a758c1eadf8e",  # pragma: allowlist secret - reviewed package commit
        "19458e3c3bfe3e29bc313069dc477e0a95889fe31817b63d4bdf8fc8ab655960",  # pragma: allowlist secret - reviewed package delta
        _STABILIZATION_PACKAGE_PATHS,
    ),
    (
        "3b1d7c3d424d349119a543eb14d74844cce07c31",  # pragma: allowlist secret - successor instruction commit
        "3a0d3a394699e154c2eb315b13a979f3ba1aae36de0b60cf891435166779725f",  # pragma: allowlist secret - reviewed instruction delta
        frozenset({"scripts/AGENTS.md"}),
    ),
)
_STABILIZATION_SUCCESSOR_RESET = "57eb7b2275c3a01b225536bd826238d1ef248b0b"  # pragma: allowlist secret - reviewed caller restoration
# The hook output precedes the verifier commit. Fill these two physical slots
# without changing line numbers, then rerun the stock hook on the exact verifier.
_STABILIZATION_VERIFIER_BASELINE = (
    "620740ea04638eb59f1ea0f6c734592d2d0c8def",  # pragma: allowlist secret - stock verifier baseline commit
    "e084bf3427505bb654d42848ec6bf14313ac71e7b17521d73cd7575587d70f30",  # pragma: allowlist secret - reviewed regular baseline delta
)
_STABILIZATION_TECH_V2 = "b25ad4ddaf8016836a30f373b95dfd33c62b8fbe"  # pragma: allowlist secret
_STABILIZATION_SUCCESSOR_VERIFIER_PATHS = frozenset(
    {_STABILIZATION_CHECKER, "tests/test_docker_runtime_dependency_surface.py"}
)


_STABILIZATION_PRIOR_K = (
    "535a4bc23fff078fbb2e220d33b083e0e6288381"  # pragma: allowlist secret - public W1 controller
)
_STABILIZATION_PRIOR_W = (
    "bcb0971063b754d8241cdb64faf3769f3964348d"  # pragma: allowlist secret - public W1 callers
)
_STABILIZATION_EXCON_PATHS = frozenset(
    {
        ".github/workflows/frontend-ci.yml",
        "docs/security/PR_2513_EXCON_REMEDIATION.md",
        "ios/Gemfile.lock",
        "scripts/ci/check_rubyzip_fastlane.rb",
        "tests/test_caddy_deploy_provenance.py",
        "tests/test_rubyzip_fastlane.rb",
    }
)
_STABILIZATION_EXCON_EDGES = (
    (
        "65789ea0d3905e3046b7f4b4855d251a170254c9",  # pragma: allowlist secret - reviewed inputs and both restored caller templates
        "04b550182a187eb02f76f145e543d09b0d444e50ad6d37b4fb8f450ebbf03fff",  # pragma: allowlist secret - reviewed eight-path delta
        _STABILIZATION_EXCON_PATHS | _STABILIZATION_CALLERS,
    ),
    (
        "5284911b5c3f62eb9323c68b3ba5c5765733537d",  # pragma: allowlist secret - reviewed instruction commit
        "7b473767c738a902a94d8a130658665fd13b5bb4f7eb739145a67b8dede0111d",  # pragma: allowlist secret - reviewed instruction delta
        frozenset({"scripts/AGENTS.md"}),
    ),
    (
        "26e8028897adf4a87e324799f92975e9126ddad8",  # pragma: allowlist secret - stock verifier baseline commit
        "c5e0f86b9dca83dd95203772763cbbeb8fb36a84e7c6aacd4cce531e7e4b5c68",  # pragma: allowlist secret - reviewed stock baseline delta
        frozenset({".secrets.baseline"}),
    ),
)
_STABILIZATION_LIBZSTD_DOC = "docs/security/CVE-2026-124851-libzstd.md"
_STABILIZATION_LIBZSTD_DOC_EDIT = (
    (
        "100644",
        "b8a5825271853ffc85abf7cfaa71fee257a9b960",  # pragma: allowlist secret - original public Git blob
    ),
    (
        "100644",
        "0b8f9d46b6006acca574271735d53f04423a2842",  # pragma: allowlist secret - reviewed public Git blob
    ),
)
_STABILIZATION_TECH_V3 = "cd5a2e286d6b55c87ab80a37e1b01dae9fab64d2"  # pragma: allowlist secret
_STABILIZATION_TECH_V4 = "fcd64d39a8d185ca7370f477288f6dc050895385"  # pragma: allowlist secret
_STABILIZATION_TECH_V5 = "5a9e69de86f0a4c692d2f38a01c1e17f40a80d4d"  # pragma: allowlist secret
_STABILIZATION_SCANNER_PRIOR_K = (
    "3500b8bf7b08991ed59a0b52b3a60c4536d3c0ce"  # pragma: allowlist secret - original W3 controller
)
_STABILIZATION_SCANNER_PRIOR_W = (
    "4bed8da1c756acb0dcf704f249ab4555c628a935"  # pragma: allowlist secret - original W3 callers
)
_STABILIZATION_SCANNER_FIX_PATHS = frozenset(
    {".github/workflows/frontend-ci.yml", "tests/test_caddy_deploy_provenance.py"}
)
_STABILIZATION_SCANNER_EDGES = (
    (
        "30b318960aa15182309bda090cec770cb956d407",  # pragma: allowlist secret - scanner instruction commit
        "75ca2625da83257158dc15146e9bd6c430b2150dcdc26ea4a7c9658d04f53d8e",  # pragma: allowlist secret - scanner instruction delta
        frozenset({"scripts/AGENTS.md"}),
    ),
    (
        "b0fa97276f02853f243ca41fbd611df200912932",  # pragma: allowlist secret - scanner stock baseline commit
        "7f8a90e64ac77750536223cf63cbfbc36e9864060402d763673ed73ab44d12dc",  # pragma: allowlist secret - scanner stock baseline delta
        frozenset({".secrets.baseline"}),
    ),
    (
        "076bbe7240824df80dc69d3348e42a7b4a57fe35",  # pragma: allowlist secret - scanner repair commit
        "abec4bfbd2df26c27776797cbc0abeba9a80489c5cfb405d709d82abe7695dfe",  # pragma: allowlist secret - scanner repair delta
        _STABILIZATION_SCANNER_FIX_PATHS | _STABILIZATION_CALLERS,
    ),
)
_STABILIZATION_TECH_V6 = "27d0f737a569cf5425d25f19a464bd35cd537397"  # pragma: allowlist secret
_STABILIZATION_BUDGET_PRIOR_K = (
    "1c049c7093d2f12cb3152c50fef082606aac3453"  # pragma: allowlist secret - scanner controller
)
_STABILIZATION_BUDGET_PRIOR_W = (
    "af543667ab09a9377e98240075db6a60e998f0db"  # pragma: allowlist secret - scanner callers
)
_STABILIZATION_BUDGET_EDGES = (
    (
        "a9d367fedbac2d10e77e8d49f261bc77bd2b12ea",  # pragma: allowlist secret - admission budget instruction commit
        "ce07a6eaba92af75f2d1387bd5b271bc60bfb2bbab149c2378b0d58485fd4ff7",  # pragma: allowlist secret - admission budget instruction delta
        frozenset({"scripts/AGENTS.md"}),
    ),
    (
        "1e081caa6d6627636d85cc4eb8c64c3673fae896",  # pragma: allowlist secret - admission budget stock baseline commit
        "30b262a4e2036a9c33b67a13df2e7abf08afa8c57ae9d7b06ebc5d6af3ccb172",  # pragma: allowlist secret - admission budget stock baseline delta
        frozenset({".secrets.baseline"}),
    ),
    (
        "d545d5115460f976283c509f95ca2c8ba108bc80",  # pragma: allowlist secret - admission budget repair commit
        "172cce046a9307a25818ba1a6c543f9957794625faa9b67a8ce0a4bcc449abd3",  # pragma: allowlist secret - admission budget repair delta
        _STABILIZATION_SCANNER_FIX_PATHS | _STABILIZATION_CALLERS,
    ),
)
_STABILIZATION_TECH_V7 = "785d5bc2d6efcba976035d482f8bf42ffee35f40"  # pragma: allowlist secret
_STABILIZATION_COMPRESS_PRIOR_K = (
    "417c34bf75ecfcfe64c8cb410f1947cc12be06c7"  # pragma: allowlist secret - W6 controller
)
_STABILIZATION_COMPRESS_PRIOR_W = (
    "aee36e0a49fb6f9e3678741b5dc61ea54fa6542f"  # pragma: allowlist secret - W6 callers
)
_STABILIZATION_COMPRESS_PATHS = _STABILIZATION_SCANNER_FIX_PATHS | frozenset(
    {
        "frontend/Dockerfile.caddy-spa",
        "docs/security/MAIN_RECOVERY_1_CONTAINER_PUBLICATION.md",
        "scripts/ci/caddy_compiler/promote.py",
        _STABILIZATION_CHECKER,
        "tests/test_docker_runtime_dependency_surface.py",
        "scripts/ci/check_pr_merge_readiness.py",
        "scripts/orchestration/pr_review_evidence.py",
        "tests/test_pr_merge_readiness_gate.py",
        "tests/test_caddy_compiler_promotion.py",
        "tests/test_docker_workflow_build_path_contract.py",
        "tests/test_rubyzip_fastlane.rb",
    }
)
_STABILIZATION_COMPRESS_EDGES = (
    (
        "5daeff08249689beca6f81f7aafd561247e640fb",  # pragma: allowlist secret - runtime instruction commit
        "0849b5d02f5b1a2e38e2879686d47cc478f54a4c812bd381924dd76f70fbcee8",  # pragma: allowlist secret - runtime instruction delta
        frozenset({"scripts/AGENTS.md"}),
    ),
    (
        "ba2b525a7181cc7fb7ed9e54d7f1149704984031",  # pragma: allowlist secret - runtime stock baseline commit
        "4a512d14ab63c3b7ab578fa8d58d697213065f52e0b0c18bfeaa8eb301b49ea7",  # pragma: allowlist secret - runtime stock baseline delta
        frozenset({".secrets.baseline"}),
    ),
    (
        "3c85851bc89afd6610aefc74cbe15ac5c6608135",  # pragma: allowlist secret - runtime combined baseline commit
        "85cbace36ef2db53a5ea37d36e55f5b2afab83a303f8e6d29a3e554914509cd9",  # pragma: allowlist secret - runtime combined baseline delta
        frozenset({".secrets.baseline"}),
    ),
    (
        "13d66eaff3b1dbad3bc7ab628af84e02b1120876",  # pragma: allowlist secret - runtime fixture baseline commit
        "7b4adf2fba4c440ba88ca63da9cd899b3598a5a893fe1722b99f3567a02c7ad0",  # pragma: allowlist secret - runtime fixture baseline delta
        frozenset({".secrets.baseline"}),
    ),
    (
        "9ba06d88bf32c2070dac501ba52d070967eaaff4",  # pragma: allowlist secret - runtime repair commit
        "29854bbac2d3d3ad2548115e03de393936a07c1db8186d1e83881eabbfd86f81",  # pragma: allowlist secret - runtime repair delta
        _STABILIZATION_COMPRESS_PATHS | _STABILIZATION_CALLERS,
    ),
)
_STABILIZATION_TECH_V8 = "2720c67d7029e13be06f96bc6c693e174f2da6be"  # pragma: allowlist secret
_STABILIZATION_TECH_V9 = "b028ad83091058b9771f1aa30b64c8a53190ed8a"  # pragma: allowlist secret
_STABILIZATION_RECOVERY_K9 = "8fe65811b7a54410b6ed5e6912ca174f7be300a3"  # pragma: allowlist secret
_STABILIZATION_RECOVERY_W9 = "d1241b615ce5d56403ac02127dd8dd4462460017"  # pragma: allowlist secret
_STABILIZATION_RECOVERY_EDGES: tuple[tuple[str, str, frozenset[str]], ...] = (
    (
        "e8d2c79ddfcd3f5fabf365abafd7f20f0c8b2a3d",  # pragma: allowlist secret - reviewed Caddy recovery commit
        "36649395681386a102a52d4fd58673f3950b29f0cb0dcbc3f3a5378346b97354",  # pragma: allowlist secret - reviewed Caddy recovery delta
        frozenset(
            {
                ".github/workflows/cd.yml",
                ".github/workflows/ci.yml",
            }
        ),
    ),
    (
        "e306cd580f9d56ac264ba0b49a2aa117120b06d7",  # pragma: allowlist secret - reviewed Caddy recovery commit
        "9f961558948e465e3875547bc7c680e59d872ce17291efbac404f9599d8df980",  # pragma: allowlist secret - reviewed Caddy recovery delta
        frozenset(
            {
                "scripts/AGENTS.md",
            }
        ),
    ),
    (
        "dbf486b78debf962db633e0414c6d5ad8d98e711",  # pragma: allowlist secret - reviewed Caddy recovery commit
        "6800870c5a91cbfbd269236b40556da89144235f3091db09f3dfb80dc5493b4c",  # pragma: allowlist secret - reviewed Caddy recovery delta
        frozenset(
            {
                ".secrets.baseline",
            }
        ),
    ),
    (
        "fc9b0bfc41f278fd87e96599518a1d2f61524fad",  # pragma: allowlist secret - reviewed Caddy recovery commit
        "2d023ea1455fa18947bd1b0face75cb7e5c20fe16f6f641223b009f25aedc984",  # pragma: allowlist secret - reviewed Caddy recovery delta
        frozenset(
            {
                ".github/workflows/cd.yml",
                "docs/roadmap/BACKLOG_LEDGER.md",
                "docs/security/MAIN_RECOVERY_1_CONTAINER_PUBLICATION.md",
                "scripts/ci/caddy_compiler/promote.py",
                "tests/test_caddy_compiler_promotion.py",
                "tests/test_cd_workflow_production_deploy_gate.py",
            }
        ),
    ),
    (
        "02c7f003036eaa6c3943356e428dcbd34426c499",  # pragma: allowlist secret - reviewed Caddy recovery commit
        "2b7daa6011649050ab2ded6d75ae0b8ea33f49546930a9d5ae0b711c230b5bb8",  # pragma: allowlist secret - reviewed Caddy recovery delta
        frozenset(
            {
                "tests/test_ci_workflow_pr_size_governance_contract.py",
            }
        ),
    ),
    (
        "a11d68affa944ec314601b18d8a6d501b9f4b475",  # pragma: allowlist secret - reviewed Caddy recovery commit
        "4f1b2c8b6534e1ce7b2869c3259aaade1a36f37e4eaca1501f8969357c28b548",  # pragma: allowlist secret - reviewed Caddy recovery delta
        frozenset(
            {
                ".secrets.baseline",
            }
        ),
    ),
)
_STABILIZATION_TECH_V10 = "f86df28fec7a9159601d8262ebcbe19d588348b2"  # pragma: allowlist secret
_STABILIZATION_GUARD_K10 = "8fefedaf72ecbcf3a8181dc05df445e60774efa8"  # pragma: allowlist secret
_STABILIZATION_GUARD_W10 = "a360d969351e3c4a112ebb899db67043a08810dd"  # pragma: allowlist secret
_STABILIZATION_GUARD_EDGES: tuple[tuple[str, str, frozenset[str]], ...] = (
    (
        "32b38d01bd21c9a4b0c1d0d1061e06b4ac214aeb",  # pragma: allowlist secret - reviewed guard correction commit
        "7f0243c70e615545a96f052a60ebe835c6eae7d2582a14f214ba57160e652255",  # pragma: allowlist secret - reviewed guard correction delta
        frozenset(
            {
                ".github/workflows/cd.yml",
                ".github/workflows/ci.yml",
                "tests/test_cd_workflow_production_deploy_gate.py",
            }
        ),
    ),
    (
        "b6989c245d79de8725b3b8b67a6d59033642a6d0",  # pragma: allowlist secret - reviewed guard correction commit
        "45dc140a0a769aa7c1a1dc7aa129dbce58d410004bf198b9c6b59dc5c3ecfbfe",  # pragma: allowlist secret - reviewed guard correction delta
        frozenset(
            {
                ".secrets.baseline",
            }
        ),
    ),
)
_STABILIZATION_TECH_V11 = "e616e7d9d14bf78501d7cff8069ea81d1c9064a0"  # pragma: allowlist secret
_STABILIZATION_AM_K11 = "5a3472cd1e45b57f96efe3a9e82df65e50043d36"  # pragma: allowlist secret
_STABILIZATION_AM_W11 = "5fd5c2cfb0e8ebf88059cd40f7c73ba23a6e07d3"  # pragma: allowlist secret
_STABILIZATION_AM_EDGES: tuple[tuple[str, str, frozenset[str]], ...] = (
    (
        "08988af810edfcbaa872f7a94ac3fbfb23895661",  # pragma: allowlist secret - reviewed Git commit
        "b0a00bb5fd979c0691c79e34dbc3e90661991c8ba454ed061cd25ef15d35ba98",  # pragma: allowlist secret - exact Git delta
        frozenset(
            {
                ".secrets.baseline",
            }
        ),
    ),
    (
        "d274a2de92258ec44fd5a0d9bf66061c377f2ee1",  # pragma: allowlist secret - reviewed Git commit
        "be1abd5695fe98bd8e09f85724e8ed75114a07c9253465a2ad3ff654d40e2ab3",  # pragma: allowlist secret - exact Git delta
        frozenset(
            {
                "RUNBOOK_AGENT.md",
                "scripts/AGENTS.md",
            }
        ),
    ),
    (
        "a6d2073f844758b0551d28ee356f9df4da97e6d3",  # pragma: allowlist secret - reviewed Git commit
        "30e29af5762dfb7e16c79ee46834e7925a6ca10902867d072c17c29af70c885b",  # pragma: allowlist secret - exact Git delta
        frozenset(
            {
                ".github/workflows/cd.yml",
                "docs/roadmap/BACKLOG_LEDGER.md",
                "docs/security/CVE-2026-84445-alertmanager.md",
                "scripts/ci/fetch_docker_source_artifacts.py",
                "scripts/deploy.sh",
                "scripts/deploy_production.sh",
                "tests/test_alertmanager_compress_admission.py",
                "tests/test_alertmanager_compress_controls.py",
                "tests/test_alertmanager_compress_qualification.py",
                "tests/test_caddy_deploy_provenance.py",
                "tests/test_cd_workflow_production_deploy_gate.py",
                "tests/test_docker_workflow_build_path_contract.py",
            }
        ),
    ),
    (
        "a95660532ae8086260c167fcab5dffe6a878e7ad",  # pragma: allowlist secret - reviewed Git commit
        "e90d05f5b554d1b9a31bfd1195fb06817f68aaf3b7c49edb38d1237e31b8d550",  # pragma: allowlist secret - exact Git delta
        frozenset(
            {
                "docs/roadmap/BACKLOG_LEDGER.md",
                "docs/security/CVE-2026-84445-alertmanager.md",
                "docs/security/MAIN_RECOVERY_1_CONTAINER_PUBLICATION.md",
                "scripts/ci/fetch_docker_source_artifacts.py",
                "scripts/deploy.sh",
                "scripts/deploy_production.sh",
                "tests/guards/fixtures/nosec_policy_allowlist.txt",
            }
        ),
    ),
    (
        "c701b42a223f118b2eede3ba38e18189bf492dab",  # pragma: allowlist secret - reviewed Git commit
        "d74e58944df3d0b2fbf8e6740799d7a294f067181e943b8d10b9e9fcc59dd84e",  # pragma: allowlist secret - exact Git delta
        frozenset(
            {
                "docs/security/CVE-2026-84445-alertmanager.md",
                "scripts/ci/fetch_docker_source_artifacts.py",
                "scripts/deploy.sh",
                "scripts/deploy_production.sh",
                "tests/test_deploy_contract_scripts.py",
            }
        ),
    ),
    (
        "52b3923567faadeedbcabe98f3d514d1e2a8fb96",  # pragma: allowlist secret - reviewed Git commit
        "3623edd32ef6c26070943cef260e938927c8856e3b4477c51dd6be7c9547c7f3",  # pragma: allowlist secret - exact Git delta
        frozenset(
            {
                ".secrets.baseline",
            }
        ),
    ),
    (
        "354e97c2742c00ef2eeb35b05373e4351567f0ab",  # pragma: allowlist secret - reviewed Git commit
        "2600b2c046d394ffe8b208aa57bc5db4f5549f9802225a8657e820c6bcfd3121",  # pragma: allowlist secret - exact Git delta
        frozenset(
            {
                ".secrets.baseline",
            }
        ),
    ),
    (
        "f09cfbb4355586b56b6e3cd5708542feb7f20f29",  # pragma: allowlist secret - reviewed Git commit
        "c79cf5b094939c7ab80739c7bdb1b57933427f992ff081ab4ba55bddd74dfa96",  # pragma: allowlist secret - exact Git delta
        frozenset(
            {
                ".github/workflows/cd.yml",
                ".github/workflows/ci.yml",
                "deploy/docker-compose.production.selfhosted.yaml",
                "deploy/docker-compose.production.yaml",
                "deploy/docker-compose.staging.yaml",
                "docs/roadmap/BACKLOG_LEDGER.md",
                "docs/security/CVE-2026-84445-alertmanager.md",
                "scripts/ci/fetch_docker_source_artifacts.py",
                "scripts/deploy.sh",
                "scripts/deploy_production.sh",
                "tests/test_alertmanager_compress_publication.py",
                "tests/test_alertmanager_compress_reader.py",
                "tests/test_caddy_deploy_provenance.py",
                "tests/test_cd_workflow_production_deploy_gate.py",
                "tests/test_docker_workflow_build_path_contract.py",
                "tests/test_notify_premium_alias_checkpoint_failure.py",
            }
        ),
    ),
    (
        "d30e95047015251d956608899591e54278384cdf",  # pragma: allowlist secret - reviewed Git commit
        "260691b75912a4e746fd1c158eb1272440e869d5c01119243cc1b02e1515cdd4",  # pragma: allowlist secret - exact Git delta
        frozenset(
            {
                ".secrets.baseline",
            }
        ),
    ),
    (
        "fe53e841870ffe6a614eb9777026b17ae7453c3d",  # pragma: allowlist secret - reviewed Git commit
        "9791645394b4f4a594b58dcfa8fb970d0f9511375ff31368836cf79f90504008",  # pragma: allowlist secret - exact Git delta
        frozenset(
            {
                "scripts/ci/check_docker_runtime_dependency_surface.py",
                "tests/test_docker_runtime_dependency_surface.py",
            }
        ),
    ),
    (
        "ab89dd167c7df23e667a75b2fdfab5995209e283",  # pragma: allowlist secret - reviewed Git commit
        "98b25f88ed2e8f7e0e2e9b036882058d04372e75833ed24828169adde4ddd02d",  # pragma: allowlist secret - exact Git delta
        frozenset(
            {
                "scripts/ci/check_docker_runtime_dependency_surface.py",
            }
        ),
    ),
    (
        "18ac89a36b358ab5d6d2cb3b75b1b959c1edc71d",  # pragma: allowlist secret - reviewed Git commit
        "02f4d84ed67a225d0383aad78ae17123d32e91282e277487b856fca3983c72ad",  # pragma: allowlist secret - exact Git delta
        frozenset(
            {
                ".github/workflows/cd.yml",
                ".github/workflows/ci.yml",
            }
        ),
    ),
    (
        "a23bc00da41f3055b1630c4c5bb596d0576da827",  # pragma: allowlist secret - reviewed Git commit
        "d9c1094ee17bed991ae1456111b3aafdb8908f3c38a1235178c79b04503c3818",  # pragma: allowlist secret - exact Git delta
        frozenset(
            {
                ".secrets.baseline",
            }
        ),
    ),
    (
        "f41390fb1da19440d420ac260fcb33f6b1f0f55e",  # pragma: allowlist secret - reviewed Git commit
        "e25d1a2ad32bcc90b8bbff96b7407656545c23741f28f08b0165fb8fdad32d9e",  # pragma: allowlist secret - exact Git delta
        frozenset(
            {
                ".github/workflows/cd.yml",
                ".github/workflows/ci.yml",
                "docs/deploy/STAGING.md",
                "scripts/ops/staging_runtime_diagnostics.py",
                "tests/test_staging_runtime_diagnostics.py",
            }
        ),
    ),
    (
        "53ff4a3c3b5dc6db5e9008f3f28a966ef5f850fe",  # pragma: allowlist secret - reviewed Git commit
        "969d735d2cde4e0d884ebf04d19db75d7d2e58ec414e7d4f1c3c56a9cf7a2e9d",  # pragma: allowlist secret - exact Git delta
        frozenset(
            {
                "scripts/AGENTS.md",
            }
        ),
    ),
    (
        "42d3b0df631fcda3a17d481077edcba375dcd98e",  # pragma: allowlist secret - reviewed Git commit
        "82dcf77454ddf6a1227b0b365520d1e17a43b0437cd9c479857f7507aafb4131",  # pragma: allowlist secret - exact Git delta
        frozenset(
            {
                ".secrets.baseline",
            }
        ),
    ),
    (
        "63077002daba57c0160778c22659ba1b81f8616a",  # pragma: allowlist secret - reviewed Git commit
        "2138744913253f58f0e6a6625947cf89951f0e231bb3e3a8406e045a9b017179",  # pragma: allowlist secret - exact Git delta
        frozenset(
            {
                "scripts/ci/check_docker_runtime_dependency_surface.py",
                "tests/test_docker_runtime_dependency_surface.py",
            }
        ),
    ),
    (
        "b1f787735353584d2410ade6d26a63ef5531a38c",  # pragma: allowlist secret - reviewed Git commit
        "75111529507d536a54495cce8b1e86d73febb8a756a2f24ff3c5a721f9bd424d",  # pragma: allowlist secret - exact Git delta
        frozenset(
            {
                "scripts/ci/check_docker_runtime_dependency_surface.py",
            }
        ),
    ),
    (
        "084604ba7dbb7487a7a2f244d7eee0bbbcaaac50",  # pragma: allowlist secret - reviewed Git commit
        "7ec786aaf20b42164d1fb32e6dc2fa3acedcc9a7fea0ea266ed3b639b79a4904",  # pragma: allowlist secret - exact Git delta
        frozenset(
            {
                ".github/workflows/cd.yml",
                ".github/workflows/ci.yml",
            }
        ),
    ),
    (
        "0b9fbdc17cfff87bc2ab62476f4ab9a7b73475cb",  # pragma: allowlist secret - reviewed Git commit
        "69ae06434decebacd3ebf931e04347064ec6b20e89f21a995c92c7e7d27203e3",  # pragma: allowlist secret - exact Git delta
        frozenset(
            {
                ".github/workflows/cd.yml",
                ".github/workflows/ci.yml",
                "scripts/ci/fetch_docker_source_artifacts.py",
                "scripts/deploy.sh",
                "scripts/deploy_production.sh",
                "tests/test_docker_workflow_build_path_contract.py",
            }
        ),
    ),
    (
        "b8907304758673e7c26abedfa9b753473b196a8e",  # pragma: allowlist secret - reviewed Git commit
        "f97a1a6202030cf33c9b45ac3abca14e7fb03b2d5e1b16af74b9cb973aa5c581",  # pragma: allowlist secret - exact Git delta
        frozenset(
            {
                "scripts/AGENTS.md",
            }
        ),
    ),
    (
        "cf610b280875cd5da5e8d8316c670cd878c1ea72",  # pragma: allowlist secret - reviewed Git commit
        "49a1ed14e1b9ea4cca0215d6ba714cdead929720295e90981b46d391e1591c2d",  # pragma: allowlist secret - exact Git delta
        frozenset(
            {
                ".secrets.baseline",
            }
        ),
    ),
    (
        "03965e07794cb2e7214c38a83816569c4eb1b4fb",  # pragma: allowlist secret - reviewed Git commit
        "0875b60be070c16cb7879a36f823ac2a1f7314efc0175d1cd981a50dc97ee0fa",  # pragma: allowlist secret - exact Git delta
        frozenset(
            {
                "scripts/ci/check_docker_runtime_dependency_surface.py",
                "tests/test_docker_runtime_dependency_surface.py",
            }
        ),
    ),
    (
        "7254ee7c9560febed6443df90cb1129bba408906",  # pragma: allowlist secret - reviewed Git commit
        "6602d50bb7f1aaefed942cc7543da0afc32447f7419102c2394846bb10567aed",  # pragma: allowlist secret - exact Git delta
        frozenset(
            {
                "scripts/ci/check_docker_runtime_dependency_surface.py",
            }
        ),
    ),
    (
        "5832a81b8f701d74b07166c86ea9dd35eea88a86",  # pragma: allowlist secret - reviewed Git commit
        "1b65685c24fe203d448c5bb94a18ce34350b63bcc11ad893b3bc1199924ff9c1",  # pragma: allowlist secret - exact Git delta
        frozenset(
            {
                ".github/workflows/cd.yml",
                ".github/workflows/ci.yml",
            }
        ),
    ),
    (
        "ddd23593eef3942c2e6064f66a10f6d12750c408",  # pragma: allowlist secret - reviewed Git commit
        "e1f4655a14057e1ace37f1c5eef50b659e32de7e04948293a4c688eed532c8b9",  # pragma: allowlist secret - exact Git delta
        frozenset(
            {
                ".secrets.baseline",
            }
        ),
    ),
    (
        "66bc981817d964a93960965da2cfe248c7dfc17e",  # pragma: allowlist secret - reviewed Git commit
        "7b6f19a2110a9c5dfd8abe2af08415bbc398e68ff20cb79d6ec72e1f4574ee8c",  # pragma: allowlist secret - exact Git delta
        frozenset(
            {
                ".github/workflows/cd.yml",
                ".github/workflows/ci.yml",
                "scripts/ci/fetch_docker_source_artifacts.py",
                "scripts/deploy.sh",
                "scripts/deploy_production.sh",
                "tests/test_alertmanager_compress_controls.py",
            }
        ),
    ),
    (
        "39fb625c1cc7dd705148d2308cd85d70196cbd72",  # pragma: allowlist secret - reviewed Git commit
        "51670c607d05b2b5abbe67bf77888a166d95c45d6489353eb70116ed0bd23ddc",  # pragma: allowlist secret - exact Git delta
        frozenset(
            {
                "scripts/AGENTS.md",
            }
        ),
    ),
    (
        "501090dbfcffc0014b7d2d175526aa6f96b66574",  # pragma: allowlist secret - reviewed Git commit
        "211bcba2a943ea22e4df85d828c4d99c3c1ad3c3d086dd71e1bb2393a0c63ea2",  # pragma: allowlist secret - exact Git delta
        frozenset(
            {
                ".secrets.baseline",
            }
        ),
    ),
)
_STABILIZATION_TECH_V12 = "b5ff29c08e61cfc81500513981009246efcd53b7"  # pragma: allowlist secret
_STABILIZATION_AM_SOURCE = (
    "c701b42a223f118b2eede3ba38e18189bf492dab"  # pragma: allowlist secret - public content identity
)
_STABILIZATION_AM_ACCEPTED_SHA256 = "dac4d7558eb7143b13693e8ca4dee09ed0eff04cee82a656704dad93ae19cbf3"  # pragma: allowlist secret - public content identity
_STABILIZATION_AM_INPUTS: dict[str, tuple[str, str, str]] = {
    "qualification": ("49203102376", "16713278916", _STABILIZATION_AM_SOURCE),
    "support": ("49203800694", "16713523831", _STABILIZATION_AM_SOURCE),
    "candidate": ("49204495209", "16714354817", _STABILIZATION_AM_SOURCE),
}
_STABILIZATION_READER_PRIOR_K = (
    "b1544987b2b69578546ea3ed9cfbf4129f2bd8e7"  # pragma: allowlist secret - W7 controller
)
_STABILIZATION_READER_PRIOR_W = (
    "a9c1bce5dbe0da66ae5654abe6e3cd7df5e941fe"  # pragma: allowlist secret - W7 callers
)
_STABILIZATION_READER_PATHS = frozenset(
    {
        "scripts/ci/fetch_docker_source_artifacts.py",
        "scripts/deploy.sh",
        "scripts/deploy_production.sh",
        "tests/test_docker_workflow_build_path_contract.py",
    }
)
_STABILIZATION_READER_EDGES: tuple[tuple[str, str, frozenset[str]], ...] = (
    (
        "a84dd92b282a5c94382e4975441d3cdc52791512",  # pragma: allowlist secret - AM reader instructions commit
        "d138cb746116212ae61ecedaaa62827f0fabc88504a9f587969d3fa6b0f191fa",  # pragma: allowlist secret - AM reader instructions delta
        frozenset({"scripts/AGENTS.md"}),
    ),
    (
        "82ffad5133b22d283656dac43a068981b7f817c5",  # pragma: allowlist secret - AM reader baseline commit
        "a73652d25b90a9be8f594fd21892a07706529ce8406077363ddcb1f4fb65deac",  # pragma: allowlist secret - AM reader baseline delta
        frozenset({".secrets.baseline"}),
    ),
    (
        "50fbd8108a67fdd61863890370ffcd97eb797b9f",  # pragma: allowlist secret - AM reader reader-reset commit
        "974ad1502579f255bcb69c99b5ee89dca999775dc92055750fb6435c8cd90dc2",  # pragma: allowlist secret - AM reader reader-reset delta
        _STABILIZATION_READER_PATHS | _STABILIZATION_CALLERS,
    ),
)
_STABILIZATION_EXCON_K = (
    "d33d4111e4a288c4cead005ce5f1b20315ff2d5e"  # pragma: allowlist secret - public W2 controller
)
_STABILIZATION_EXCON_W = (
    "7bc9432d8caea520b3bfc407f64495f4cc196b68"  # pragma: allowlist secret - public W2 callers
)


def _stabilization_sources() -> frozenset[str]:
    from scripts.ci.prometheus_source_image import OWNER_FILELOCK_PATHS

    filelock_paths: frozenset[str] = OWNER_FILELOCK_PATHS
    return _STABILIZATION_SOURCES | filelock_paths


def _stabilization_producer_chain(
    read: Callable[[str], Any], technical: str
) -> tuple[str, str, dict[str, str]]:
    """Check the sole selected bootstrap lineage. The Prometheus reader authenticates its artifacts."""
    from types import SimpleNamespace
    from typing import cast
    from scripts.ci import prometheus_source_image as prom

    manifest = prom.MANIFEST_PATH
    p2 = _prometheus_repair_parent(read, technical)
    selected = prom.one_object(_publisher_source_files(read, p2, (manifest,))[manifest])
    prom.require(
        selected.get("schema") == prom.IMAGE_SCHEMA
        and selected.get("phase") == "candidate_selected",
        "publisher_stabilization_selected_phase",
    )
    producer = selected["candidate"]["producer"]
    pair = prom._owner_execution(producer, "pair")
    prom.require(
        pair is not None and producer.get("pr_number") == _STABILIZATION_PR,
        "publisher_stabilization_real_producer",
    )
    if pair is None:
        raise ValueError("publisher_stabilization_real_producer")
    n = pair["nomination"]
    c, p0, p1 = n["control"], n["p0"], n["source"]
    corrected = p0 != prom.OWNER_FIRST_P0
    prom.require(
        producer.get("source_ref") == prom.OWNER_BOOTSTRAP_REF
        and n["base"] == _STABILIZATION_BASE
        and _prometheus_repair_parent(read, prom.OWNER_FIRST_CONTROL) == _STABILIZATION_PREDECESSOR,
        "publisher_stabilization_producer_lineage",
    )
    prefix = "/repos/" + CADDY_REPOSITORY

    def load_files(revision: str, paths: tuple[str, ...]) -> dict[str, bytes]:
        if paths == prom.OWNER_BOOTSTRAP_DEPLOY_WRAPPERS:
            return _publisher_source_files(read, revision, paths, leaf_mode="100755")
        return _publisher_source_files(read, revision, paths)

    git_api = SimpleNamespace(
        json=lambda ep: read(ep.removeprefix(prefix)),
        owner_control_files=load_files,
        source_files=load_files,
    )
    if corrected:
        prom.verify_owner_corrected_bootstrap(cast(prom.GitHubRead, git_api), c, p0)
    else:
        prom.require(c == prom.OWNER_FIRST_CONTROL, "publisher_stabilization_producer_lineage")
    edges = [
        (
            prom.OWNER_FIRST_CONTROL,
            prom.OWNER_FIRST_P0,
            {*prom.OWNER_BOOTSTRAP_WORKFLOWS, manifest},
        ),
        (p0, p1, {manifest}),
        (p1, p2, {manifest}),
    ]
    for previous, stage, paths in edges:
        prom._owner_phase_edge(
            cast(prom.GitHubRead, git_api),
            previous,
            stage,
            paths,
            preparing=stage == prom.OWNER_FIRST_P0,
            allow_owner_ref=corrected and stage != prom.OWNER_FIRST_P0,
        )
        direct = _prometheus_repair_parent(read, stage)
        deltas = [(_publisher_tree_delta(read, direct, stage, paths), paths)]
        if direct != previous:
            deltas.append(
                (
                    _publisher_tree_delta(read, previous, direct, {".secrets.baseline"}),
                    {".secrets.baseline"},
                )
            )
        for evidence, expected in deltas:
            prom.require(
                evidence.keys() == expected
                and all(
                    old and new and old[0] == new[0] == "100644" for old, new in evidence.values()
                ),
                "publisher_stabilization_exact_producer_edge",
            )
    own = {_STABILIZATION_CHECKER, "tests/test_docker_runtime_dependency_surface.py"}
    checkpoint = p0 == _STABILIZATION_CHECKPOINT_P0
    if checkpoint:
        prom.require(p2 == _STABILIZATION_CHECKPOINT_P2, "publisher_stabilization_checkpoint_P2")
        own.update(_STABILIZATION_CHECKPOINT_BLOBS)
    final = _publisher_tree_delta(read, p2, technical, own | {".secrets.baseline"})
    prom.require(
        set(final) in (own, own | {".secrets.baseline"})
        and all(old and new and old[0] == new[0] == "100644" for old, new in final.values()),
        "publisher_stabilization_exact_producer_edge",
    )
    p2_members = {}
    if checkpoint:
        for path, expected_blob_oid in _STABILIZATION_CHECKPOINT_BLOBS.items():
            old, new = final[path]
            prom.require(
                old is not None and new is not None and new[1] == expected_blob_oid,
                "publisher_stabilization_checkpoint_blob",
            )
            if old is not None and path in _stabilization_sources():
                p2_members[path] = old[1]
    original = _publisher_source_files(
        read, prom.OWNER_FIRST_CONTROL, prom.OWNER_BOOTSTRAP_WORKFLOWS
    )
    pinned = _publisher_source_files(read, prom.OWNER_FIRST_P0, prom.OWNER_BOOTSTRAP_WORKFLOWS)
    helper = prom.PRODUCER_FILES[0]
    old_control = _publisher_source_files(read, _PROM_REPAIR_SOURCE, (helper,))[helper]
    new_control = _publisher_source_files(read, prom.OWNER_FIRST_CONTROL, (helper,))[helper]

    prom.verify_owner_bootstrap_callers(
        original, pinned, _PROM_REPAIR_SOURCE, prom.OWNER_FIRST_CONTROL, old_control, new_control
    )
    inputs = (*prom.PRODUCER_FILES, manifest)
    zero = _publisher_source_files(read, p0, inputs)
    one = _publisher_source_files(read, p1, inputs)
    prepared = prom.one_object(zero[manifest])
    ready = prom.one_object(one[manifest])
    prom.exact_data(
        prepared,
        {
            "schema": prom.IMAGE_SCHEMA,
            "phase": "source_prepared",
            "inputs": prom.declared_inputs(compiler_artifact=prom.PREVIOUS_GO),
            "candidate": None,
            "selection": None,
        },
    )
    retained = ready["inputs"]["oras"]["retained"]
    prom.validate_tool_coordinates(retained)
    tool = prom._owner_execution(retained, "tool")
    prom.require(tool is not None, "publisher_stabilization_real_tool")
    if tool is None:
        raise ValueError("publisher_stabilization_real_tool")
    for grant, files, stage in ((tool, zero, p0), (pair, one, p1)):
        digest = prom.sha(
            prom.canonical_data(
                {path: {"bytes": len(raw), "sha256": prom.sha(raw)} for path, raw in files.items()}
            )
        )
        prom.exact_data(
            grant["nomination"],
            {
                "pr": str(_STABILIZATION_PR),
                "base": _STABILIZATION_BASE,
                "control": c,
                "p0": p0,
                "source": stage,
                "source_digest": digest,
            },
        )
    prepared["inputs"]["oras"]["retained"] = retained
    prom.exact_data(ready, prepared)
    prom.exact_data(selected["inputs"], ready["inputs"])
    prom.validate_selection(selected["selection"])
    prom.validate_candidate_coordinates(selected["candidate"])
    return prom.OWNER_FIRST_CONTROL, p2, p2_members


def _stabilization_publisher_material(
    read: Callable[[str], Any], base: str, controller: str, callers: str
) -> None:
    """Verify the reviewed upstream source, one literal designation and both rendered callers."""
    from scripts.ci.prometheus_source_image import OWNER_FILELOCK_EVIDENCE, canonical_data, require

    technical = _STABILIZATION_TECHNICAL
    require(
        base == _STABILIZATION_BASE
        and re.fullmatch(_REPAIR_SHA, technical) is not None
        and _prometheus_repair_parent(read, controller) == technical
        and _prometheus_repair_parent(read, callers) == controller,
        "publisher_stabilization_designation",
    )
    initial_control, selected_head, p2_members = _stabilization_producer_chain(read, technical)
    source_paths = _stabilization_sources()
    paths = source_paths | _STABILIZATION_COMPANIONS
    delta = _publisher_tree_delta(read, base, technical, paths)
    require(delta.keys() == paths, "publisher_stabilization_complete_material")
    sources = {}
    wrappers = {
        "scripts/deploy.sh",
        "scripts/deploy_production.sh",
        "scripts/QUICK_FIX_PRODUCTION.sh",
    }
    for path, (old, new) in delta.items():
        mode = "100755" if path in wrappers else "100644"
        old_mode = old[0] if old is not None else None
        expected_old_mode = (
            None if path in {_STABILIZATION_NPM_OWNER, OWNER_FILELOCK_EVIDENCE} else mode
        )
        if old_mode != expected_old_mode or new is None or new[0] != mode:
            raise ValueError("publisher_stabilization_regular_material")
        if path in source_paths:
            sources[path] = new[1]
        elif path == _STABILIZATION_NOSEC:
            if old is None:
                raise ValueError("publisher_stabilization_nosec_coordinates")
            prior = _publisher_git_blob(read, old[1])
            updated = prior
            for previous, current in (
                (30, 31),
                (1153, 1154),
                (2973, 2983),
                (3202, 3212),
                (5290, 5373),
            ):

                def row(line: int) -> bytes:
                    return f"scripts/ci/prometheus_source_image.py:{line} remove-by=2026-12-13 ref=PR-2494\n".encode()

                require(
                    updated.splitlines(keepends=True).count(row(previous)) == 1,
                    "publisher_stabilization_nosec_coordinates",
                )
                updated = updated.replace(row(previous), row(current), 1)
            require(
                _publisher_git_blob(read, new[1]) == updated,
                "publisher_stabilization_nosec_coordinates",
            )
        elif path == ".secrets.baseline":

            def reviewed_projection(revision: str) -> bytes:
                raw = _publisher_source_files(read, revision, (path,))[path]
                oid = hashlib.sha1(
                    b"blob " + str(len(raw)).encode() + bytes(1) + raw, usedforsecurity=False
                ).hexdigest()
                return _publisher_baseline_projection(read, oid)

            require(
                reviewed_projection(initial_control)
                == _publisher_baseline_projection(read, _STABILIZATION_BASELINE)
                and _publisher_baseline_projection(read, new[1])
                == reviewed_projection(selected_head),
                "publisher_stabilization_reviewed_baseline",
            )
    require(
        # The complete P2→technical tree delta proves equality for all other source members.
        hashlib.sha256(canonical_data(sources | p2_members)).hexdigest()
        == _STABILIZATION_SOURCE_DIGEST,
        "publisher_stabilization_reviewed_sources",
    )
    _stabilization_designation_and_callers(
        read,
        base,
        technical,
        controller,
        callers,
        b'\n_STABILIZATION_TECHNICAL = ""  # pragma: allowlist secret\n',
    )


def _stabilization_designation_and_callers(
    read: Callable[[str], Any],
    base: str,
    technical: str,
    controller: str,
    callers: str,
    slot: bytes,
) -> None:
    from scripts.ci.prometheus_source_image import require

    designation = _publisher_tree_delta(read, technical, controller, {_STABILIZATION_CHECKER})
    old, new = designation.get(_STABILIZATION_CHECKER, (None, None))
    if old is None or new is None or old[0] != "100644" or new[0] != "100644":
        raise ValueError("publisher_stabilization_designation")
    prototype, selected = (_publisher_git_blob(read, entry[1]) for entry in (old, new))
    require(
        prototype.count(slot) == 1
        and prototype.replace(slot, slot.replace(b'""', b'"' + technical.encode() + b'"'))
        == selected,
        "publisher_stabilization_designation_bytes",
    )
    caller_delta = _publisher_tree_delta(read, controller, callers, _STABILIZATION_CALLERS)
    require(caller_delta.keys() == _STABILIZATION_CALLERS, "publisher_stabilization_callers")
    # Also proves the actual regular caller bytes, accepted source and stock Compose image.
    _publisher_git_inputs(read, base, controller, callers)


def _stabilization_reviewed_edge(
    read: Callable[[str], Any], parent: str, revision: str, digest: str, paths: frozenset[str]
) -> str:
    from scripts.ci.prometheus_source_image import canonical_data, require

    require(
        re.fullmatch(_REPAIR_SHA, revision) is not None
        and _prometheus_repair_parent(read, revision) == parent,
        "publisher_stabilization_successor_edge",
    )
    delta = _publisher_tree_delta(read, parent, revision, paths)
    require(
        delta.keys() == paths and hashlib.sha256(canonical_data(delta)).hexdigest() == digest,
        "publisher_stabilization_successor_delta",
    )
    return revision


def _stabilization_successor_material(
    read: Callable[[str], Any], base: str, controller: str, callers: str
) -> None:
    from scripts.ci.prometheus_source_image import require

    parent = _STABILIZATION_FIRST_W
    _stabilization_publisher_material(read, base, _STABILIZATION_FIRST_K, parent)
    for revision, digest, paths in _STABILIZATION_SUCCESSOR_EDGES:
        parent = _stabilization_reviewed_edge(read, parent, revision, digest, paths)
    reset = _STABILIZATION_SUCCESSOR_RESET
    technical = _STABILIZATION_TECH_V2
    require(
        re.fullmatch(_REPAIR_SHA, reset) is not None
        and _prometheus_repair_parent(read, reset) == parent,
        "publisher_stabilization_successor_order",
    )
    original = _publisher_tree_delta(
        read, _STABILIZATION_FIRST_K, _STABILIZATION_FIRST_W, _STABILIZATION_CALLERS
    )
    restored = _publisher_tree_delta(read, parent, reset, _STABILIZATION_CALLERS)
    require(
        restored == {path: (new, old) for path, (old, new) in original.items()},
        "publisher_stabilization_restore_callers",
    )
    # The independently designated T1 in K1 binds the entire verifier and regression bytes.
    # T1 must not contain a commitment to its own bytes or to a future Git object.
    baseline, baseline_digest = _STABILIZATION_VERIFIER_BASELINE
    _stabilization_reviewed_edge(
        read, reset, baseline, baseline_digest, frozenset({".secrets.baseline"})
    )
    _stabilization_verifier_successor(
        read,
        base,
        baseline,
        technical,
        controller,
        callers,
        b'\n_STABILIZATION_TECH_V2 = ""  # pragma: allowlist secret\n',
    )


def _stabilization_excon_material(
    read: Callable[[str], Any], base: str, controller: str, callers: str
) -> None:
    from scripts.ci.prometheus_source_image import require

    prior_k, prior_w = _STABILIZATION_PRIOR_K, _STABILIZATION_PRIOR_W
    _stabilization_successor_material(read, base, prior_k, prior_w)
    parent = prior_w
    for revision, digest, paths in _STABILIZATION_EXCON_EDGES:
        parent = _stabilization_reviewed_edge(read, parent, revision, digest, paths)
    # The first edge reverses the entire original two-template render in addition
    # to the six independently reviewed Excon and Caddy inputs.
    templates = tuple(sorted(_STABILIZATION_CALLERS))
    restored = _STABILIZATION_EXCON_EDGES[0][0]
    require(
        _publisher_source_files(read, prior_k, templates)
        == _publisher_source_files(read, restored, templates),
        "publisher_stabilization_restore_callers",
    )
    _stabilization_verifier_successor(
        read,
        base,
        parent,
        _STABILIZATION_TECH_V3,
        controller,
        callers,
        b'\n_STABILIZATION_TECH_V3 = ""  # pragma: allowlist secret\n',
        libzstd_doc_edit=True,
    )


def _stabilization_verifier_successor(
    read: Callable[[str], Any],
    base: str,
    parent: str,
    technical: str,
    controller: str,
    callers: str,
    slot: bytes,
    *,
    libzstd_doc_edit: bool = False,
) -> None:
    from scripts.ci.prometheus_source_image import require

    require(
        _prometheus_repair_parent(read, technical) == parent
        and _prometheus_repair_parent(read, controller) == technical
        and _prometheus_repair_parent(read, callers) == controller,
        "publisher_stabilization_successor_order",
    )
    paths = _STABILIZATION_SUCCESSOR_VERIFIER_PATHS
    if libzstd_doc_edit:
        paths |= {_STABILIZATION_LIBZSTD_DOC}
    verifier = _publisher_tree_delta(read, parent, technical, paths)
    if libzstd_doc_edit:
        require(
            verifier.pop(_STABILIZATION_LIBZSTD_DOC, None) == _STABILIZATION_LIBZSTD_DOC_EDIT,
            "publisher_stabilization_libzstd_doc_edit",
        )
    require(
        verifier.keys() == _STABILIZATION_SUCCESSOR_VERIFIER_PATHS
        and all(old and new and old[0] == new[0] == "100644" for old, new in verifier.values()),
        "publisher_stabilization_successor_verifier",
    )
    _stabilization_designation_and_callers(read, base, technical, controller, callers, slot)


def _stabilization_maintained_material(
    read: Callable[[str], Any],
    base: str,
    controller: str,
    callers: str,
    *,
    compress_fixed: bool = False,
) -> None:
    from types import SimpleNamespace
    from typing import cast

    from scripts.ci import prometheus_source_image as prom

    if compress_fixed:
        _stabilization_reader_material(read, base, prom._OWNER_K8, prom._OWNER_W8)
        selected = _STABILIZATION_TECH_V9
        slot = b'\n_STABILIZATION_TECH_V9 = ""  # pragma: allowlist secret\n'
    else:
        _stabilization_excon_material(read, base, _STABILIZATION_EXCON_K, _STABILIZATION_EXCON_W)
        selected = _STABILIZATION_TECH_V4
        slot = b'\n_STABILIZATION_TECH_V4 = ""  # pragma: allowlist secret\n'
    raw = _publisher_source_files(read, selected, (prom.MANIFEST_PATH,))[prom.MANIFEST_PATH]
    manifest = prom.one_object(raw)
    prom.require(manifest["phase"] == "candidate_selected", "publisher_maintained_selected_phase")
    if compress_fixed:
        prom.exact_data(manifest["inputs"]["source"]["derived_locks"], prom.COMPRESS_FIXED_LOCKS)
    tool = manifest["inputs"]["oras"]["retained"]
    candidate = manifest["candidate"]
    prom.validate_tool_coordinates(tool)
    prom.validate_candidate_coordinates(candidate)
    prom.validate_selection(manifest["selection"])
    tool_execution = prom._owner_execution(tool, "tool")
    pair_execution = prom._owner_execution(candidate["producer"], "pair")
    if tool_execution is None or pair_execution is None:
        raise ValueError("publisher_maintained_owner_outputs")
    pair = pair_execution["nomination"]
    p0, p1, producer = pair["p0"], pair["source"], pair["control"]
    expected_tool = tool_execution["nomination"]
    prom.require(
        pair["pr"] == "2513"
        and pair["base"] == base
        and {key: pair[key] for key in ("pr", "base", "control", "p0")}
        == {key: expected_tool[key] for key in ("pr", "base", "control", "p0")}
        and expected_tool["source"] == tool["source_head"] == tool_execution["executor_head"] == p0
        and candidate["producer"]["source_head"] == pair_execution["executor_head"] == p1
        and pair_execution["executor_ref"]
        == tool_execution["executor_ref"]
        == prom.OWNER_BOOTSTRAP_REF,
        "publisher_maintained_owner_bindings",
    )
    prefix = "/repos/" + CADDY_REPOSITORY

    def load_files(revision: str, paths: tuple[str, ...]) -> dict[str, bytes]:
        leaf_mode = "100755" if paths == prom.OWNER_BOOTSTRAP_DEPLOY_WRAPPERS else "100644"
        return _publisher_source_files(read, revision, paths, leaf_mode=leaf_mode)

    git_api = cast(
        prom.GitHubRead,
        SimpleNamespace(
            json=lambda endpoint: read(endpoint.removeprefix(prefix)),
            owner_control_files=load_files,
            source_files=load_files,
        ),
    )
    if compress_fixed:
        prom.verify_owner_compress_bootstrap(git_api, producer, p0)
    else:
        prom.verify_owner_fourth_bootstrap(git_api, producer, p0)
    for older, newer in ((p0, p1), (p1, selected)):
        prom._owner_phase_edge(git_api, older, newer, {prom.MANIFEST_PATH}, allow_owner_ref=True)
    prom.require(
        _prometheus_repair_parent(read, controller) == selected
        and _prometheus_repair_parent(read, callers) == controller,
        "publisher_maintained_designation_order",
    )
    _stabilization_designation_and_callers(
        read,
        base,
        selected,
        controller,
        callers,
        slot,
    )


def _stabilization_final_head(read: Callable[[str], Any], callers: str, pr: dict[str, Any]) -> None:
    from scripts.ci.prometheus_source_image import require

    final = pr["head"]["sha"]
    if final != callers:
        mapping = f"docs/review/PR_{pr['number']}_FIXED_MAPPING.md"
        require(
            _prometheus_repair_parent(read, final) == callers,
            "publisher_stabilization_mapping_only",
        )
        _, leaf = _publisher_tree_delta(read, callers, final, {mapping}).get(mapping, (None, None))
        require(leaf is not None and leaf[0] == "100644", "publisher_stabilization_mapping_only")


def _stabilization_reviewed_caller_reset(
    read: Callable[[str], Any],
    prior_k: str,
    prior_w: str,
    edges: tuple[tuple[str, str, frozenset[str]], ...],
    diagnostic: str,
) -> str:
    """Rebuild the inspected prefix and require the incumbent caller templates."""
    from scripts.ci.prometheus_source_image import require

    parent = prior_w
    for revision, digest, paths in edges:
        parent = _stabilization_reviewed_edge(read, parent, revision, digest, paths)
    templates = tuple(sorted(_STABILIZATION_CALLERS))
    require(
        _publisher_source_files(read, prior_k, templates)
        == _publisher_source_files(read, parent, templates),
        diagnostic,
    )
    return parent


def _stabilization_scanner_material(
    read: Callable[[str], Any], base: str, controller: str, callers: str
) -> None:
    prior_k, prior_w = _STABILIZATION_SCANNER_PRIOR_K, _STABILIZATION_SCANNER_PRIOR_W
    _stabilization_maintained_material(read, base, prior_k, prior_w)
    parent = _stabilization_reviewed_caller_reset(
        read,
        prior_k,
        prior_w,
        _STABILIZATION_SCANNER_EDGES,
        "publisher_stabilization_scanner_restore_callers",
    )
    _stabilization_verifier_successor(
        read,
        base,
        parent,
        _STABILIZATION_TECH_V5,
        controller,
        callers,
        b'\n_STABILIZATION_TECH_V5 = ""  # pragma: allowlist secret\n',
    )


def _stabilization_budget_material(
    read: Callable[[str], Any], base: str, controller: str, callers: str
) -> None:
    prior_k, prior_w = _STABILIZATION_BUDGET_PRIOR_K, _STABILIZATION_BUDGET_PRIOR_W
    _stabilization_scanner_material(read, base, prior_k, prior_w)
    parent = _stabilization_reviewed_caller_reset(
        read,
        prior_k,
        prior_w,
        _STABILIZATION_BUDGET_EDGES,
        "publisher_stabilization_budget_restore_callers",
    )
    _stabilization_verifier_successor(
        read,
        base,
        parent,
        _STABILIZATION_TECH_V6,
        controller,
        callers,
        b'\n_STABILIZATION_TECH_V6 = ""  # pragma: allowlist secret\n',
    )


def _stabilization_compress_material(
    read: Callable[[str], Any], base: str, controller: str, callers: str
) -> None:
    prior_k, prior_w = _STABILIZATION_COMPRESS_PRIOR_K, _STABILIZATION_COMPRESS_PRIOR_W
    _stabilization_budget_material(read, base, prior_k, prior_w)
    parent = _stabilization_reviewed_caller_reset(
        read,
        prior_k,
        prior_w,
        _STABILIZATION_COMPRESS_EDGES,
        "publisher_stabilization_compress_restore_callers",
    )
    _stabilization_verifier_successor(
        read,
        base,
        parent,
        _STABILIZATION_TECH_V7,
        controller,
        callers,
        b'\n_STABILIZATION_TECH_V7 = ""  # pragma: allowlist secret\n',
    )


def _stabilization_reader_material(
    read: Callable[[str], Any], base: str, controller: str, callers: str
) -> None:
    prior_k, prior_w = _STABILIZATION_READER_PRIOR_K, _STABILIZATION_READER_PRIOR_W
    _stabilization_compress_material(read, base, prior_k, prior_w)
    parent = _stabilization_reviewed_caller_reset(
        read,
        prior_k,
        prior_w,
        _STABILIZATION_READER_EDGES,
        "publisher_stabilization_reader_restore_callers",
    )
    _stabilization_verifier_successor(
        read,
        base,
        parent,
        _STABILIZATION_TECH_V8,
        controller,
        callers,
        b'\n_STABILIZATION_TECH_V8 = ""  # pragma: allowlist secret\n',
    )


def _stabilization_caddy_recovery_material(
    read: Callable[[str], Any], base: str, controller: str, callers: str
) -> None:
    from scripts.ci.prometheus_source_image import require

    prior_k, prior_w = _STABILIZATION_RECOVERY_K9, _STABILIZATION_RECOVERY_W9
    _stabilization_maintained_material(read, base, prior_k, prior_w, compress_fixed=True)
    require(bool(_STABILIZATION_RECOVERY_EDGES), "publisher_stabilization_recovery_edges")
    parent = _stabilization_reviewed_caller_reset(
        read,
        prior_k,
        prior_w,
        _STABILIZATION_RECOVERY_EDGES[:1],
        "publisher_stabilization_recovery_restore_callers",
    )
    for revision, digest, paths in _STABILIZATION_RECOVERY_EDGES[1:]:
        parent = _stabilization_reviewed_edge(read, parent, revision, digest, paths)
    _stabilization_verifier_successor(
        read,
        base,
        parent,
        _STABILIZATION_TECH_V10,
        controller,
        callers,
        b'\n_STABILIZATION_TECH_V10 = ""  # pragma: allowlist secret\n',
    )


def _stabilization_workflow_guard_material(
    read: Callable[[str], Any], base: str, controller: str, callers: str
) -> None:
    from scripts.ci.prometheus_source_image import require

    prior_k, prior_w = _STABILIZATION_GUARD_K10, _STABILIZATION_GUARD_W10
    _stabilization_caddy_recovery_material(read, base, prior_k, prior_w)
    require(bool(_STABILIZATION_GUARD_EDGES), "publisher_stabilization_guard_edges")
    parent = _stabilization_reviewed_caller_reset(
        read,
        prior_k,
        prior_w,
        _STABILIZATION_GUARD_EDGES,
        "publisher_stabilization_guard_restore_callers",
    )
    _stabilization_verifier_successor(
        read,
        base,
        parent,
        _STABILIZATION_TECH_V11,
        controller,
        callers,
        b'\n_STABILIZATION_TECH_V11 = ""  # pragma: allowlist secret\n',
    )


def _stabilization_alertmanager_material(
    read: Callable[[str], Any], base: str, controller: str, callers: str
) -> None:
    """Bind both the published preparation and real selection to the prior approved callers."""
    from scripts.ci.prometheus_source_image import require

    _stabilization_workflow_guard_material(read, base, _STABILIZATION_AM_K11, _STABILIZATION_AM_W11)
    parent = _STABILIZATION_AM_W11
    reviewed = [revision for revision, _, _ in _STABILIZATION_AM_EDGES]
    require(
        reviewed.count(_STABILIZATION_AM_SOURCE) == 1 and reviewed[-1] != _STABILIZATION_AM_SOURCE,
        "publisher_stabilization_AM_preparation_and_selection",
    )
    for child, digest, paths in _STABILIZATION_AM_EDGES:
        parent = _stabilization_reviewed_edge(read, parent, child, digest, paths)
    _stabilization_verifier_successor(
        read,
        base,
        parent,
        _STABILIZATION_TECH_V12,
        controller,
        callers,
        b'\n_STABILIZATION_TECH_V12 = ""  # pragma: allowlist secret\n',
    )


_AM_READER_TEST = "tests/test_alertmanager_compress_publication.py"
_AM_READER_BRANCH = "codex/caddy-retained-ordinary-consumer"
_GO_REPAIR_BASE = (
    "81500b693bc4e7b7186829182e49712a0dc6a33a"  # pragma: allowlist secret - verified Git base
)
_GO_REPAIR_AM_SOURCE = (
    "54dc9d25d821a70a9e667bc5f420336d9ee9b47e"  # pragma: allowlist secret - verified Q/S/C source
)
_GO_REPAIR_AM_ACCEPTED_SHA256 = "eae8d9bbaca608384cd955bb1050faa95318c9d42df51e3023bebc5578e18ccc"  # pragma: allowlist secret - verified producer declaration
_GO_REPAIR_TECHNICAL = "6633f21e1ba8de70eb4639ec5899f816715d4f14"  # pragma: allowlist secret
_GO_REPAIR_AM_INPUTS: dict[str, tuple[str, str, str]] = {
    "qualification": ("50035475499", "17107860381", _GO_REPAIR_AM_SOURCE),
    "support": ("50036894860", "17106228256", _GO_REPAIR_AM_SOURCE),
    "candidate": ("50038304182", "17110447930", _GO_REPAIR_AM_SOURCE),
}
_GO_REPAIR_AM_ARCHIVES = {
    "q": (
        "154243863010",
        "sha256:def58b2c66ae43b6aa29b76c88f97733c01c41c28afe85f1752913eadbfbcab7",
    ),
    "s": (
        "154248767596",
        "sha256:526352e6cd098cdf663e965862866c4fbb4eac6b28cc3eea9e00556aadb30618",
    ),
    "c": (
        "154253578466",
        "sha256:e971c5af974623e34d6d1f33db20fc2af5d6f0c45f4b2ed2d6a5235367ad5a03",
    ),
}
_AM_READER_TEST_EDIT = (
    (
        "100644",
        "05004ac90766428caf7a290be3a875364970b8db",  # pragma: allowlist secret - public Git blob
    ),
    (
        "100644",
        "debbb34fed8a7ee6344ebc4a6e348196c126b341",  # pragma: allowlist secret - public Git blob
    ),
)


# The checker and its own regression file stay in the complete authenticated
# tree. Caller substitutions, the query fixture and the baseline have separate proofs.
_COMPILER_REPAIR_BLOBS: dict[str, tuple[str | None, str]] = {
    ".github/workflows/frontend-ci.yml": (
        "21bcf5dcdaccea10081fdec7470ad9f297c63d75",  # pragma: allowlist secret - public Git blob
        "2c8c4bcd34b3821333671944185d59a4585de90a",  # pragma: allowlist secret - public Git blob
    ),
    "AGENTS.md": (
        "1f5dcf3bdda04abf053f1e9940ef39965c7ed928",  # pragma: allowlist secret - public Git blob
        "3a44bffebcec4157eb97e8fe4da7a0f324d70395",  # pragma: allowlist secret - public Git blob
    ),
    "Dockerfile": (
        "94236b52cc4043c78fbb800007e33ae2e57f6038",  # pragma: allowlist secret - public Git blob
        "c238ebb7bc96863df182065ceddb69bdeac23a77",  # pragma: allowlist secret - public Git blob
    ),
    "docs/security/CVE-2026-150246-shadow.md": (
        None,
        "b90f640d9e9697be7ef1aba3a97b75689d92b7b2",  # pragma: allowlist secret - public Git blob
    ),
    "docs/security/CVE-2026-91094-dpkg.md": (
        None,
        "69cc913d98004fa8597d50e3fa524fe2c20522c8",  # pragma: allowlist secret - public Git blob
    ),
    "scripts/AGENTS.md": (
        "e4b771ea34f16bcd2497ef0f622fdbb5b7b87914",  # pragma: allowlist secret - public Git blob
        "c8a3b831f581f3d6a304c576613527da3bd470b8",  # pragma: allowlist secret - public Git blob
    ),
    "scripts/QUICK_FIX_PRODUCTION.sh": (
        "3bdb423ddaa01a60bb67524e7b8d41772ed7c614",  # pragma: allowlist secret - public Git blob
        "a791852cfcfbecbc39175e1cdecdd628818236c6",  # pragma: allowlist secret - public Git blob
    ),
    "scripts/ci/caddy_compiler/promote.py": (
        "75b21b543d3e318309fc9042192f13434c10c93d",  # pragma: allowlist secret - public Git blob
        "99a98023ef4791cdf71a225c986f8f6d9eafe2b7",  # pragma: allowlist secret - public Git blob
    ),
    "scripts/ci/check_trivy_ignore_policy_native.py": (
        "2c741b3317849b74720b9c4832fea75beef262ce",  # pragma: allowlist secret - public Git blob
        "d879d53f6039c1af2ac995f5c5d69800aeae22ab",  # pragma: allowlist secret - public Git blob
    ),
    "scripts/ci/fetch_docker_source_artifacts.py": (
        "c981cb3fb604d9b62a66765c5cae7721c430574a",  # pragma: allowlist secret - public Git blob
        "c847729a189c8d733fbad8cea5073877ffe368df",  # pragma: allowlist secret - public Git blob
    ),
    "scripts/ci/prometheus_source_image.py": (
        "6af4c12bb7e81d1e8aecbe22acc24245e99ca1c7",  # pragma: allowlist secret - public Git blob
        "3fc0474e60967b746043ea643ca7cbfe63d419d4",  # pragma: allowlist secret - public Git blob
    ),
    "scripts/deploy.sh": (
        "633a2e6e9ec94ecb7c1b11cebae695ea93a801ce",  # pragma: allowlist secret - public Git blob
        "edd6cf3fc649df1cab2f1bc8d302f35b58ceb54a",  # pragma: allowlist secret - public Git blob
    ),
    "scripts/deploy_production.sh": (
        "8a0a29fa03ad7dd5dae69958450cc2a8bbab2cb0",  # pragma: allowlist secret - public Git blob
        "2418d16ca28bb21ee5d68e92856f0a11222e2252",  # pragma: allowlist secret - public Git blob
    ),
    "tests/fixtures/check_trivy_bookworm_backport.py": (
        "31208f628a16fa03e905bcef8219f222a585ba20",  # pragma: allowlist secret - public Git blob
        "8b5d2a66918690e462db5104398b14fe4cf92f2b",  # pragma: allowlist secret - public Git blob
    ),
    "tests/test_caddy_compiler_promotion.py": (
        "e5bbe74eb2c6b5b759382337743df18b88fff8a7",  # pragma: allowlist secret - public Git blob
        "0b3594638282f42244f95fdec16c99428b2f36e4",  # pragma: allowlist secret - public Git blob
    ),
    "tests/test_caddy_deploy_provenance.py": (
        "90b7c3a4810503256b03deb899ceee9f5af3f5c6",  # pragma: allowlist secret - public Git blob
        "ce830cf1529959e369853be8d3e58a7cc3c46cc7",  # pragma: allowlist secret - public Git blob
    ),
    "tests/test_cd_workflow_production_deploy_gate.py": (
        "23dc1998bd18dbf46fe918673214cde2a914a9eb",  # pragma: allowlist secret - public Git blob
        "0ca5cb7be1af714d949d9d57ce056893b8f71cb7",  # pragma: allowlist secret - public Git blob
    ),
    "tests/test_deploy_contract_scripts.py": (
        "522b61ad7bf7ce0af0b97bf5eebe2f3edc189d49",  # pragma: allowlist secret - public Git blob
        "afa8db5f66737e9d5c65e16b76822ffed147b253",  # pragma: allowlist secret - public Git blob
    ),
    "tests/test_docker_workflow_build_path_contract.py": (
        "67813f099ba6800bd0238ba07f485dc33f5b9728",  # pragma: allowlist secret - public Git blob
        "fd172ec424bec61e2eff706626992c0845320d70",  # pragma: allowlist secret - public Git blob
    ),
    "tests/test_prometheus_source_image.py": (
        "c8bb276d7eddd7c8e6ec3eeee38d0a2addd3b288",  # pragma: allowlist secret - public Git blob
        "e2d93148bbc9f8a671eac11ff9fcd844d0abdd1e",  # pragma: allowlist secret - public Git blob
    ),
    "tests/test_trivy_ignore_policy_expiry.py": (
        "29ee224b231c23bd37dcd06dbd50888daacdcc65",  # pragma: allowlist secret - public Git blob
        "7dbce09ea742fcd4cd86c75d9e9aa6a87e3c5613",  # pragma: allowlist secret - public Git blob
    ),
    "tests/test_vip_coverage_97_final.py": (
        "0bff7d0253ed76e8ba0d9322d6ed8451bc2c1080",  # pragma: allowlist secret - public Git blob
        "3d936f8705b7d45d9c3a3a86e121e99d1b0366d1",  # pragma: allowlist secret - public Git blob
    ),
    "trivy/ignore-policy.rego": (
        "09e5eacf7584d28206aaea8efb15857b77aa0e11",  # pragma: allowlist secret - public Git blob
        "ccb2643286bc89ea35a04af14164892cf663c76f",  # pragma: allowlist secret - public Git blob
    ),
}
# Keep the older query-only receiver and its pin-only W disjoint. A change to
# any additional protected path selects the complete compiler/security delta.
_COMPILER_REPAIR_PATHS = (_COMPILER_REPAIR_BLOBS.keys() - _PUBLISHER_REPAIR_FILES) | {
    "tests/test_deploy_contract_scripts.py",
}
_COMPILER_RECOVERY_BLOCK = (
    "8f9aea26139d92ac6632d853d282162fd07cc1680fd684f5b3007bcf7d97270f",  # pragma: allowlist secret - public CD block SHA-256
    "e5d7a9e910d842333692df813761e317966d2965fbff4a8e8d17fbb8d2d4d7c0",  # pragma: allowlist secret - public CD block SHA-256
)


# The prior #2508 attempt remains immutable. A different controller may be
# selected only after review of the full replacement tree and both exact calls.
_GO_REPAIR_PATHS = frozenset(
    {
        "scripts/ci/caddy_compiler/retained.py",
        "docs/security/CVE-2026-124747-busybox.md",
        *_COMPILER_REPAIR_BLOBS,
        _STABILIZATION_CHECKER,
        *_STABILIZATION_CALLERS,
        ".github/workflows/build.yml",
        ".github/workflows/nightly-tests.yml",
        ".secrets.baseline",
        "deploy/docker-compose.production.selfhosted.yaml",
        "deploy/docker-compose.production.yaml",
        "deploy/docker-compose.staging.yaml",
        "deploy/prometheus/image-manifest.json",
        "docs/deploy/STAGING.md",
        "docs/roadmap/BACKLOG_LEDGER.md",
        "docs/security/CVE-2026-97044-go.md",
        "docs/security/CVE-2026-97047-go.md",
        "docs/security/CVE-2026-97048-go.md",
        "docs/security/CVE-2026-97049-go.md",
        "docs/security/CVE-2026-97050-go.md",
        "docs/security/CVE-2026-97053-go.md",
        "frontend/AGENTS.md",
        "frontend/Dockerfile.caddy-spa",
        "scripts/ci/caddy_compiler/Dockerfile",
        "scripts/ci/caddy_compiler/payload.pinned",
        "scripts/ci/caddy_compiler/produce.sh",
        "scripts/ci/caddy_compiler/repair.sh",
        "scripts/ops/staging_runtime_diagnostics.py",
        "tests/guards/fixtures/nosec_policy_allowlist.txt",
        "tests/guards/test_subprocess_uses_absolute_binaries.py",
        "tests/helpers/prometheus_control.py",
        "tests/test_alertmanager_compress_admission.py",
        "tests/test_alertmanager_compress_controls.py",
        "tests/test_alertmanager_compress_publication.py",
        "tests/test_alertmanager_compress_qualification.py",
        "tests/test_alertmanager_compress_reader.py",
        "tests/test_ci_workflow_pr_size_governance_contract.py",
        "tests/test_docker_runtime_dependency_surface.py",
        "tests/test_legacy_growth_guard.py",
        "tests/test_notify_premium_alias_checkpoint_failure.py",
        "tests/test_staging_runtime_diagnostics.py",
    }
)
_GO_REPAIR_DELTA_SHA256 = (
    "c8513a4957d5c034126f2373b5e78e836ec23da2c5d5eb89268c69845dfc4545"  # pragma: allowlist secret
)


# The #2507 base is the #2508 squash. Only the authenticated post-selection
# material and its direct designation and caller children can authorize reads.
_OTEL_REPAIR_BRANCH = "codex/obs2a-rolling-staging-30d"
_OTEL_REPAIR_BASE = (
    "8573a3f022db1b3599721a2cf26e9d6002ec76e3"  # pragma: allowlist secret - #2508 squash
)
_OTEL_REPAIR_TECHNICAL = "f6ca54dace241ff0b85bd8e32746ed742fc332d4"  # pragma: allowlist secret
_OTEL_REPAIR_DELTA_SHA256 = "a4aa702c96db06a162a50cbca32d2809e4b041e9be398875bdc29557f5d8034a"  # pragma: allowlist secret - public Git object set digest
_OTEL_REPAIR_AM_SOURCE = "3b9d5c698e2da9394d2b419909b6a3235dfdc472"
_OTEL_REPAIR_AM_ACCEPTED_SHA256 = "d3a88597bc1c095d9fa5b6a50d111eeadce73a82dc4865a97f7b41868e5ceab7"
_OTEL_REPAIR_AM_INPUTS: dict[str, tuple[str, str, str]] = {
    "qualification": (
        "50590705506",
        "17351717916",
        "3b9d5c698e2da9394d2b419909b6a3235dfdc472",
    ),
    "support": (
        "50591193160",
        "17351677286",
        "3b9d5c698e2da9394d2b419909b6a3235dfdc472",
    ),
    "candidate": (
        "50591545606",
        "17352573065",
        "3b9d5c698e2da9394d2b419909b6a3235dfdc472",
    ),
}
_OTEL_REPAIR_AM_ARCHIVES: dict[str, tuple[str, str]] = {
    "q": (
        "156103810899",
        "sha256:93fd5374f0c8837a6418509dfd56a56f74da38c183736dd82b4aae0777a6605c",
    ),
    "s": (
        "156105311329",
        "sha256:93904406f72a8089326f3499509572e5c945206dc089c5f60488e39655668f0b",
    ),
    "c": (
        "156106366563",
        "sha256:461893089f5055df3dec626710843a57e064ea4f400636ab72374578d3025217",
    ),
}
_OTEL_REPAIR_PATHS = frozenset(
    {
        ".devcontainer/Dockerfile",
        ".dockerignore",
        ".github/workflows/build.yml",
        ".github/workflows/cd.yml",
        ".github/workflows/ci.yml",
        ".github/workflows/frontend-ci.yml",
        ".github/workflows/nightly-tests.yml",
        ".pre-commit-config.yaml",
        ".secrets.baseline",
        "Dockerfile",
        "Makefile",
        "RUNBOOK_AGENT.md",
        "deploy/AGENTS.md",
        "deploy/docker-compose.production.selfhosted.yaml",
        "deploy/docker-compose.production.yaml",
        "deploy/docker-compose.staging.yaml",
        "deploy/postgres-pgvector/Containerfile",
        "deploy/postgres-pgvector/builder-apk-index.tar.gz",
        "deploy/postgres-pgvector/builder-apk-inputs.tsv",
        "deploy/postgres-pgvector/image-manifest.json",
        "deploy/prometheus/image-manifest.json",
        "docs/deploy/OPERATIONAL_SIGNALS.md",
        "docs/deploy/STAGING.md",
        "docs/dev/REMOTE_DEVELOPMENT.md",
        "docs/roadmap/BACKLOG_LEDGER.md",
        "docs/security/CVE-2026-128085-otel.md",
        "docs/security/CVE-2026-84445-alertmanager.md",
        "docs/security/MAIN_RECOVERY_1_CONTAINER_PUBLICATION.md",
        "docs/security/PYTHON_STABILIZATION_2026_10.md",
        "frontend/Dockerfile.caddy-spa",
        "scripts/AGENTS.md",
        "scripts/QUICK_FIX_PRODUCTION.sh",
        "scripts/ci/check_docker_runtime_dependency_surface.py",
        "scripts/ci/fetch_docker_source_artifacts.py",
        "scripts/ci/prepare_prometheus_control.py",
        "scripts/ci/prometheus_source_image.py",
        "scripts/deploy.sh",
        "scripts/deploy_production.sh",
        "scripts/dev_shell.sh",
        "scripts/ops/notify_premium_alias_checkpoint_failure.py",
        "scripts/ops/ops_context_report.py",
        "scripts/ops/staging_runtime_diagnostics.py",
        "scripts/verify_premium_alias_telemetry.py",
        "tests/guards/fixtures/nosec_policy_allowlist.txt",
        "tests/helpers/prometheus_control.py",
        "tests/test_alertmanager_compress_admission.py",
        "tests/test_alertmanager_compress_controls.py",
        "tests/test_alertmanager_compress_publication.py",
        "tests/test_alertmanager_compress_qualification.py",
        "tests/test_alertmanager_compress_reader.py",
        "tests/test_caddy_deploy_provenance.py",
        "tests/test_cd_workflow_production_deploy_gate.py",
        "tests/test_ci_workflow_pr_size_governance_contract.py",
        "tests/test_deploy_contract_scripts.py",
        "tests/test_devcontainer_foundation.py",
        "tests/test_docker_runtime_dependency_surface.py",
        "tests/test_docker_workflow_build_path_contract.py",
        "tests/test_install_locked_python_requirements.py",
        "tests/test_notify_premium_alias_checkpoint_failure.py",
        "tests/test_pgvector_attestations.py",
        "tests/test_pgvector_compat.py",
        "tests/test_premium_alias_telemetry_verifier.py",
        "tests/test_prepare_prometheus_control.py",
        "tests/test_prometheus_source_image.py",
        "tests/test_python_supply_chain_controls.py",
        "tests/test_staging_runtime_diagnostics.py",
    }
)


# The staging repair keeps the #2507 producer and changes only its consumers.
_OPS_REPAIR_BASE = (
    "1bdcd7fc0fb91cb7b2726f923169fc00760b697a"  # pragma: allowlist secret - public squash
)
_OPS_REPAIR_BRANCH = "codex/ops03a-staging-dispatch"
_OPS_REPAIR_TECHNICAL = "4541a204c2291653497de908495a005ecd4d8d6f"  # pragma: allowlist secret
_OPS_REPAIR_DELTA_SHA256 = "9bd61692a12ac7d5a3a56e57f1c2a552de4539ba0b796300dbc4e0f208d3d703"  # pragma: allowlist secret - reviewed Git objects
_OPS_REPAIR_PATHS = frozenset(
    {
        ".github/workflows/cd.yml",
        ".github/workflows/ci.yml",
        ".github/workflows/staging-manual.yml",
        ".pre-commit-config.yaml",
        ".secrets.baseline",
        ".trivyignore",
        "AGENTS.md",
        "Dockerfile",
        "constraints.txt",
        "deploy/AGENTS.md",
        "docs/deploy/STAGING.md",
        "docs/roadmap/BACKLOG_LEDGER.md",
        "docs/security/CVE-2025-6020-pam.md",
        "docs/security/CVE-2026-137940-pillow-backport.md",
        "docs/security/CVE-2026-146838-glibc.md",
        "docs/security/PR_2523_ES_TOOLKIT.md",
        "docs/security/PR_2523_RUBYZIP.md",
        "frontend/package-lock.json",
        "ios/Gemfile",
        "ios/Gemfile.lock",
        "requirements-ci-lite.in",
        "requirements-ci-lite.txt",
        "requirements-dev.in",
        "requirements-dev.txt",
        "requirements-docker-runtime.in",
        "requirements-docker-runtime.txt",
        "requirements-lock.txt",
        "requirements-rag-vector-cpu.txt",
        "requirements-rag-vector.txt",
        "requirements.in",
        "requirements.txt",
        "scripts/AGENTS.md",
        "scripts/ci/audit_fastembed_compat.py",
        "scripts/ci/build_pillow_backport.py",
        "scripts/ci/check_docker_runtime_dependency_surface.py",
        "scripts/ci/check_private_python_proxy_health.py",
        "scripts/ci/check_rubyzip_fastlane.rb",
        "scripts/ci/check_trivy_ignore_policy_native.py",
        "scripts/ci/compile_locked_python_requirements.py",
        "scripts/ci/fetch_docker_source_artifacts.py",
        "scripts/ci/install_locked_python_requirements.py",
        "scripts/ci/prepare_prometheus_control.py",
        "scripts/ci_pip_audit.sh",
        "scripts/deploy.sh",
        "scripts/deploy_production.sh",
        "scripts/hooks/frontend_tests.sh",
        "scripts/ops/run_manual_staging.sh",
        "scripts/ops/staging_runtime_diagnostics.py",
        "scripts/ops/verify_staging_dispatch.py",
        "scripts/run-backend-tests-pre-commit.sh",
        "tests/fixtures/check_trivy_bookworm_backport.py",
        "tests/guards/test_security_devtooling_regression_guards.py",
        "tests/helpers/prometheus_control.py",
        "tests/test_agent_docs_registry_guard.py",
        "tests/test_alertmanager_compress_controls.py",
        "tests/test_caddy_deploy_provenance.py",
        "tests/test_ci_workflow_pr_size_governance_contract.py",
        "tests/test_conftest_line58.py",
        "tests/test_dependency_security_guard.py",
        "tests/test_deploy_contract_scripts.py",
        "tests/test_docker_runtime_dependency_surface.py",
        "tests/test_docker_workflow_build_path_contract.py",
        "tests/test_frontend_dependency_guards.py",
        "tests/test_manual_staging_dispatch.py",
        "tests/test_pillow_backport.py",
        "tests/test_pre_commit_hook_python_resolver.py",
        "tests/test_private_python_proxy_workflow_contract.py",
        "tests/test_python_supply_chain_controls.py",
        "tests/test_rubyzip_fastlane.rb",
        "tests/test_staging_manual_workflow.py",
        "tests/test_staging_runtime_diagnostics.py",
        "tests/test_trivy_ignore_policy_expiry.py",
        "trivy/ignore-policy.rego",
    }
)


def _otel_repair_pr(pr: dict[str, Any]) -> bool:
    """A partial match must not enter the historical or ordinary receiver path."""
    from scripts.ci.prometheus_source_image import require

    number, branch = pr.get("number"), pr["head"]["ref"]
    if number != 2507 and branch != _OTEL_REPAIR_BRANCH:
        return False
    require(
        type(number) is int and number == 2507 and branch == _OTEL_REPAIR_BRANCH,
        "publisher_2507_reader_identity",
    )
    return True


def _go_repair_material(
    read: Callable[[str], Any], base: str, controller: str, callers: str, pr: dict[str, Any]
) -> None:
    """Verify the designated post-selection commit and its only two permitted successors."""
    from scripts.ci.prometheus_source_image import canonical_data, require

    if pr["head"]["ref"] == _OPS_REPAIR_BRANCH:
        technical = _OPS_REPAIR_TECHNICAL
        paths = _OPS_REPAIR_PATHS
        expected_digest = _OPS_REPAIR_DELTA_SHA256
        slot = b'\n_OPS_REPAIR_TECHNICAL = ""  # pragma: allowlist secret\n'
        diagnostic = "publisher_ops_designated"
        require(
            base == _OPS_REPAIR_BASE and type(pr["number"]) is int and pr["number"] > 2507,
            diagnostic + "_chain",
        )
    elif _otel_repair_pr(pr):
        technical = _OTEL_REPAIR_TECHNICAL
        paths = _OTEL_REPAIR_PATHS
        expected_digest = _OTEL_REPAIR_DELTA_SHA256
        slot = b'\n_OTEL_REPAIR_TECHNICAL = ""  # pragma: allowlist secret\n'
        diagnostic = "publisher_2507_designated"
        require(base == _OTEL_REPAIR_BASE, diagnostic + "_chain")
    else:
        technical = _GO_REPAIR_TECHNICAL
        paths = _GO_REPAIR_PATHS
        expected_digest = _GO_REPAIR_DELTA_SHA256
        slot = b'\n_GO_REPAIR_TECHNICAL = ""  # pragma: allowlist secret\n'
        diagnostic = "publisher_2508_designated"
        require(
            type(pr.get("number")) is int
            and pr["number"] == 2508
            and pr["head"]["ref"] == _AM_READER_BRANCH
            and base == _GO_REPAIR_BASE,
            diagnostic + "_chain",
        )
    require(
        re.fullmatch(_REPAIR_SHA, technical) is not None
        and _prometheus_repair_parent(read, controller) == technical
        and _prometheus_repair_parent(read, callers) == controller,
        diagnostic + "_chain",
    )
    delta = _publisher_tree_delta(read, base, technical, paths)
    # The complete technical commit binds the checker itself. Its own embedded
    # digest covers every other path, including the scanner baseline and tests.
    material = {path: row for path, row in delta.items() if path != _STABILIZATION_CHECKER}
    require(
        delta.keys() == paths
        and all(new is not None for _, new in delta.values())
        and hashlib.sha256(canonical_data(material)).hexdigest() == expected_digest,
        diagnostic + "_tree",
    )
    _stabilization_designation_and_callers(read, base, technical, controller, callers, slot)


def _compiler_recovery_amendment(
    read: Callable[[str], Any], delta: _PublisherDelta, controller: str | None
) -> None:
    """Require the exact reviewed recovery and staging scan changes from B to K."""
    from scripts.ci.prometheus_source_image import require

    cd = ".github/workflows/cd.yml"
    ci = ".github/workflows/ci.yml"
    files = {
        *_COMPILER_REPAIR_BLOBS,
        _AM_READER_TEST,
        cd,
        ".secrets.baseline",
        "scripts/ci/check_docker_runtime_dependency_surface.py",
        "tests/test_docker_runtime_dependency_surface.py",
    }
    if controller is not None:
        files.add(ci)
    compiler_edit = bool(_COMPILER_REPAIR_PATHS & delta.keys())
    if compiler_edit:
        require(set(delta) == files, "publisher_2508_recovery_inventory")
    else:
        # Only an older W can have a changed CD caller without the compiler pair.
        require(controller is not None and cd in delta, "publisher_2508_recovery_inventory")
    for path, (old, new) in delta.items():
        if not compiler_edit and path not in (cd, ci):
            continue
        mode = "100755" if path in _PROM_REPAIR_WRAPPERS else "100644"
        if new is None or new[0] != mode:
            raise ValueError("publisher_2508_recovery_regular")
        if path in _COMPILER_REPAIR_BLOBS:
            original_oid, current = _COMPILER_REPAIR_BLOBS[path]
            expected = None if original_oid is None else (mode, original_oid)
            require(
                old == expected and new[1] == current,
                "publisher_2508_recovery_blobs",
            )
            continue
        if old is None or old[0] != mode:
            raise ValueError("publisher_2508_recovery_regular")
        if path == ".secrets.baseline":
            require(
                _publisher_baseline_projection(read, old[1])
                == _publisher_baseline_projection(read, new[1]),
                "publisher_2508_recovery_baseline",
            )
        if path not in (cd, ci):
            continue
        before, after = (_publisher_git_blob(read, row[1]) for row in (old, new))
        if controller is not None:
            # Historical AM reads compare B→W. Undo only its verified caller pin;
            # _publisher_git_inputs independently requires both exact K→W pins.
            prior = re.findall(_PUBLISHER_CONTROLLER_PIN, before, re.M)
            pin = b"  ALERTMANAGER_CONTROLLER_SOURCE: '"
            require(
                len(prior) == 1
                and prior != [controller.encode()]
                and re.findall(_PUBLISHER_CONTROLLER_PIN, after, re.M) == [controller.encode()]
                and after.count(pin + controller.encode() + b"'") == 1,
                "publisher_2508_recovery_caller",
            )
            after = after.replace(pin + controller.encode(), pin + prior[0], 1)
        if not compiler_edit or path == ci:
            require(before == after, "publisher_2508_recovery_inventory")
            continue
        start = b"\n  caddy-compiler-recovery:\n"
        end = b"\n  build:\n"
        left, _, tail = before.partition(start)
        first, boundary, right = tail.partition(end)
        other, _, rest = after.partition(start)
        second, other_boundary, suffix = rest.partition(end)
        require(
            all(raw.count(start) == raw.count(end) == 1 for raw in (before, after))
            and boundary == other_boundary == end
            and left == other
            and _staging_policy_change(right, suffix)
            and (hashlib.sha256(first).hexdigest(), hashlib.sha256(second).hexdigest())
            == _COMPILER_RECOVERY_BLOCK,
            "publisher_2508_recovery_CD",
        )


_AM_HISTORY_BASE = (
    "f16b44822b0cfefd9f1163b3d68c6bee192f481d"  # pragma: allowlist secret - #2514 squash
)
_AM_HISTORY_BRANCH = "codex/obs2a-am-history-2514"
_AM_HISTORY_VERIFIER = "scripts/ops/verify_staging_dispatch.py"
_AM_HISTORY_PATHS = frozenset(
    {
        ".github/workflows/ci.yml",
        "scripts/ci/check_docker_runtime_dependency_surface.py",
        "scripts/ci/fetch_docker_source_artifacts.py",
        "scripts/deploy.sh",
        "scripts/deploy_production.sh",
        _AM_HISTORY_VERIFIER,
        "scripts/AGENTS.md",
        "docs/roadmap/BACKLOG_LEDGER.md",
        "tests/test_deploy_contract_scripts.py",
        "tests/test_docker_runtime_dependency_surface.py",
        "tests/test_docker_workflow_build_path_contract.py",
    }
)


def _am_history_controller_delta(
    read: Callable[[str], Any], base: str, controller: str, callers: str, pr: dict[str, Any]
) -> _PublisherDelta:
    """Bind the #2514 reader correction and its two controller-only staging digests."""
    from scripts.ci.prometheus_source_image import require

    require(
        base == _AM_HISTORY_BASE
        and pr["head"]["ref"] == _AM_HISTORY_BRANCH
        and type(pr["number"]) is int
        and pr["number"] > 2514,
        "publisher_history_identity",
    )
    delta = _publisher_tree_delta(read, base, controller, _AM_HISTORY_PATHS | {".secrets.baseline"})
    require(
        set(delta) - {".secrets.baseline"} == _AM_HISTORY_PATHS
        and all(old is not None and new is not None for old, new in delta.values()),
        "publisher_history_controller_delta",
    )
    workflows = {".github/workflows/ci.yml", ".github/workflows/cd.yml"}
    require(
        _prometheus_repair_parent(read, callers) == controller
        and set(_publisher_tree_delta(read, controller, callers, workflows)) == workflows,
        "publisher_history_caller_delta",
    )

    def pair(path: str, mode: str) -> tuple[bytes, bytes]:
        old, new = delta[path]
        if old is None or new is None or old[0] != mode or new[0] != mode:
            raise ValueError("publisher_history_regular_file")
        return _publisher_git_blob(read, old[1]), _publisher_git_blob(read, new[1])

    def digest(data: bytes) -> bytes:
        return hashlib.sha256(data).hexdigest().encode("ascii")

    ci, revised_ci = pair(".github/workflows/ci.yml", "100644")
    anchor = (
        b"            .github/workflows/ci.yml .github/workflows/cd.yml "
        b"scripts/deploy.sh scripts/deploy_production.sh; then\n"
    )
    selection = (
        b"            scripts/ci/check_docker_runtime_dependency_surface.py "
        b"scripts/ci/docker_source_artifacts.json deploy/alertmanager/Containerfile "
        b"tests/__init__.py \\\n"
    )
    require(
        ci.count(anchor) == 1
        and selection not in ci
        and ci.replace(anchor, selection + anchor, 1) == revised_ci,
        "publisher_history_lint_selection",
    )
    helper, updated = pair("scripts/ci/fetch_docker_source_artifacts.py", "100644")
    old_hash, new_hash = digest(helper), digest(updated)
    pin = b'ALERTMANAGER_CONTRACT_HELPER_SHA256="' + old_hash + b'"'
    verifier, revised = pair(_AM_HISTORY_VERIFIER, "100644")
    for path in ("scripts/deploy.sh", "scripts/deploy_production.sh"):
        before, after = pair(path, "100755")
        require(
            before.count(pin) == before.count(old_hash) == 1
            and before.replace(old_hash, new_hash, 1) == after,
            "publisher_history_wrapper_pin",
        )
        if path == "scripts/deploy.sh":
            expected = verifier.replace(old_hash, new_hash, 1)
            require(
                verifier.count(old_hash) == verifier.count(digest(before)) == 1
                and expected.replace(digest(before), digest(after), 1) == revised,
                "publisher_history_staging_pins",
            )
    if ".secrets.baseline" in delta:
        prior, current = delta[".secrets.baseline"]
        require(
            prior is not None
            and current is not None
            and _publisher_baseline_projection(read, prior[1])
            == _publisher_baseline_projection(read, current[1]),
            "publisher_history_baseline",
        )
    return delta


# DEP-SOURCE-01 retains the #2507 image and acquisition receipts. Only the
# independently designated K can supply the checker and its supporting docs/tests.
_DEP_SOURCE_BRANCH = "codex/dep-source-01-december-native-review"
_DEP_SOURCE_BASE = (
    "e48e8dfd9a0a0505c9f0c2654e5157c0e1694008"  # pragma: allowlist secret - #2487 squash
)
_DEP_SOURCE_BLOBS = {
    ".dockerignore": (
        "ea62834c0ae7ffe89e9352ac8e42b9e7e381f971",  # pragma: allowlist secret - public Git blob
        "28f6fccff06467e2693f49d9df25e08c545a940a",  # pragma: allowlist secret - public Git blob
    ),
    "Dockerfile": (
        "18887388a2836d0b33567c10012cea9539a622b6",  # pragma: allowlist secret - public Git blob
        "e8784d4fc4e49dfd7071c307e88c0201812d837c",  # pragma: allowlist secret - public Git blob
    ),
    "scripts/ci/docker_source_artifacts.json": (
        "a7432a7e17a5c56a0101f025285bed156e7a4d0b",  # pragma: allowlist secret - public Git blob
        "9d72be3b2c34ea8ac9174e54caba6f3379e9b854",  # pragma: allowlist secret - public Git blob
    ),
    "scripts/ci/fetch_docker_source_artifacts.py": (
        "7e0211c06db96d040a02d754de6f5a9546270b9b",  # pragma: allowlist secret - public Git blob
        "8ae3080c69b669fe91fc3c823419b757239299b1",  # pragma: allowlist secret - public Git blob
    ),
    "scripts/deploy.sh": (
        "8599626f8f3474bb912b4783e1085e5e504cb2d6",  # pragma: allowlist secret - public Git blob
        "a7795ff6f502b51b3e335de40c364e5ad7e46df3",  # pragma: allowlist secret - public Git blob
    ),
    "scripts/deploy_production.sh": (
        "f97675bbf771d41d255997e4ec9e2f4a0df5a264",  # pragma: allowlist secret - public Git blob
        "99883dbad27f589b15aa113c6fcfa6025a2d8fa3",  # pragma: allowlist secret - public Git blob
    ),
    _AM_HISTORY_VERIFIER: (
        "27a5dd60d78b281b991027f7850fc5de1eae8d20",  # pragma: allowlist secret - public Git blob
        "71fa693bc0e98140f44e0cb5beaf422b2e45c9c8",  # pragma: allowlist secret - public Git blob
    ),
    "scripts/ci/check_trivy_ignore_policy_native.py": (
        "8a1dcd63abbf7ad98ec7e423e130a5421b18832b",  # pragma: allowlist secret - public Git blob
        "4234124480348a52cb55561dd01df087c9c43816",  # pragma: allowlist secret - public Git blob
    ),
    "trivy/ignore-policy.rego": (
        "e69f7694971b883f1c29ab99b45aa130dea733d6",  # pragma: allowlist secret - public Git blob
        "412872d2abef76793de8a621548c6bf64c3f0ded",  # pragma: allowlist secret - public Git blob
    ),
}
_DEP_SOURCE_BASELINES = (
    "c112f0c9e6d39d4293194b5770707b76f57129910367d179284b7c75c24362d8",  # pragma: allowlist secret - public scanner projection
    "af8810cf5f215e155c506a05bcab443f0be1fb602562f3d466aef73aad03b0f8",  # pragma: allowlist secret - public scanner projection
)
_DEP_SOURCE_PATHS = frozenset(
    {
        *_DEP_SOURCE_BLOBS,
        "tests/test_alertmanager_compress_admission.py",
        "docs/security/CVE-2026-146838-glibc.md",
        "docs/security/CVE-2026-91094-dpkg.md",
        "tests/test_trivy_ignore_policy_expiry.py",
        ".secrets.baseline",
        "RUNBOOK_AGENT.md",
        "docs/roadmap/BACKLOG_LEDGER.md",
        "scripts/AGENTS.md",
        "scripts/ci/check_docker_runtime_dependency_surface.py",
        "tests/test_docker_runtime_dependency_surface.py",
        "tests/test_docker_workflow_build_path_contract.py",
    }
)
_DEP_SOURCE_CALLERS = frozenset({".github/workflows/ci.yml", ".github/workflows/cd.yml"})


# Reviewed #2549 squash. A changed base requires a fresh designation.
_AM_IOS_BASE = (
    "cf98c1897f47595eb84779fbf4029983c33dbcc9"  # pragma: allowlist secret - public Git commit
)
_AM_IOS_BRANCH = "codex/ac02-alertmanager-ios-ci-transition"
_AM_IOS_BLOBS = {
    "scripts/ci/fetch_docker_source_artifacts.py": (
        "8ae3080c69b669fe91fc3c823419b757239299b1",  # pragma: allowlist secret - public Git blob
        "dfe7de6ab16365e21e38de7439426214e6abaca8",  # pragma: allowlist secret - Git blob
    ),
    "scripts/deploy.sh": (
        "a7795ff6f502b51b3e335de40c364e5ad7e46df3",  # pragma: allowlist secret - public Git blob
        "bff22ec0a96ba8b4b73988c2bba186f25603d40e",  # pragma: allowlist secret - Git blob
    ),
    "scripts/deploy_production.sh": (
        "99883dbad27f589b15aa113c6fcfa6025a2d8fa3",  # pragma: allowlist secret - public Git blob
        "35dec98db9c702e03924a5483aa1821dccc4705a",  # pragma: allowlist secret - Git blob
    ),
    _AM_HISTORY_VERIFIER: (
        "71fa693bc0e98140f44e0cb5beaf422b2e45c9c8",  # pragma: allowlist secret - public Git blob
        "608785b8e72fd25a8dd69800bd5b53673cb58114",  # pragma: allowlist secret - Git blob
    ),
    "tests/test_deploy_contract_scripts.py": (
        "7e5e66f7ff0981b6fc323d9b7549506472e71c99",  # pragma: allowlist secret - public Git blob
        "ac6a9b28dd7d2aee39ebca4e3c367c7b6417bd24",  # pragma: allowlist secret - Git blob
    ),
}
_AM_IOS_PATHS = frozenset(
    {
        *_AM_IOS_BLOBS,
        ".secrets.baseline",
        "scripts/ci/check_docker_runtime_dependency_surface.py",
        "scripts/AGENTS.md",
        "tests/test_docker_runtime_dependency_surface.py",
    }
)


def _am_ios_controller_delta(
    read: Callable[[str], Any], base: str, controller: str, callers: str, pr: dict[str, Any]
) -> None:
    """Require the exact controller repair before any 27.3 product change."""
    from scripts.ci.prometheus_source_image import require

    require(
        _AM_IOS_BASE is not None
        and base == _AM_IOS_BASE
        and pr["head"]["ref"] == _AM_IOS_BRANCH
        and type(pr["number"]) is int
        and pr["number"] > 2549,
        "publisher_am_ios_identity",
    )
    _pinned_publisher_delta(
        read,
        base,
        controller,
        callers,
        paths=_AM_IOS_PATHS,
        pins=_AM_IOS_BLOBS,
        source=b"afec09cf3c6d7e2afc4cddba5faffdda120a6a5d",  # pragma: allowlist secret - public controller
        scope="publisher_am_ios",
    )


def _dep_source_controller_delta(
    read: Callable[[str], Any], base: str, controller: str, callers: str, pr: dict[str, Any]
) -> None:
    """Bind the reviewed source pair to its exact deployment consumers before dispatch."""
    from scripts.ci.prometheus_source_image import require

    require(
        base == _DEP_SOURCE_BASE
        and pr["head"]["ref"] == _DEP_SOURCE_BRANCH
        and type(pr["number"]) is int
        and pr["number"] > 2535,
        "publisher_dep_source_identity",
    )
    _pinned_publisher_delta(
        read,
        base,
        controller,
        callers,
        paths=_DEP_SOURCE_PATHS,
        pins=_DEP_SOURCE_BLOBS,
        source=b"37ddf402e0c76680462f3d698aa97a215dc10668",  # pragma: allowlist secret - public controller
        scope="publisher_dep_source",
    )


def _pinned_publisher_delta(
    read: Callable[[str], Any],
    base: str,
    controller: str,
    callers: str,
    *,
    paths: frozenset[str],
    pins: dict[str, tuple[str, str]],
    source: bytes,
    scope: str,
) -> None:
    """Compare both complete deltas against the selected repair's fixed inventory."""
    from scripts.ci.prometheus_source_image import require

    delta = _publisher_tree_delta(read, base, controller, paths)
    require(set(delta) == paths, f"{scope}_inventory")
    for path, (old, new) in delta.items():
        mode = (
            "100755" if path in ("scripts/deploy.sh", "scripts/deploy_production.sh") else "100644"
        )
        if old is None or new is None or old[0] != mode or new[0] != mode:
            raise ValueError(f"{scope}_regular_file")
        if path in pins:
            require((old[1], new[1]) == pins[path], f"{scope}_blob")
        elif path == ".secrets.baseline":
            projections = tuple(
                hashlib.sha256(_publisher_baseline_projection(read, entry[1])).hexdigest()
                for entry in (old, new)
            )
            if scope == "publisher_am_ios":
                require(projections[0] == projections[1], "publisher_am_ios_baseline")
            else:
                require(projections == _DEP_SOURCE_BASELINES, "publisher_dep_source_baseline")
    wired = _publisher_tree_delta(read, controller, callers, _DEP_SOURCE_CALLERS)
    require(
        _prometheus_repair_parent(read, callers) == controller
        and set(wired) == _DEP_SOURCE_CALLERS,
        f"{scope}_caller_delta",
    )
    incumbent = b"  ALERTMANAGER_CONTROLLER_SOURCE: '" + source + b"'"
    replacement = b"  ALERTMANAGER_CONTROLLER_SOURCE: '" + controller.encode("ascii") + b"'"
    for old, new in wired.values():
        if old is None or new is None or old[0] != "100644" or new[0] != "100644":
            raise ValueError(f"{scope}_regular_caller")
        before = _publisher_git_blob(read, old[1])
        require(
            before.count(incumbent) == 1
            and re.findall(_PUBLISHER_CONTROLLER_PIN, before, re.M) == [source]
            and before.replace(incumbent, replacement, 1) == _publisher_git_blob(read, new[1]),
            f"{scope}_caller_pin",
        )


def _publisher_maintenance_delta(
    read: Callable[[str], Any],
    base: str,
    endpoint: str,
    pr: dict[str, Any],
    *,
    controller: str | None = None,
) -> _PublisherDelta:
    """Only #2508 may replace the exact published-reader query fixture alongside its helper."""
    from scripts.ci.prometheus_source_image import require

    allowed = _PUBLISHER_REPAIR_FILES
    reader_repair = (
        type(pr.get("number")) is int
        and pr["number"] == 2508
        and pr["head"]["ref"] == _AM_READER_BRANCH
    )
    if reader_repair:
        allowed = allowed | {_AM_READER_TEST, *_COMPILER_REPAIR_PATHS}
    delta = _publisher_tree_delta(read, base, endpoint, allowed)
    if reader_repair and ({".github/workflows/cd.yml", *_COMPILER_REPAIR_PATHS} & delta.keys()):
        _compiler_recovery_amendment(read, delta, controller)
    if _AM_READER_TEST in delta:
        require(
            delta[_AM_READER_TEST] == _AM_READER_TEST_EDIT
            and "scripts/ci/fetch_docker_source_artifacts.py" in delta,
            "publisher_2508_exact_reader_fixture",
        )
    require_publisher_repair_paths(set(delta) - {_AM_READER_TEST, *_COMPILER_REPAIR_PATHS})
    return delta


def _publisher_repair_material(
    read: Callable[[str], Any], base: str, controller: str, callers: str, pr: dict[str, Any]
) -> None:
    from functools import cache
    from types import SimpleNamespace
    from typing import cast
    from scripts.ci.prometheus_source_image import GitHubRead, require, require_native_ancestor

    special = pr["head"]["ref"] == _PROM_REPAIR_BRANCH
    stabilization = pr.get("number") == _STABILIZATION_PR
    require(
        stabilization == (pr["head"]["ref"] == _STABILIZATION_BRANCH)
        and (not stabilization or (type(pr["number"]) is int and base == _STABILIZATION_BASE)),
        "publisher_stabilization_identity",
    )
    otel_repair = _otel_repair_pr(pr)
    if otel_repair:
        require(base == _OTEL_REPAIR_BASE, "publisher_2507_reader_identity")
    ops_repair = pr["head"]["ref"] == _OPS_REPAIR_BRANCH
    go_repair = (
        otel_repair
        or ops_repair
        or (
            base == _GO_REPAIR_BASE
            and (pr.get("number") == 2508 or pr["head"]["ref"] == _AM_READER_BRANCH)
        )
    )
    if special or stabilization or (go_repair and not ops_repair):
        # Only immutable Git data is cached within this material check.
        read = cache(read)
    prefix = "/repos/" + CADDY_REPOSITORY
    proof = SimpleNamespace(json=lambda path: read(path.removeprefix(prefix)))
    require_native_ancestor(cast(GitHubRead, proof), base, controller)
    if pr["head"]["ref"] == _AM_IOS_BRANCH:
        _am_ios_controller_delta(read, base, controller, callers, pr)
        return
    if pr["head"]["ref"] == _DEP_SOURCE_BRANCH:
        _dep_source_controller_delta(read, base, controller, callers, pr)
        return
    if base == _AM_HISTORY_BASE or pr["head"]["ref"] == _AM_HISTORY_BRANCH:
        _am_history_controller_delta(read, base, controller, callers, pr)
        return
    if otel_repair:
        # Reuse the complete, validated comparison cached above. The original
        # branch Q/S/C source must precede T and its sole designation child K.
        commits = read(f"/compare/{base}...{controller}")["commits"]
        require(
            _OTEL_REPAIR_AM_SOURCE not in (base, _OTEL_REPAIR_TECHNICAL, controller, callers)
            and any(row["sha"] == _OTEL_REPAIR_AM_SOURCE for row in commits),
            "publisher_2507_original_source_ancestry",
        )
    if go_repair:
        _go_repair_material(read, base, controller, callers, pr)
        return
    if stabilization:
        technical = _prometheus_repair_parent(read, controller)
        if technical == _STABILIZATION_TECH_V12:
            _stabilization_alertmanager_material(read, base, controller, callers)
        elif technical == _STABILIZATION_TECH_V11:
            _stabilization_workflow_guard_material(read, base, controller, callers)
        elif technical == _STABILIZATION_TECH_V10:
            _stabilization_caddy_recovery_material(read, base, controller, callers)
        elif technical == _STABILIZATION_TECH_V9:
            _stabilization_maintained_material(read, base, controller, callers, compress_fixed=True)
        elif technical == _STABILIZATION_TECH_V8:
            _stabilization_reader_material(read, base, controller, callers)
        elif technical == _STABILIZATION_TECH_V7:
            _stabilization_compress_material(read, base, controller, callers)
        elif technical == _STABILIZATION_TECH_V6:
            _stabilization_budget_material(read, base, controller, callers)
        elif technical == _STABILIZATION_TECH_V5:
            _stabilization_scanner_material(read, base, controller, callers)
        elif technical == _STABILIZATION_TECH_V4:
            _stabilization_maintained_material(read, base, controller, callers)
        elif technical == _STABILIZATION_TECH_V3:
            _stabilization_excon_material(read, base, controller, callers)
        elif technical == _STABILIZATION_TECH_V2:
            _stabilization_successor_material(read, base, controller, callers)
        else:
            _stabilization_publisher_material(read, base, controller, callers)
        _stabilization_final_head(read, callers, pr)
        return
    if special:
        rows = read(f"/compare/{base}...{controller}")["commits"]
        _prometheus_repair_material(
            read, base, controller, callers, pr, {row["sha"] for row in rows}
        )
        return
    delta = _publisher_maintenance_delta(read, base, controller, pr)
    if ".secrets.baseline" in delta:
        _publisher_baseline_change(
            read,
            {
                path: (old[1], new[1])
                for path, (old, new) in delta.items()
                if old is not None and new is not None
            },
        )


def require_dispatched_publisher_repair_paths(
    read: Callable[[str], Any],
    number: int,
    grant: dict[str, str],
    changed: set[str],
    *,
    historical: bool,
) -> None:
    """Cross-check AM's local full path set against the same authenticated B/K/W coordinates."""
    from scripts.ci.prometheus_source_image import require

    # The local path inventory is evidence to check, never the selector of its own rule.
    ios_base = _AM_IOS_BASE is not None and grant.get("base") == _AM_IOS_BASE
    if ios_base or grant.get("base") == _DEP_SOURCE_BASE:
        scope = "publisher_am_ios" if ios_base else "publisher_dep_source"
        require(
            type(number) is int and number > 0 and grant.get("pr") == str(number),
            f"{scope}_reader_identity",
        )
        pr = read(f"/pulls/{number}")
        require(
            type(pr) is dict
            and type(pr.get("number")) is int
            and pr["number"] == number
            and type(pr.get("head")) is dict
            and type(pr["head"].get("ref")) is str
            and bool(pr["head"]["ref"]),
            f"{scope}_reader_identity",
        )
        if pr["head"]["ref"] in (_AM_IOS_BRANCH, _DEP_SOURCE_BRANCH):
            b, k, w = grant["base"], grant["controller"], grant["callers"]
            require(
                publisher_repair_head(read, pr, historical=historical) == (b, k, w),
                f"{scope}_reader_identity",
            )
            if pr["head"]["ref"] == _AM_IOS_BRANCH:
                _am_ios_controller_delta(read, b, k, w, pr)
                paths = _AM_IOS_PATHS
            else:
                _dep_source_controller_delta(read, b, k, w, pr)
                paths = _DEP_SOURCE_PATHS
            if historical:
                paths = paths | _DEP_SOURCE_CALLERS
            require(changed == paths, f"{scope}_reader_delta")
            return
    elif grant.get("base") == _AM_HISTORY_BASE or (
        _AM_HISTORY_VERIFIER in changed and grant.get("base") != _OPS_REPAIR_BASE
    ):
        require(
            type(number) is int and number > 2514 and grant.get("pr") == str(number),
            "publisher_history_reader_identity",
        )
        pr = read(f"/pulls/{number}")
        b, k, w = grant["base"], grant["controller"], grant["callers"]
        require(
            pr["number"] == number
            and publisher_repair_head(read, pr, historical=historical) == (b, k, w),
            "publisher_history_reader_identity",
        )
        history_paths = set(_am_history_controller_delta(read, b, k, w, pr))
        if historical:
            history_paths.update((".github/workflows/ci.yml", ".github/workflows/cd.yml"))
        require(changed == history_paths, "publisher_history_complete_reader_delta")
        return
    if grant.get("base") == _OPS_REPAIR_BASE:
        require(
            type(number) is int and number > 2507 and grant.get("pr") == str(number),
            "publisher_ops_reader_identity",
        )
        pr = read(f"/pulls/{number}")
        require(
            type(pr["number"]) is int
            and pr["number"] == number
            and pr["head"]["ref"] == _OPS_REPAIR_BRANCH
            and publisher_repair_head(read, pr, historical=historical)
            == (grant["base"], grant["controller"], grant["callers"]),
            "publisher_ops_reader_identity",
        )
        _publisher_repair_material(read, grant["base"], grant["controller"], grant["callers"], pr)
        require(changed == _OPS_REPAIR_PATHS, "publisher_ops_complete_reader_delta")
        return
    if number == 2507 or grant.get("pr") == "2507":
        require(
            type(number) is int
            and number == 2507
            and grant.get("pr") == "2507"
            and grant["base"] == _OTEL_REPAIR_BASE,
            "publisher_2507_reader_identity",
        )
        pr = read("/pulls/2507")
        require(
            _otel_repair_pr(pr)
            and publisher_repair_head(read, pr, historical=historical)
            == (grant["base"], grant["controller"], grant["callers"]),
            "publisher_2507_reader_identity",
        )
        _publisher_repair_material(read, grant["base"], grant["controller"], grant["callers"], pr)
        require(changed == _OTEL_REPAIR_PATHS, "publisher_2507_complete_reader_delta")
        return
    if number == _STABILIZATION_PR or grant.get("pr") == str(_STABILIZATION_PR):
        require(
            type(number) is int
            and number == _STABILIZATION_PR
            and grant.get("pr") == str(number)
            and grant["base"] == _STABILIZATION_BASE,
            "publisher_stabilization_identity",
        )
        pr = read(f"/pulls/{number}")
        require(
            type(pr["number"]) is int
            and pr["number"] == number
            and pr["head"]["ref"] == _STABILIZATION_BRANCH,
            "publisher_stabilization_identity",
        )
        require(
            publisher_repair_head(read, pr, historical=historical)
            == (grant["base"], grant["controller"], grant["callers"]),
            "publisher_stabilization_complete_material",
        )
        _publisher_repair_material(read, grant["base"], grant["controller"], grant["callers"], pr)
        expected = _stabilization_sources() | _STABILIZATION_COMPANIONS
        technical = _prometheus_repair_parent(read, grant["controller"])
        if technical == _STABILIZATION_TECH_V12:
            for _, _, paths in _STABILIZATION_AM_EDGES:
                expected |= paths
            technical = _STABILIZATION_TECH_V9
        elif technical in (_STABILIZATION_TECH_V10, _STABILIZATION_TECH_V11):
            technical = _STABILIZATION_TECH_V9
        if technical in (
            _STABILIZATION_TECH_V2,
            _STABILIZATION_TECH_V3,
            _STABILIZATION_TECH_V4,
            _STABILIZATION_TECH_V5,
            _STABILIZATION_TECH_V6,
            _STABILIZATION_TECH_V7,
            _STABILIZATION_TECH_V8,
            _STABILIZATION_TECH_V9,
        ):
            # Compare BASE to K for the live reader and to W for the validated squash.
            # Intermediate caller reversions and same-path edits count only at the endpoint.
            allowed = (
                expected | _STABILIZATION_PACKAGE_PATHS | _STABILIZATION_SUCCESSOR_VERIFIER_PATHS
            )
            if technical in (
                _STABILIZATION_TECH_V3,
                _STABILIZATION_TECH_V4,
                _STABILIZATION_TECH_V5,
                _STABILIZATION_TECH_V6,
                _STABILIZATION_TECH_V7,
                _STABILIZATION_TECH_V8,
                _STABILIZATION_TECH_V9,
            ):
                allowed |= _STABILIZATION_EXCON_PATHS
            if technical in (
                _STABILIZATION_TECH_V4,
                _STABILIZATION_TECH_V5,
                _STABILIZATION_TECH_V6,
                _STABILIZATION_TECH_V7,
                _STABILIZATION_TECH_V8,
                _STABILIZATION_TECH_V9,
            ):
                from scripts.ci.prometheus_source_image import OWNER_FOURTH_MATERIAL_PATHS

                allowed |= OWNER_FOURTH_MATERIAL_PATHS
            if technical in (
                _STABILIZATION_TECH_V7,
                _STABILIZATION_TECH_V8,
                _STABILIZATION_TECH_V9,
            ):
                allowed |= _STABILIZATION_COMPRESS_PATHS
            if technical == _STABILIZATION_TECH_V9:
                from scripts.ci.prometheus_source_image import OWNER_COMPRESS_MATERIAL_PATHS

                allowed |= OWNER_COMPRESS_MATERIAL_PATHS
            endpoint = grant["callers"] if historical else grant["controller"]
            expected = frozenset(_publisher_tree_delta(read, grant["base"], endpoint, allowed))
        require(
            changed == expected,
            "publisher_stabilization_complete_material",
        )
        return
    if grant["base"] == _PROM_REPAIR_BASE:
        pr = read(f"/pulls/{number}")
        if pr["head"]["ref"] == _PROM_REPAIR_BRANCH:
            require(
                grant["pr"] == str(number)
                and pr["number"] == number
                and publisher_repair_head(read, pr, historical=historical)
                == (grant["base"], grant["controller"], grant["callers"])
                and changed == _PROM_REPAIR_PATHS,
                "publisher_prometheus_exact_material",
            )
            return
    if number == 2508 or grant.get("pr") == "2508" or _AM_READER_TEST in changed:
        require(
            type(number) is int and number == 2508 and grant.get("pr") == "2508",
            "publisher_2508_reader_identity",
        )
        pr = read("/pulls/2508")
        require(
            type(pr["number"]) is int
            and pr["number"] == number
            and pr["head"]["ref"] == _AM_READER_BRANCH
            and publisher_repair_head(read, pr, historical=historical)
            == (grant["base"], grant["controller"], grant["callers"]),
            "publisher_2508_reader_identity",
        )
        if grant["base"] == _GO_REPAIR_BASE:
            _publisher_repair_material(
                read, grant["base"], grant["controller"], grant["callers"], pr
            )
            require(changed == _GO_REPAIR_PATHS, "publisher_2508_complete_reader_delta")
            return
        endpoint = grant["callers"] if historical else grant["controller"]
        reviewed = _publisher_maintenance_delta(
            read,
            grant["base"],
            endpoint,
            pr,
            controller=grant["controller"] if historical else None,
        )
        require(changed == set(reviewed), "publisher_2508_complete_reader_delta")
        return
    require_publisher_repair_paths(changed)


def _publisher_live_base(read: Callable[[str], Any], base: str) -> None:
    from scripts.ci.prometheus_source_image import require

    main = read("/git/ref/heads/main")
    require(
        main["ref"] == "refs/heads/main"
        and main["object"]["type"] == "commit"
        and main["object"]["sha"] == base,
        "publisher_repair_live_base",
    )


def publisher_repair_head(
    read: Callable[[str], Any], pr: dict[str, Any], *, historical: bool
) -> tuple[str, str, str]:
    """Derive B/K/W from the authenticated open or landed head, independently of comments."""
    from scripts.ci.prometheus_source_image import require

    number, head = pr["number"], pr["head"]["sha"]
    require(
        pr["base"]["ref"] == "main"
        and re.fullmatch(_REPAIR_SHA, head) is not None
        and all(
            pr[side]["repo"]["full_name"] == CADDY_REPOSITORY
            and pr[side]["repo"]["id"] == 1043311030
            for side in ("head", "base")
        )
        and (
            pr["state"] == "closed" and pr["merged"] is True
            if historical
            else pr["state"] == "open" and pr["merged"] is False
        ),
        "publisher_repair_PR_material",
    )

    def direct(revision: str) -> tuple[dict[str, Any], str, list[dict[str, Any]]]:
        record = read(f"/commits/{revision}?per_page=100&page=1")
        parents, files = record["parents"], record["files"]
        require(
            record["sha"] == revision
            and type(parents) is list
            and len(parents) == 1
            and isinstance(parents[0]["sha"], str)
            and re.fullmatch(_REPAIR_SHA, parents[0]["sha"]) is not None
            and type(files) is list
            and 1 <= len(files) <= 2,
            "publisher_repair_exact_direct_delta",
        )
        return dict(record), str(parents[0]["sha"]), files

    callers = head
    record, parent, files = direct(head)
    mapping = f"docs/review/PR_{number}_FIXED_MAPPING.md"
    if (
        len(files) == 1
        and files[0]["filename"] == mapping
        and files[0]["status"] in ("modified", "added")
    ):
        tree = record["commit"]["tree"]["sha"]
        for part, mode in (
            ("docs", "040000"),
            ("review", "040000"),
            (mapping.rsplit("/", 1)[1], "100644"),
        ):
            observed = read("/git/trees/" + tree)
            entries = [row for row in observed["tree"] if row["path"] == part]
            require(
                observed["sha"] == tree
                and observed["truncated"] is False
                and len(entries) == 1
                and entries[0]["mode"] == mode
                and entries[0]["type"] == ("blob" if mode == "100644" else "tree"),
                "publisher_repair_regular_mapping_path",
            )
            tree = entries[0]["sha"]
        require(tree == files[0]["sha"], "publisher_repair_mapping_blob")
        callers = parent
        _, parent, files = direct(callers)
    controller = parent
    require(
        len(files) == 2
        and {row["filename"] for row in files}
        == {".github/workflows/ci.yml", ".github/workflows/cd.yml"}
        and all(row["status"] == "modified" for row in files),
        "publisher_repair_exact_direct_delta",
    )
    if historical:
        squash = read("/git/commits/" + pr["merge_commit_sha"])
        final = read("/git/commits/" + head)
        require(
            squash["sha"] == pr["merge_commit_sha"]
            and final["sha"] == head
            and len(squash["parents"]) == 1
            and squash["tree"]["sha"] == final["tree"]["sha"],
            "publisher_repair_exact_squash",
        )
        base = squash["parents"][0]["sha"]
    else:
        base = pr["base"]["sha"]
        _publisher_live_base(read, base)
    require(
        isinstance(base, str)
        and re.fullmatch(_REPAIR_SHA, base) is not None
        and len({base, controller, callers}) == 3,
        "publisher_repair_PR_material",
    )
    return str(base), controller, callers


def _publisher_source_files(
    read: Callable[[str], Any],
    revision: str,
    paths: tuple[str, ...],
    *,
    leaf_mode: str = "100644",
) -> dict[str, bytes]:
    """Load only the requested regular, content-addressed source files."""
    from scripts.ci.prometheus_source_image import require

    commit = read("/git/commits/" + revision)
    require(commit["sha"] == revision, "publisher_repair_source_commit")
    directories = {}
    files = {}
    for path in paths:
        tree = commit["tree"]["sha"]
        parts = path.split("/")
        for index, name in enumerate(parts):
            if tree not in directories:
                result = read("/git/trees/" + tree)
                require(
                    result["sha"] == tree
                    and result["truncated"] is False
                    and len(result["tree"]) <= 25000
                    and len({r["path"] for r in result["tree"]}) == len(result["tree"]),
                    "publisher_repair_source_directory",
                )
                directories[tree] = {r["path"]: r for r in result["tree"]}
            entry = directories[tree][name]
            leaf = index == len(parts) - 1
            require(
                (entry["mode"], entry["type"])
                == ((leaf_mode, "blob") if leaf else ("040000", "tree"))
                and re.fullmatch(_REPAIR_SHA, entry["sha"]) is not None,
                "publisher_repair_source_regular_blob",
            )
            tree = entry["sha"]
        files[path] = _publisher_git_blob(read, tree)
    return files


_PUBLISHER_CONTROLLER_PIN = (
    rb"^  ALERTMANAGER_CONTROLLER_SOURCE: '([0-9a-f]{40})'(?=[ \t]*(?:#.*)?$)"
)


def _publisher_git_inputs(
    read: Callable[[str], Any], b: str, k: str, w: str
) -> tuple[dict[str, Any], dict[str, set[tuple[str, str, str]]]]:
    """Bind complete caller substitutions, original Q/S/C coordinates and BASE Compose/producer bytes."""
    import ast
    from scripts.ci.prometheus_source_image import require

    callers = (".github/workflows/ci.yml", ".github/workflows/cd.yml")
    compose = (
        "deploy/docker-compose.staging.yaml",
        "deploy/docker-compose.production.yaml",
        "deploy/docker-compose.production.selfhosted.yaml",
    )
    helper = "scripts/ci/fetch_docker_source_artifacts.py"
    base = _publisher_source_files(read, b, callers + compose + (helper,))
    control = _publisher_source_files(read, k, callers + (helper,))
    successor = _publisher_source_files(read, w, callers)
    go_repair = (
        b == _GO_REPAIR_BASE
        and re.fullmatch(_REPAIR_SHA, _GO_REPAIR_TECHNICAL) is not None
        and _prometheus_repair_parent(read, k) == _GO_REPAIR_TECHNICAL
    )
    selected_source = _GO_REPAIR_AM_SOURCE if go_repair else _STABILIZATION_AM_SOURCE
    selected_inputs = _GO_REPAIR_AM_INPUTS if go_repair else _STABILIZATION_AM_INPUTS
    selected_hash = (
        _GO_REPAIR_AM_ACCEPTED_SHA256 if go_repair else _STABILIZATION_AM_ACCEPTED_SHA256
    )
    ops_repair = b == _OPS_REPAIR_BASE
    retained_otel = ops_repair or b == _AM_HISTORY_BASE
    if ops_repair:
        require(
            re.fullmatch(_REPAIR_SHA, _OPS_REPAIR_TECHNICAL) is not None
            and _prometheus_repair_parent(read, k) == _OPS_REPAIR_TECHNICAL
            and _prometheus_repair_parent(read, w) == k,
            "publisher_ops_controller",
        )
    otel_repair = b == _OTEL_REPAIR_BASE
    if otel_repair:
        selected_source = _OTEL_REPAIR_AM_SOURCE
        selected_inputs = _OTEL_REPAIR_AM_INPUTS
        selected_hash = _OTEL_REPAIR_AM_ACCEPTED_SHA256
        require(
            re.fullmatch(_REPAIR_SHA, _OTEL_REPAIR_TECHNICAL) is not None
            and _prometheus_repair_parent(read, k) == _OTEL_REPAIR_TECHNICAL
            and _prometheus_repair_parent(read, w) == k
            and re.fullmatch(_REPAIR_SHA, selected_source) is not None
            and selected_source not in (b, k, w, _GO_REPAIR_AM_SOURCE, _STABILIZATION_AM_SOURCE)
            and re.fullmatch(r"[0-9a-f]{64}", selected_hash) is not None
            and set(selected_inputs) == {"qualification", "support", "candidate"}
            and set(_OTEL_REPAIR_AM_ARCHIVES) == {"q", "s", "c"}
            and len({run for run, _, _ in selected_inputs.values()}) == 3
            and len({artifact for _, artifact, _ in selected_inputs.values()}) == 3
            and len({job for job, _ in _OTEL_REPAIR_AM_ARCHIVES.values()}) == 3
            and len({digest for _, digest in _OTEL_REPAIR_AM_ARCHIVES.values()}) == 3
            and all(
                re.fullmatch(_REPAIR_ID, job) and re.fullmatch(_REPAIR_DIGEST, digest)
                for job, digest in _OTEL_REPAIR_AM_ARCHIVES.values()
            ),
            "publisher_2507_AM_selection",
        )
    new_selection = (
        otel_repair
        or go_repair
        or (
            b == _STABILIZATION_BASE
            and bool(_STABILIZATION_TECH_V12)
            and bool(_STABILIZATION_AM_SOURCE)
            and all(_STABILIZATION_AM_SOURCE.encode() in control[path] for path in callers)
            and _prometheus_repair_parent(read, k) == _STABILIZATION_TECH_V12
        )
    )
    pin = _PUBLISHER_CONTROLLER_PIN
    slots: dict[str, set[tuple[str, str, str]]] = {}
    incumbents = set()
    for path in callers:
        old = re.findall(pin, base[path], re.M)
        require(
            len(old) == 1 and old == re.findall(pin, control[path], re.M) and old[0] != k.encode(),
            "publisher_repair_incumbent_pin",
        )
        incumbents.add(old[0])
        before = b"  ALERTMANAGER_CONTROLLER_SOURCE: '" + old[0] + b"'"
        after = b"  ALERTMANAGER_CONTROLLER_SOURCE: '" + k.encode() + b"'"
        require(
            control[path].count(before) == 1
            and control[path].replace(before, after, 1) == successor[path],
            "publisher_repair_exact_caller_pin_bytes",
        )
        for kind in ("qualification", "support", "candidate"):
            prefix = b"--alertmanager-" + kind.encode() + b"-"
            pattern = (
                prefix
                + rb"run ([1-9][0-9]*) "
                + prefix
                + rb"artifact ([1-9][0-9]*)\s+\\\n\s+"
                + prefix
                + rb"source ([0-9a-f]{40})(?=\s)"
            )
            original = set(re.findall(pattern, base[path]))
            observed = set(re.findall(pattern, control[path]))
            require(
                len(original) == len(observed) == 1, "publisher_repair_original_caller_coordinates"
            )
            actual = tuple(field.decode() for field in next(iter(observed)))
            if retained_otel:
                require(actual == _OTEL_REPAIR_AM_INPUTS[kind], "publisher_ops_caller_coordinates")
            if otel_repair:
                require(
                    tuple(field.decode() for field in next(iter(original)))
                    == _GO_REPAIR_AM_INPUTS[kind],
                    "publisher_2507_original_caller_coordinates",
                )
            if new_selection:
                require(
                    actual == selected_inputs.get(kind)
                    and actual[2] == selected_source
                    and observed != original,
                    "publisher_repair_AM_candidate_coordinates",
                )
            else:
                require(observed == original, "publisher_repair_original_caller_coordinates")
            slots.setdefault(kind, set()).add((actual[0], actual[1], actual[2]))
    require(
        len(incumbents) == 1 and all(len(rows) == 1 for rows in slots.values()),
        "publisher_repair_original_caller_coordinates",
    )

    # Read the accepted producer declaration as data from independently authenticated B.
    # Existing AM execution separately applies its full accepted-producer and native archive checks.
    def declared_producer(
        tree: ast.Module, name: str = "_ALERT_ACCEPTED_CANDIDATE"
    ) -> dict[str, Any]:
        declarations = [
            node
            for node in tree.body
            if isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == name
        ]
        require(
            len(declarations) == 1 and isinstance(declarations[0].value, ast.Dict),
            "publisher_repair_base_accepted_producer",
        )
        expression = declarations[0].value
        if not isinstance(expression, ast.Dict):
            raise ValueError("publisher_repair_base_accepted_producer")
        value = ast.literal_eval(expression)
        require(type(value) is dict, "publisher_repair_base_accepted_producer")
        return dict(value)

    from scripts.ci.prometheus_source_image import exact_data

    incumbent = declared_producer(ast.parse(base[helper]))
    controller_tree = ast.parse(control[helper])
    accepted = declared_producer(controller_tree)
    if new_selection:
        from scripts.ci.prometheus_source_image import canonical_data

        if otel_repair:
            require(
                hashlib.sha256(canonical_data(incumbent)).hexdigest()
                == _GO_REPAIR_AM_ACCEPTED_SHA256,
                "publisher_2507_original_AM_declaration",
            )
            exact_data(declared_producer(controller_tree, "_ALERT_HISTORICAL_2508"), incumbent)
            inputs = declared_producer(controller_tree, "_ALERT_OTEL_INPUTS")
            require(
                set(inputs) == {"qualification", "support"}
                and all(type(row) is tuple for row in inputs.values()),
                "publisher_2507_AM_input_declaration",
            )
            for kind, label in (("qualification", "q"), ("support", "s")):
                run, artifact, _ = selected_inputs[kind]
                job, digest = _OTEL_REPAIR_AM_ARCHIVES[label]
                exact_data(
                    list(inputs[kind]),
                    [int(run), int(artifact), int(job), digest.removeprefix("sha256:")],
                )
            candidate_run, candidate_artifact, _ = selected_inputs["candidate"]
            candidate_job, candidate_zip = _OTEL_REPAIR_AM_ARCHIVES["c"]
            exact_data(
                [accepted[key] for key in ("run", "attempt", "artifact", "job", "zip_sha256")],
                [
                    int(candidate_run),
                    1,
                    int(candidate_artifact),
                    int(candidate_job),
                    candidate_zip.removeprefix("sha256:"),
                ],
            )
        require(
            accepted["source"] == selected_source
            and hashlib.sha256(canonical_data(accepted)).hexdigest() == selected_hash
            and (
                not go_repair
                or hashlib.sha256(canonical_data(incumbent)).hexdigest()
                == _STABILIZATION_AM_ACCEPTED_SHA256
            ),
            "publisher_repair_AM_new_selection",
        )
    else:
        exact_data(accepted, incumbent)
        if retained_otel or incumbent["source"] == _OTEL_REPAIR_AM_SOURCE:
            from scripts.ci.prometheus_source_image import canonical_data

            require(
                accepted["source"] == _OTEL_REPAIR_AM_SOURCE
                and hashlib.sha256(canonical_data(accepted)).hexdigest()
                == _OTEL_REPAIR_AM_ACCEPTED_SHA256,
                "publisher_ops_accepted_producer",
            )
            require(
                slots == {kind: {coords} for kind, coords in _OTEL_REPAIR_AM_INPUTS.items()},
                "publisher_ops_caller_coordinates",
            )
            exact_data(
                declared_producer(controller_tree, "_ALERT_OTEL_INPUTS"),
                declared_producer(ast.parse(base[helper]), "_ALERT_OTEL_INPUTS"),
            )
    image = incumbent["graph"]["manifest"]["digest"]
    require(re.fullmatch(_REPAIR_DIGEST, image) is not None, "publisher_repair_accepted_manifest")
    for path in compose:
        images = re.findall(
            rb"^  alertmanager:\n    image: ghcr\.io/katsiarynakavaleuskaya/pulseplate@(sha256:[0-9a-f]{64})$",
            base[path],
            re.M,
        )
        require(
            base[path].splitlines().count(b"  alertmanager:") == 1 and images == [image.encode()],
            "publisher_repair_base_compose_manifest",
        )
    if new_selection:
        current = _publisher_source_files(read, k, compose)
        if otel_repair:
            for path in compose:
                base[path] = render_2507_postgres_compose(path, base[path])
        replacement = accepted["graph"]["manifest"]["digest"]
        require(
            re.fullmatch(_REPAIR_DIGEST, replacement) is not None
            and replacement != image
            and all(
                base[path].count(image.encode()) == 1
                and base[path].replace(image.encode(), replacement.encode()) == current[path]
                for path in compose
            ),
            "publisher_repair_AM_exact_compose_change",
        )
    return accepted, slots


def _publisher_input_source(
    read: Callable[[str], Any], b: str, k: str, w: str, horizons: list[datetime] | None = None
) -> dict[str, str]:
    """Verify original service records for the current material's immutable Git inputs."""
    from scripts.ci.prometheus_source_image import require

    accepted, slots = _publisher_git_inputs(read, b, k, w)
    image = accepted["graph"]["manifest"]["digest"]
    names = {
        "qualification": ("q", "alertmanager-module-qualification"),
        "support": ("s", "alertmanager-input-inspection"),
        "candidate": ("c", "alertmanager-candidate"),
    }
    subject = {
        "source": accepted["source"],
        "manifest": image,
        "zip": "sha256:" + accepted["zip_sha256"],
    }
    for kind, (label, artifact_name) in names.items():
        run, artifact, source = next(iter(slots[kind]))
        meta = read("/actions/artifacts/" + artifact)
        require(
            source == accepted["source"]
            and type(meta["id"]) is int
            and meta["id"] == int(artifact)
            and meta["name"] == f"{artifact_name}-{run}-1"
            and meta["expired"] is False
            and re.fullmatch(_REPAIR_DIGEST, meta["digest"]) is not None
            and meta["workflow_run"]["id"] == int(run)
            and meta["workflow_run"]["head_sha"] == source
            and meta["workflow_run"]["repository_id"]
            == meta["workflow_run"]["head_repository_id"]
            == 1043311030,
            "publisher_repair_original_artifact",
        )
        expiry = _publisher_time(meta.get("expires_at"))
        require(expiry > datetime.now(timezone.utc), "publisher_repair_original_artifact_expired")
        if horizons is not None:
            horizons.append(expiry)
        job_name = {
            "q": "alertmanager-module-qualification",
            "s": "alertmanager-input-inspection",
            "c": "alertmanager-candidate-build",
        }[label]
        production, native_job = _publisher_attempt_job(
            read, int(run), 1, source, "cd.yml", job_name, "workflow_dispatch"
        )
        if native_job is None:
            raise ValueError("publisher_repair_original_native_producer")
        if source == _OTEL_REPAIR_AM_SOURCE or b in (
            _OTEL_REPAIR_BASE,
            _OPS_REPAIR_BASE,
            _AM_HISTORY_BASE,
        ):
            require(
                source == _OTEL_REPAIR_AM_SOURCE
                and (run, artifact, source) == _OTEL_REPAIR_AM_INPUTS[kind]
                and (str(native_job["id"]), meta["digest"]) == _OTEL_REPAIR_AM_ARCHIVES[label]
                and native_job.get("head_branch") == _OTEL_REPAIR_BRANCH
                and all(
                    type(meta["workflow_run"].get(key)) is int
                    for key in ("id", "repository_id", "head_repository_id")
                )
                and all(
                    type(production.get(key)) is dict
                    and type(production[key].get("id")) is int
                    and _publisher_account(production[key])
                    for key in ("actor", "triggering_actor")
                ),
                "publisher_2507_original_job_archive",
            )
            expected_branch = _OTEL_REPAIR_BRANCH
        elif source == _GO_REPAIR_AM_SOURCE:
            expected_branch = _AM_READER_BRANCH
        elif source == _STABILIZATION_AM_SOURCE:
            expected_branch = _STABILIZATION_BRANCH
        else:
            expected_branch = "codex/dependency-alertmanager-remediation"
        require(
            production["status"] == native_job["status"] == "completed"
            and production["conclusion"] == native_job["conclusion"] == "success"
            and production["head_branch"] == meta["workflow_run"]["head_branch"] == expected_branch
            and (label != "c" or native_job["id"] == accepted["job"]),
            "publisher_repair_original_native_producer",
        )
        if source == _GO_REPAIR_AM_SOURCE:
            require(
                (str(native_job["id"]), meta["digest"]) == _GO_REPAIR_AM_ARCHIVES[label]
                and (run, artifact, source) == _GO_REPAIR_AM_INPUTS[kind],
                "publisher_2508_original_job_archive",
            )
        if label == "c":
            require(
                (int(run), int(artifact), meta["digest"])
                == (accepted["run"], accepted["artifact"], subject["zip"]),
                "publisher_repair_original_candidate_zip",
            )
        subject[label] = run + "/" + artifact
    return subject


def publisher_repair_input(material: dict[str, str], action: str) -> str:
    """Public workflow_dispatch operand. The sender's authority is checked separately."""
    from scripts.ci.prometheus_source_image import canonical_data, require

    require(action in ("contract", "candidate-D"), "publisher_repair_dispatch_action")
    digest = hashlib.sha256(
        canonical_data(
            {
                "domain": "pulseplate.publisher-repair.dispatch.v1",
                "repository_id": 1043311030,
                "workflow_id": _REPAIR_CADDY_WORKFLOW,
                "material": material,
                "action": action,
                "reads": ["ci-lint", "cd-pr", "caddy-contract"],
                "window_seconds": int(_REPAIR_WINDOW.total_seconds()),
            }
        )
    ).hexdigest()
    return "repair-v1:" + material["callers"] + ":" + digest


def _publisher_account(actor: dict[str, Any]) -> bool:
    return type(actor.get("id")) is int and (
        actor.get("type"),
        actor.get("login"),
        actor.get("id"),
    ) == (
        "User",
        CADDY_REPOSITORY.split("/")[0],
        169792616,
    )


def _publisher_event() -> dict[str, Any]:
    from scripts.ci.prometheus_source_image import one_object, require

    path = Path(os.environ["GITHUB_EVENT_PATH"])
    info = path.lstat()
    require(
        stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and 0 < info.st_size <= 1024**2,
        "publisher_repair_event_bound",
    )
    with path.open("rb") as stream:
        raw = stream.read(1024**2 + 1)
    require(len(raw) == info.st_size, "publisher_repair_event_bound")
    event: dict[str, Any] = one_object(raw)
    return event


def _publisher_time(value: Any) -> datetime:
    from scripts.ci.prometheus_source_image import require

    # Python datetimes compare exactly to microseconds. Reject finer wire precision
    # instead of silently truncating an authenticated chronology witness.
    valid = (
        isinstance(value, str)
        and re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])",
            value,
        )
        and not value.endswith("-00:00")
    )
    require(bool(valid), "publisher_repair_native_timestamp")
    try:
        return datetime.fromisoformat(value).astimezone(timezone.utc)
    except (ValueError, OverflowError) as error:
        raise ValueError("publisher_repair_native_timestamp") from error


def _publisher_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _publisher_live_dispatch(
    read: Callable[[str], Any], pr: dict[str, Any], material: dict[str, str]
) -> dict[str, str]:
    from scripts.ci.prometheus_source_image import require

    env = os.environ
    event = _publisher_event()
    inputs = event["inputs"]
    w = material["callers"]
    action = inputs["caddy_action"]
    source_input = publisher_repair_input(material, action)
    ref = "refs/heads/" + pr["head"]["ref"]
    from urllib.parse import quote

    live_ref = read("/git/ref/heads/" + quote(pr["head"]["ref"], safe="/"))
    require(
        live_ref.get("ref") == ref
        and live_ref["object"]["sha"] == w
        and live_ref["object"]["type"] == "commit",
        "publisher_repair_live_topic_ref",
    )
    require(
        env["GITHUB_EVENT_NAME"] == "workflow_dispatch"
        and env["GITHUB_RUN_ATTEMPT"] == "1"
        and env["GITHUB_SHA"] == env["GITHUB_WORKFLOW_SHA"] == pr["head"]["sha"] == w
        and env["GITHUB_REF"] == ref
        and event["ref"] in (ref, pr["head"]["ref"])
        and env["GITHUB_WORKFLOW_REF"]
        == CADDY_REPOSITORY + "/.github/workflows/frontend-ci.yml@" + ref
        and env["GITHUB_JOB"] == "caddy-contract"
        and env["GITHUB_REPOSITORY_ID"] == "1043311030"
        and env["GITHUB_ACTOR_ID"] == "169792616"
        and env["GITHUB_ACTOR"] == CADDY_REPOSITORY.split("/")[0]
        and event["repository"]["id"] == 1043311030
        and event["repository"]["full_name"] == CADDY_REPOSITORY
        and _publisher_account(event["sender"])
        and inputs == {"caddy_action": action, "caddy_source_sha": source_input},
        "publisher_repair_actual_dispatch_input",
    )
    require(
        re.fullmatch(_REPAIR_ID, env["GITHUB_RUN_ID"]) is not None, "publisher_repair_live_run_id"
    )
    run_id = int(env["GITHUB_RUN_ID"])
    run, job = _publisher_attempt_job(
        read, run_id, 1, w, "frontend-ci.yml", "caddy-contract", "workflow_dispatch"
    )
    if job is None:
        raise ValueError("publisher_repair_live_native_dispatch")
    require(
        run["workflow_id"] == _REPAIR_CADDY_WORKFLOW
        and run["head_branch"] == pr["head"]["ref"]
        and _publisher_account(run["actor"])
        and _publisher_account(run["triggering_actor"])
        and run["status"] == job["status"] == "in_progress"
        and job["head_branch"] == pr["head"]["ref"]
        and _publisher_time(run["run_started_at"]) <= _publisher_time(job["started_at"]),
        "publisher_repair_live_native_dispatch",
    )
    original = read(f"/actions/runs/{run_id}")
    require(
        all(
            original[key] == run[key]
            for key in ("id", "event", "head_sha", "head_branch", "workflow_id", "path")
        )
        and original["repository"]["id"] == original["head_repository"]["id"] == 1043311030
        and _publisher_time(pr["created_at"])
        <= _publisher_time(original["created_at"])
        <= _publisher_time(run["run_started_at"]),
        "publisher_repair_original_dispatch_event",
    )
    return {
        **material,
        "action": action,
        "input": source_input,
        "run": str(run_id),
        "job": str(job["id"]),
        "started": original["created_at"],
    }


def verify_caddy_dispatch_projection(admission: dict[str, Any]) -> dict[str, str]:
    """Bind the real checked event to its selected native build or same-PR retained import."""
    from scripts.ci.prometheus_source_image import require

    observed = admission["publisher_repair"]
    material = {
        key: observed[key]
        for key in (
            "pr",
            "base",
            "controller",
            "callers",
            "source",
            "q",
            "s",
            "c",
            "zip",
            "manifest",
        )
    }
    action = observed["action"]
    inputs = _publisher_event()["inputs"]
    require(
        inputs
        == {"caddy_action": action, "caddy_source_sha": publisher_repair_input(material, action)}
        and observed["input"] == inputs["caddy_source_sha"]
        and observed["callers"] == admission["current_head"] == os.environ["GITHUB_SHA"]
        and observed["run"] == os.environ["GITHUB_RUN_ID"]
        and os.environ["GITHUB_RUN_ATTEMPT"] == "1"
        and str(admission["source_pr"]) == observed["pr"]
        and admission["mode"] == ("build" if action == "candidate-D" else "reuse"),
        "publisher_repair_executed_input_binding",
    )
    if action == "candidate-D":
        return dict(observed, producer_run=observed["run"], producer_head=observed["callers"])
    producer = admission["producer"]
    require(
        type(producer["run_id"]) is int
        and producer["run_id"] > 0
        and producer["run_attempt"] == 1
        and str(producer["run_id"]) != observed["run"]
        and re.fullmatch(_REPAIR_SHA, producer["head"]) is not None
        and producer["git_inputs"] == admission["inputs"]
        and type(producer["artifact"]["id"]) is int
        and producer["artifact"]["id"] > 0
        and re.fullmatch(_REPAIR_DIGEST, producer["artifact"]["digest"]) is not None,
        "publisher_repair_imported_original_artifact",
    )
    return dict(
        observed,
        producer_run=str(producer["run_id"]),
        producer_head=producer["head"],
        producer_artifact=str(producer["artifact"]["id"]),
        producer_digest=producer["artifact"]["digest"],
    )


_REPAIR_INPUT_STEP = "Verify delegated publisher repair input"
_REPAIR_BUILD_STEP = "Build source-patched Caddy candidate"
_REPAIR_IMPORT_STEP = "Import and bind exact retained Caddy candidate"
_REPAIR_DECISION_STEP = "Decide source-qualified Caddy inventory and current native controls"
_REPAIR_UPLOAD_STEP = "Upload Caddy contract evidence"


_CADDY_REPAIR_ZIP_NAME = "caddy-contract-evidence.zip"
_REPAIR_UPLOAD_CHECK = "Verify published repair evidence transport"
_CADDY_REPAIR_DIRECTORY_MAX = 2 * 1024**2
_CADDY_REPAIR_MEMBER_LIMITS = {
    "source-decision.json": 2 * 1024**2,
    "admission.json": 2 * 1024**2,
    "controls/native-controls.json": 2 * 1024**2,
    "loaded-runtime/observation.json": 2 * 1024**2,
    "strict-control.raw.json": 32 * 1024**2,
    "candidate.json": 2 * 1024**2,
    "candidate.docker.tar": 512 * 1024**2,
    "original-producer.json": 2 * 1024**2,
}


def _require_caddy_repair_member_size(name: str, size: int) -> None:
    from scripts.ci.prometheus_source_image import require

    require(0 < size <= _CADDY_REPAIR_MEMBER_LIMITS[name], "publisher_repair_bounded_native_member")


def pack_caddy_repair_evidence(
    source: Path, target: Path, deadline: float, *, producer: tuple[int, str] | None = None
) -> tuple[int, str]:
    """Produce the actual single ZIP sent by the repair uploader, preserving logical paths and modes."""
    from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo
    from scripts.ci.prometheus_source_image import (
        check_deadline,
        file_hash,
        real_directory,
        require,
    )

    real_directory(source)
    real_directory(target.parent)
    require(
        target.name == _CADDY_REPAIR_ZIP_NAME and not target.is_relative_to(source),
        "publisher_repair_transport_path",
    )

    def inventory() -> dict[str, os.stat_result]:
        files: dict[str, os.stat_result] = {}
        for leaf in source.rglob("*"):
            check_deadline(deadline)
            relative = leaf.relative_to(source)
            if any(part.startswith(".") for part in relative.parts):
                # Preserve the existing upload-artifact default for hidden evidence.
                continue
            info = leaf.lstat()
            name = relative.as_posix()
            require(
                not leaf.is_symlink()
                and name.isascii()
                and "\\" not in name
                and all(part not in ("", ".", "..") for part in name.split("/")),
                "publisher_repair_transport_path",
            )
            if stat.S_ISDIR(info.st_mode):
                continue
            require(
                stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and len(files) < 4096,
                "publisher_repair_transport_member",
            )
            if name in _CADDY_REPAIR_MEMBER_LIMITS:
                _require_caddy_repair_member_size(name, info.st_size)
            files[name] = info
        require(bool(files), "publisher_repair_empty_transport")
        return files

    files = inventory()
    with target.open("x+b") as output:
        try:
            with ZipFile(output, "w", compression=ZIP_DEFLATED, compresslevel=6) as archive:
                for name, info in sorted(files.items()):
                    check_deadline(deadline)
                    path = source / name
                    member = ZipInfo(name)
                    member.create_system = 3
                    member.external_attr = info.st_mode << 16
                    member.compress_type = ZIP_DEFLATED
                    member.file_size = info.st_size
                    with (
                        os.fdopen(
                            os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
                        ) as stream,
                        archive.open(member, "w") as sink,
                    ):
                        before = os.fstat(stream.fileno())
                        require(
                            (before.st_dev, before.st_ino, before.st_size, before.st_ctime_ns)
                            == (info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns),
                            "publisher_repair_transport_source_drift",
                        )
                        for chunk in iter(lambda: stream.read(1024**2), b""):
                            check_deadline(deadline)
                            sink.write(chunk)
                            require(
                                output.tell() <= _REPAIR_ARCHIVE_MAX,
                                "publisher_repair_zip_transport_bound",
                            )
            size = output.tell()
            require(0 < size <= _REPAIR_ARCHIVE_MAX, "publisher_repair_zip_transport_bound")
            after = inventory()
            require(
                after.keys() == files.keys()
                and all(
                    (a.st_dev, a.st_ino, a.st_size, a.st_ctime_ns, a.st_mode)
                    == (
                        files[n].st_dev,
                        files[n].st_ino,
                        files[n].st_size,
                        files[n].st_ctime_ns,
                        files[n].st_mode,
                    )
                    for n, a in after.items()
                ),
                "publisher_repair_transport_source_drift",
            )
            output.flush()
            if producer is not None:
                _publisher_zip_record(output, size, *producer, deadline=deadline)
            digest = file_hash(target, deadline, maximum_bytes=_REPAIR_ARCHIVE_MAX)
        except BaseException as primary:
            try:
                target.unlink()
            except OSError as cleanup:
                primary.add_note("Caddy ZIP scratch cleanup also failed: " + type(cleanup).__name__)
            raise
    return size, digest


def caddy_uploaded_repair_id(env: dict[str, str]) -> str:
    from scripts.ci.prometheus_source_image import require

    ident, size = env["CADDY_UPLOADED_ID"], env["CADDY_REPAIR_ZIP_BYTES"]
    digest = env["CADDY_REPAIR_ZIP_SHA256"]
    require(
        re.fullmatch(_REPAIR_ID, ident) is not None
        and re.fullmatch(_REPAIR_ID, size) is not None
        and int(size) <= _REPAIR_ARCHIVE_MAX
        and re.fullmatch(r"[0-9a-f]{64}", digest) is not None
        and env["CADDY_UPLOADED_DIGEST"] == digest,
        "publisher_repair_uploaded_transport",
    )
    return ident


def verify_repair_evidence_upload(artifact: dict[str, Any], env: dict[str, str]) -> None:
    from scripts.ci.prometheus_source_image import require

    ident = caddy_uploaded_repair_id(env)
    relation = artifact.get("workflow_run")
    require(
        type(artifact.get("id")) is int
        and artifact["id"] == int(ident)
        and type(artifact.get("size_in_bytes")) is int
        and artifact["size_in_bytes"] == int(env["CADDY_REPAIR_ZIP_BYTES"])
        and artifact.get("digest") == "sha256:" + env["CADDY_REPAIR_ZIP_SHA256"]
        and artifact.get("name") == _CADDY_REPAIR_ZIP_NAME
        and artifact.get("expired") is False
        and _publisher_time(artifact["expires_at"]) >= _publisher_time(env["CADDY_SOURCE_HORIZON"])
        and type(relation) is dict
        and relation.get("id") == int(env["GITHUB_RUN_ID"])
        and env["GITHUB_RUN_ATTEMPT"] == "1"
        and relation.get("head_sha") == env["GITHUB_SHA"]
        and relation.get("repository_id") == relation.get("head_repository_id") == 1043311030,
        "publisher_repair_uploaded_transport",
    )


_CADDY_TERMINAL_CONCLUSIONS = frozenset(
    {
        "success",
        "failure",
        "cancelled",
        "skipped",
        "timed_out",
        "neutral",
        "action_required",
        "stale",
        "startup_failure",
    }
)


def caddy_forward_run_lifecycle(
    previous: list[dict[str, Any]], current: list[dict[str, Any]]
) -> bool:
    """A single bounded re-read is eligible only for forward lifecycle-only movement."""
    from scripts.ci.prometheus_source_image import QualificationError, exact_data

    allowed = {
        "requested": {"queued", "pending", "waiting", "in_progress", "completed"},
        "queued": {"in_progress", "completed"},
        "waiting": {"queued", "in_progress", "completed"},
        "pending": {"queued", "in_progress", "completed"},
        "in_progress": {"completed"},
        "completed": set(),
    }
    fields = {"status", "conclusion", "updated_at"}
    if len(previous) != len(current):
        return False
    try:
        for old, new in zip(previous, current, strict=True):
            exact_data(
                {k: v for k, v in old.items() if k not in fields},
                {k: v for k, v in new.items() if k not in fields},
            )
            for row in (old, new):
                if row["status"] not in allowed or (
                    (row["conclusion"] not in _CADDY_TERMINAL_CONCLUSIONS)
                    if row["status"] == "completed"
                    else row["conclusion"] is not None
                ):
                    return False
            if _publisher_time(new["updated_at"]) < _publisher_time(old["updated_at"]):
                return False
            if old["status"] == new["status"]:
                if old["conclusion"] != new["conclusion"]:
                    return False
            elif new["status"] not in allowed[old["status"]]:
                return False
        return True
    except (QualificationError, KeyError, TypeError, ValueError):
        return False


CADDY_RUN_HISTORY_PATH = (
    "/actions/workflows/frontend-ci.yml/runs?created=%3E%3D2026-10-28T00%3A00%3A00Z"
)


def _caddy_history_prepend(
    before: list[dict[str, Any]],
    after: list[dict[str, Any]],
    added: int,
) -> bool:
    """Prove one page or less was prepended to this workflow's observed run sequence."""
    if not before or not 0 < added <= 100 or len(after) < added + len(before):
        return False
    first = after[0].get("run_number")
    if type(first) is not int or first < len(after):
        return False
    for index, row in enumerate(after):
        repo = row.get("repository")
        if (
            type(repo) is not dict
            or type(repo.get("id")) is not int
            or repo["id"] != 1043311030
            or repo.get("full_name") != CADDY_REPOSITORY
            or type(row.get("workflow_id")) is not int
            or row["workflow_id"] != _REPAIR_CADDY_WORKFLOW
            or row.get("path") != ".github/workflows/frontend-ci.yml"
            or type(row.get("run_number")) is not int
            or row["run_number"] != first - index
        ):
            return False
    return caddy_forward_run_lifecycle(
        after[:added], after[:added]
    ) and caddy_forward_run_lifecycle(before, after[added : added + len(before)])


def caddy_stable_pages(
    read: Callable[[str], Any], path: str, key: str, remaining: Callable[[float], float]
) -> list[dict[str, Any]]:
    """Always require two equal complete reads, even after a bounded history restart."""
    from scripts.ci.prometheus_source_image import QualificationError, exact_data

    history = path == CADDY_RUN_HISTORY_PATH and key == "workflow_runs"
    source_history = (
        key == "workflow_runs"
        and re.fullmatch(r"/actions/workflows/frontend-ci\.yml/runs\?head_sha=[0-9a-f]{40}", path)
        is not None
    )
    previous: list[dict[str, Any]] | None = None
    # One concurrent insertion may interrupt either of the first two traversals.
    # Retain both observed fragments for verification. Neither counts as a complete read.
    interrupted: tuple[int, int, list[dict[str, Any]], int, list[dict[str, Any]]] | None = None
    moved = False
    for observation in range(4):
        rows: list[dict[str, Any]] = []
        identities: set[int] = set()
        total = None
        for page in range(1, 101):
            remaining(1)
            separator = "&" if "?" in path else "?"
            response = read(path + separator + "per_page=100&page=" + str(page))
            count = response["total_count"]
            if type(count) is not int or not 0 <= count <= 10000 or type(response[key]) is not list:
                raise ValueError("Caddy API inventory shape")
            if total is None:
                total = count
            if len(response[key]) != min(100, count - len(rows)):
                raise ValueError("Caddy API inventory incomplete or changed")
            if count != total:
                if (
                    not history
                    or moved
                    or not 0 < count - total <= 100
                    or any(type(item) is not dict for item in response[key])
                ):
                    raise ValueError("Caddy API inventory incomplete or changed")
                if previous is not None:
                    if len(previous) != total:
                        raise ValueError("Caddy API inventory incomplete or changed")
                    exact_data(previous[: len(rows)], rows)
                # A prepend can move the same run across a page boundary.
                # Verify its intermediate state before comparing either fragment
                # with a later complete traversal.
                before = previous if previous is not None else rows
                added = count - total
                start = len(rows) - added
                overlap = before[start : start + len(response[key])]
                if not caddy_forward_run_lifecycle(overlap, response[key][: len(overlap)]):
                    raise ValueError("Caddy API history overlap changed")
                interrupted = (count, added, before, len(rows), response[key])
                previous = None
                moved = True
                break
            for row in response[key]:
                if type(row) is not dict:
                    raise ValueError("Caddy API row shape")
                identity = row.get("id")
                if type(identity) is not int or identity <= 0:
                    raise ValueError("Caddy native positive ID required")
                if identity in identities:
                    raise ValueError("Caddy duplicate API identity")
                identities.add(identity)
                rows.append(row)
            if len(rows) == total:
                break
        else:
            raise ValueError("Caddy API pagination bound")
        if len(rows) != total:
            continue
        if interrupted is not None:
            expected, added, before, offset, fragment = interrupted
            if (
                len(rows) != expected
                or not _caddy_history_prepend(before, rows, added)
                or not caddy_forward_run_lifecycle(fragment, rows[offset : offset + len(fragment)])
            ):
                raise ValueError("Caddy API inventory incomplete or changed")
            interrupted = None
        if previous is not None:
            try:
                exact_data(previous, rows)
            except QualificationError:
                if (
                    observation != 1
                    or moved
                    or not (history or source_history)
                    or not (
                        caddy_forward_run_lifecycle(previous, rows)
                        or (
                            history
                            and _caddy_history_prepend(previous, rows, len(rows) - len(previous))
                        )
                    )
                ):
                    raise ValueError("Caddy API same-count inventory replacement") from None
                moved = True
            else:
                return rows
        previous = rows
    raise ValueError("Caddy API same-count inventory replacement")


def _publisher_artifact_record(
    read: Callable[[str], Any],
    artifact: dict[str, Any],
    run: dict[str, Any],
    cache: dict[tuple[int, str], dict[str, str]],
    *,
    main_import: dict[str, str] | None = None,
) -> dict[str, str]:
    from io import BytesIO
    from scripts.ci.prometheus_source_image import require

    ident, digest = artifact["id"], artifact["digest"]
    require(
        type(ident) is int
        and ident > 0
        and re.fullmatch(_REPAIR_DIGEST, digest) is not None
        and artifact["name"]
        == ("caddy-contract-evidence" if main_import is not None else _CADDY_REPAIR_ZIP_NAME)
        and artifact["expired"] is False
        and type(artifact["size_in_bytes"]) is int
        and 0 < artifact["size_in_bytes"] <= _REPAIR_ARCHIVE_MAX
        and artifact["workflow_run"]["id"] == run["id"]
        and artifact["workflow_run"]["head_sha"] == run["head_sha"]
        and artifact["workflow_run"]["repository_id"]
        == artifact["workflow_run"]["head_repository_id"]
        == 1043311030,
        "publisher_repair_native_artifact_identity",
    )
    key = (ident, digest)
    if main_import is not None or key not in cache:
        raw = read(f"/actions/artifacts/{ident}/zip")
        require(
            type(raw) is bytes
            and len(raw) == artifact["size_in_bytes"]
            and "sha256:" + hashlib.sha256(raw).hexdigest() == digest,
            "publisher_repair_native_artifact_bytes",
        )
        record = _publisher_zip_record(
            BytesIO(raw), len(raw), run["id"], run["head_sha"], main_import=main_import
        )
        if main_import is not None:
            return record
        cache[key] = record
    return dict(cache[key])


def _publisher_zip_record(
    source: BinaryIO,
    size: int,
    run_id: int,
    head_sha: str,
    *,
    deadline: float | None = None,
    main_import: dict[str, str] | None = None,
) -> dict[str, str]:
    """Check the same ZIP bytes and native decision before upload and after authenticated download."""
    from io import BufferedIOBase
    from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo
    from scripts.ci.prometheus_source_image import check_deadline, exact_data, one_object, require

    class DirectoryStream(BufferedIOBase):
        inspecting = True

        def read(self, length: int | None = -1, /) -> bytes:
            check_deadline(deadline)
            if self.inspecting:
                requested = size - source.tell() if length is None or length < 0 else length
                require(
                    requested <= _CADDY_REPAIR_DIRECTORY_MAX, "publisher_repair_zip_directory_bound"
                )
            return source.read(-1 if length is None else length)

        def seek(self, offset: int, whence: int = 0, /) -> int:
            return source.seek(offset, whence)

        def tell(self) -> int:
            return source.tell()

        def seekable(self) -> bool:
            return source.seekable()

    stream = DirectoryStream()
    with ZipFile(stream) as archive:
        stream.inspecting = False
        members = archive.infolist()
        require(
            0 < len(members) <= 4096 and len({m.filename for m in members}) == len(members),
            "publisher_repair_artifact_member_inventory",
        )

        def member(name: str) -> ZipInfo:
            matches = [m for m in members if m.filename == name]
            require(len(matches) == 1, "publisher_repair_missing_checked_input_record")
            item = matches[0]
            require(
                item.orig_filename == name
                and not item.is_dir()
                and not item.flag_bits & 1
                and stat.S_IFMT(item.external_attr >> 16) in (0, stat.S_IFREG)
                and item.compress_type in (ZIP_STORED, ZIP_DEFLATED),
                "publisher_repair_bounded_native_member",
            )
            _require_caddy_repair_member_size(name, item.file_size)
            return item

        decision_raw = archive.read(member("source-decision.json"))
        decision = one_object(decision_raw)
        admission = one_object(archive.read(member("admission.json")))
        control = one_object(archive.read(member("controls/native-controls.json")))
        runtime = archive.read(member("loaded-runtime/observation.json"))
        if main_import is None:
            data = decision.get("publisher_dispatch")
            require(type(data) is dict, "publisher_repair_missing_checked_input_record")
            initial = {
                key: value
                for key, value in data.items()
                if key
                not in {"producer_run", "producer_head", "producer_artifact", "producer_digest"}
            }
            if data.get("action") == "candidate-D":
                initial["producer_run"] = str(run_id)
            require(
                admission.get("publisher_repair") == initial,
                "publisher_repair_archived_admission_differs",
            )
        else:
            require("publisher_dispatch" not in decision, "caddy_main_import_is_not_a_dispatch")
            exact_data(admission["publisher_repair"], main_import)
            data = main_import
        strict = archive.read(member("strict-control.raw.json"))
        require(
            decision.get("decision") == "source_CVE116587_correction_with_unsuppressed_scan"
            and decision.get("CD_release_accepted") is False
            and decision.get("runtime_observation_sha256") == hashlib.sha256(runtime).hexdigest()
            and control.get("cleanup") is True
            and type(decision["strict_conversion"].get("native_exit")) is int
            and decision["strict_conversion"]["native_exit"] == 0
            and decision["strict_conversion"].get("sha256") == hashlib.sha256(strict).hexdigest()
            and decision.get("current_head") == head_sha
            and admission.get("current_head") == head_sha
            and admission.get("current_run_id") == run_id
            and type(admission.get("current_run_attempt")) is int
            and (
                admission["current_run_attempt"] > 0
                if main_import is not None
                else admission["current_run_attempt"] == 1
            )
            and str(admission.get("source_pr")) == data["pr"]
            and isinstance(admission.get("inputs"), dict)
            and bool(admission["inputs"]),
            "publisher_repair_retained_native_decision",
        )
        if main_import is None and data.get("action") == "candidate-D":
            candidate = one_object(archive.read(member("candidate.json")))
            image = member("candidate.docker.tar")
            require(
                admission["mode"] == "build"
                and candidate["inputs"] == admission["inputs"]
                and candidate["producer_run_id"] == run_id
                and candidate["producer_run_attempt"] == 1
                and candidate["producer_head"] == head_sha
                and candidate["archive_bytes"] == image.file_size
                and candidate["image_config_id"] == decision["image"]
                and candidate["source_decision_sha256"] == hashlib.sha256(decision_raw).hexdigest(),
                "publisher_repair_retained_build",
            )
            digest_image = hashlib.sha256()
            with archive.open(image) as stream_image:
                for chunk in iter(lambda: stream_image.read(1024**2), b""):
                    digest_image.update(chunk)
            require(
                digest_image.hexdigest() == candidate["archive_sha256"],
                "publisher_repair_retained_build_bytes",
            )
        elif main_import is not None or data.get("action") == "contract":
            prior = one_object(archive.read(member("original-producer.json")))
            original_artifact = data["action"] == "candidate-D"
            artifact = data["artifact" if original_artifact else "producer_artifact"]
            digest = data["artifact_digest" if original_artifact else "producer_digest"]
            require(
                admission["mode"] == "reuse"
                and prior == admission["producer"]
                and prior["git_inputs"] == admission["inputs"]
                and (
                    str(prior["run_id"]),
                    prior["head"],
                    str(prior["artifact"]["id"]),
                    prior["artifact"]["digest"],
                )
                == (
                    data["producer_run"],
                    data["producer_head"],
                    artifact,
                    digest,
                )
                and not {"candidate.json", "candidate.docker.tar"}.intersection(
                    m.filename for m in members
                ),
                "publisher_repair_retained_import",
            )
            if main_import is not None:
                exact_data(prior, admission["producer"])
                exact_data(
                    [admission["current_run_id"], admission["source_pr"]],
                    [run_id, int(main_import["pr"])],
                )
                require(
                    type(prior["run_attempt"]) is int
                    and prior["run_attempt"] == 1
                    and type(prior["job_id"]) is int
                    and prior["job_id"] > 0,
                    "caddy_main_import_original_job",
                )
                return {
                    "main_attempt": str(admission["current_run_attempt"]),
                    "producer_job": str(prior["job_id"]),
                    "producer_artifact": artifact,
                    "producer_digest": digest,
                }
    keys = {
        "pr",
        "base",
        "controller",
        "callers",
        "source",
        "q",
        "s",
        "c",
        "zip",
        "manifest",
        "action",
        "input",
        "run",
        "job",
        "started",
        "producer_run",
        "source_horizon",
        "expires",
    }
    keys.add("producer_head")
    if isinstance(data, dict) and data.get("action") == "contract":
        keys.update(("producer_artifact", "producer_digest"))
    require(
        type(data) is dict
        and set(data) == keys
        and all(type(v) is str for v in data.values())
        and decision.get("current_head") == head_sha,
        "publisher_repair_missing_checked_input_record",
    )
    return dict(data)


def _publisher_checked_upload_window(
    job: dict[str, Any],
    required: tuple[str, ...] = (_REPAIR_INPUT_STEP, _REPAIR_UPLOAD_STEP, _REPAIR_UPLOAD_CHECK),
) -> tuple[datetime, datetime]:
    """Bind the raw repair upload to its unique completed input and verification steps."""
    from scripts.ci.prometheus_source_image import require

    selected = [step for step in job["steps"] if step["name"] in required]
    require(
        [step["name"] for step in selected] == list(required),
        "publisher_repair_positive_native_step",
    )
    cursor = _publisher_time(job["started_at"])
    completed = _publisher_time(job["completed_at"])
    for step in selected:
        require(
            step["status"] == "completed" and step["conclusion"] == "success",
            "publisher_repair_positive_native_step",
        )
        begin, finish = _publisher_time(step["started_at"]), _publisher_time(step["completed_at"])
        require(cursor <= begin <= finish <= completed, "publisher_repair_positive_native_step")
        cursor = finish
    return _publisher_time(selected[-2]["started_at"]), cursor


def _publisher_dispatch_inventory(
    read: Callable[[str], Any],
    pr: dict[str, Any],
    material: dict[str, str],
    horizon: str,
    *,
    renewal_originals: dict[str, tuple[dict[str, Any], dict[str, Any]]] | None = None,
) -> list[dict[str, str]]:
    from scripts.ci.prometheus_source_image import exact_data, require

    cache: dict[tuple[int, str], dict[str, str]] = {}
    w = material["callers"]
    endpoint = (
        "/actions/workflows/frontend-ci.yml/runs?event=workflow_dispatch"
        f"&head_sha={w}&per_page=100&page=1"
    )

    def observe() -> tuple[list[Any], list[dict[str, str]]]:
        listing = read(endpoint)
        rows = listing["workflow_runs"]
        require(
            type(listing["total_count"]) is int
            and type(rows) is list
            and len(rows) == listing["total_count"] <= 100
            and len({r["id"] for r in rows}) == len(rows),
            "publisher_repair_complete_dispatch_inventory",
        )
        receipts = []
        snapshot: list[Any] = [
            [
                {
                    key: r[key]
                    for key in (
                        "id",
                        "event",
                        "path",
                        "head_sha",
                        "head_branch",
                        "workflow_id",
                        "repository",
                        "head_repository",
                    )
                }
                for r in rows
            ]
        ]
        for listed in rows:
            if listed["head_branch"] != pr["head"]["ref"]:
                continue
            run_id = listed["id"]
            require(
                type(run_id) is int
                and run_id > 0
                and type(listed["run_attempt"]) is int
                and listed["run_attempt"] >= 1,
                "publisher_repair_dispatch_first_attempt",
            )
            run, job = _publisher_attempt_job(
                read, run_id, 1, w, "frontend-ci.yml", "caddy-contract", "workflow_dispatch"
            )
            require(
                run["workflow_id"] == _REPAIR_CADDY_WORKFLOW
                and all(
                    run[key] == listed[key]
                    for key in ("id", "event", "path", "head_sha", "head_branch", "workflow_id")
                ),
                "publisher_repair_terminal_run",
            )
            snapshot.append([run, job])
            if (
                not _publisher_account(run["actor"])
                or not _publisher_account(run["triggering_actor"])
                or run["status"] != "completed"
                or run["conclusion"] != "success"
                or job is None
                or job["status"] != "completed"
                or job["conclusion"] != "success"
            ):
                continue
            steps = job["steps"]
            gates = [row for row in steps if row["name"] == _REPAIR_INPUT_STEP]
            if not gates or (len(gates) == 1 and gates[0]["conclusion"] == "skipped"):
                continue
            require(
                len(gates) == 1
                and gates[0]["status"] == "completed"
                and gates[0]["conclusion"] == "success",
                "publisher_repair_terminal_input_gate",
            )
            start = _publisher_time(listed["created_at"])
            complete = _publisher_time(job["completed_at"])
            if complete >= start + _REPAIR_WINDOW:
                continue
            upload_start, verification_end = _publisher_checked_upload_window(job)
            artifacts = read(f"/actions/runs/{run_id}/artifacts?per_page=100&page=1")
            require(
                type(artifacts["total_count"]) is int
                and len(artifacts["artifacts"]) == artifacts["total_count"] <= 100,
                "publisher_repair_complete_run_artifacts",
            )
            found = [
                row
                for row in artifacts["artifacts"]
                if row["name"] == _CADDY_REPAIR_ZIP_NAME
                and upload_start <= _publisher_time(row["created_at"]) <= verification_end
            ]
            snapshot.append(found)
            require(len(found) == 1, "publisher_repair_missing_native_artifact")
            record = _publisher_artifact_record(read, found[0], run, cache)
            require(
                _publisher_time(found[0].get("expires_at")) >= _publisher_time(horizon)
                and _publisher_time(record.get("expires"))
                == _publisher_time(record["started"]) + _REPAIR_WINDOW
                and _publisher_time(found[0]["expires_at"])
                >= _publisher_time(record.get("source_horizon")),
                "publisher_repair_evidence_lifetime",
            )
            action = record.get("action")
            require(
                action in ("candidate-D", "contract")
                and record.get("run") == str(run_id)
                and record.get("job") == str(job["id"])
                and record.get("callers") == w
                and record.get("pr") == str(pr["number"])
                and _publisher_time(record.get("started")) == _publisher_time(listed["created_at"]),
                "publisher_repair_terminal_record_binding",
            )
            if action == "candidate-D":
                native = ("Charge Build source-patched Caddy candidate budget", _REPAIR_BUILD_STEP)
                alternative = _REPAIR_IMPORT_STEP
                require(
                    record.get("producer_run") == str(run_id) and record.get("producer_head") == w,
                    "publisher_repair_original_build",
                )
            else:
                native = ("Download original retained Caddy candidate", _REPAIR_IMPORT_STEP)
                alternative = _REPAIR_BUILD_STEP
                require(
                    re.fullmatch(_REPAIR_ID, record.get("producer_run", ""))
                    and record["producer_run"] != str(run_id),
                    "publisher_repair_original_reuse",
                )
                prior_id = int(record["producer_run"])
                prior_head = record["producer_head"]
                require(
                    re.fullmatch(_REPAIR_SHA, prior_head) is not None
                    and re.fullmatch(_REPAIR_ID, record["producer_artifact"])
                    and re.fullmatch(_REPAIR_DIGEST, record["producer_digest"]),
                    "publisher_repair_original_reuse",
                )
                earlier, original_job = _publisher_attempt_job(
                    read,
                    prior_id,
                    1,
                    prior_head,
                    "frontend-ci.yml",
                    "caddy-contract",
                    "workflow_dispatch",
                )
                original_artifact = read("/actions/artifacts/" + record["producer_artifact"])
                original_uploads = [
                    step
                    for step in (original_job or {}).get("steps", [])
                    if step["name"] == _REPAIR_UPLOAD_STEP
                ]
                prepared_repair = any(
                    step["name"] == _REPAIR_INPUT_STEP and step["conclusion"] == "success"
                    for step in (original_job or {}).get("steps", [])
                )
                raw_transport = prepared_repair and any(
                    step["name"] == _REPAIR_UPLOAD_CHECK
                    for step in (original_job or {}).get("steps", [])
                )
                require(
                    original_job is not None
                    and earlier["head_branch"] == original_job["head_branch"] == pr["head"]["ref"]
                    and earlier["status"] == original_job["status"] == "completed"
                    and earlier["conclusion"] == original_job["conclusion"] == "success"
                    and _publisher_account(earlier["actor"])
                    and _publisher_account(earlier["triggering_actor"])
                    and _publisher_time(original_job["completed_at"])
                    < _publisher_time(listed["created_at"])
                    and all(
                        len(
                            [
                                s
                                for s in original_job["steps"]
                                if s["name"] == name
                                and s["status"] == "completed"
                                and s["conclusion"] == "success"
                            ]
                        )
                        == 1
                        for name in (_REPAIR_BUILD_STEP, _REPAIR_DECISION_STEP, _REPAIR_UPLOAD_STEP)
                    )
                    and original_artifact["id"] == int(record["producer_artifact"])
                    and original_artifact["digest"] == record["producer_digest"]
                    and original_artifact["name"]
                    == (_CADDY_REPAIR_ZIP_NAME if raw_transport else "caddy-contract-evidence")
                    and len(original_uploads) == 1
                    and _publisher_time(original_uploads[0]["started_at"])
                    <= _publisher_time(original_artifact["created_at"])
                    <= _publisher_time(original_job["completed_at"])
                    and (
                        not raw_transport
                        or len(
                            [
                                step
                                for step in original_job["steps"]
                                if step["name"] == _REPAIR_UPLOAD_CHECK
                                and step["status"] == "completed"
                                and step["conclusion"] == "success"
                            ]
                        )
                        == 1
                    )
                    and original_artifact["expired"] is False
                    and original_artifact["workflow_run"]["id"] == prior_id
                    and original_artifact["workflow_run"]["head_sha"] == prior_head
                    and original_artifact["workflow_run"]["repository_id"]
                    == original_artifact["workflow_run"]["head_repository_id"]
                    == 1043311030,
                    "publisher_repair_original_D_native_binding",
                )
                if renewal_originals is not None and original_job is not None:
                    # Only the selected historical grant has to qualify for the ordinary reader.
                    renewal_originals[record["run"]] = original_job, original_artifact
                snapshot.append([earlier, original_job, original_artifact])
            required = (
                "Admit existing Caddy producer or exact retained subject",
                _REPAIR_INPUT_STEP,
                *native,
                _REPAIR_DECISION_STEP,
                _REPAIR_UPLOAD_STEP,
                _REPAIR_UPLOAD_CHECK,
            )
            selected = [r for r in steps if r["name"] in required]
            idle = [r for r in steps if r["name"] == alternative]
            require(
                len(idle) == 1
                and idle[0]["conclusion"] == "skipped"
                and [r["name"] for r in selected] == list(required),
                "publisher_repair_selected_operation_steps",
            )
            start = _publisher_time(listed["created_at"])
            complete = _publisher_time(job["completed_at"])
            cursor = _publisher_time(job["started_at"])
            require(
                start <= _publisher_time(run["run_started_at"]) <= cursor and cursor <= complete,
                "publisher_repair_dispatch_window",
            )
            upload_start, verification_end = _publisher_checked_upload_window(job, required)
            require(
                upload_start <= _publisher_time(found[0]["created_at"]) <= verification_end,
                "publisher_repair_original_uploaded_artifact",
            )
            record.update(
                created=job["completed_at"],
                expires=_publisher_utc(start + _REPAIR_WINDOW),
                artifact=str(found[0]["id"]),
                artifact_digest=found[0]["digest"],
            )
            receipts.append(record)
        return snapshot, sorted(
            receipts, key=lambda r: (_publisher_time(r["started"]), int(r["run"]))
        )

    snapshot, first = observe()
    later, second = observe()
    exact_data(snapshot, later)
    exact_data(first, second)
    for old, new in zip(first, first[1:]):
        require(
            _publisher_time(old["expires"]) <= _publisher_time(new["started"]),
            "publisher_repair_competing_dispatches",
        )
    # Only after counting competing native choices is their original input compared to the expected subject.
    builds: set[str] = set()
    for receipt in first:
        require(
            all(receipt.get(k) == v for k, v in material.items())
            and receipt.get("input") == publisher_repair_input(material, receipt["action"]),
            "publisher_repair_terminal_subject_or_input",
        )
        if receipt["action"] == "candidate-D":
            require(not builds, "publisher_repair_duplicate_spent_build")
            builds.add(receipt["run"])
    return first


def publisher_repair_dispatch(
    read: Callable[[str], Any],
    pr: dict[str, Any],
    *,
    historical: bool = False,
    subject: dict[str, str] | None = None,
    current_event: bool = False,
    ordinary_source: list[tuple[datetime, int]] | None = None,
) -> dict[str, str] | None:
    from scripts.ci.prometheus_source_image import QualificationError, exact_data, require

    require(pr["head"].get("ref") != _POSTGRES_RECEIVER_BRANCH, "postgres_receiver_no_dispatch")
    base, controller, callers = publisher_repair_head(read, pr, historical=historical)
    _publisher_repair_material(read, base, controller, callers, pr)
    horizons: list[datetime] = []
    accepted = _publisher_input_source(read, base, controller, callers, horizons)
    require(len(horizons) == 3, "publisher_repair_source_horizon")
    horizon = _publisher_utc(min(horizons))
    require(subject is None or subject == accepted, "publisher_repair_independent_AM_subject")
    data = {
        "pr": str(pr["number"]),
        "base": base,
        "controller": controller,
        "callers": callers,
        **accepted,
    }
    result = _publisher_live_dispatch(read, pr, data) if current_event else None
    renewal_originals: dict[str, tuple[dict[str, Any], dict[str, Any]]] | None = (
        {} if ordinary_source is not None else None
    )
    records = _publisher_dispatch_inventory(
        read, pr, data, horizon, renewal_originals=renewal_originals
    )
    if result is not None:
        exact_data(result, _publisher_live_dispatch(read, pr, data))
    fresh = read(f"/pulls/{pr['number']}")
    require(
        fresh["number"] == pr["number"]
        and fresh["state"] == pr["state"]
        and all(
            fresh[side]["sha"] == pr[side]["sha"]
            and fresh[side]["ref"] == pr[side]["ref"]
            and fresh[side]["repo"]["id"] == pr[side]["repo"]["id"] == 1043311030
            for side in ("head", "base")
        )
        and (
            not historical
            or (
                fresh["merge_commit_sha"] == pr["merge_commit_sha"]
                and fresh["merged_at"] == pr["merged_at"]
            )
        ),
        "publisher_repair_PR_drift",
    )
    if not historical:
        _publisher_live_base(read, base)
    if result is not None:
        require(
            not records
            or _publisher_time(records[-1]["expires"]) <= _publisher_time(result["started"]),
            "publisher_repair_active_read_window",
        )
        result["source_horizon"] = horizon
        result["expires"] = _publisher_utc(_publisher_time(result["started"]) + _REPAIR_WINDOW)
        require(
            datetime.now(timezone.utc) < _publisher_time(result["expires"]),
            "publisher_repair_dispatch_window_elapsed",
        )
        prior = [r for r in records if r["action"] == "candidate-D"]
        if result["action"] == "candidate-D":
            require(not prior, "publisher_repair_duplicate_spent_build")
            result["producer_run"] = result["run"]
        return result
    if historical:
        failure = None
        for receipt in reversed(records):
            if _publisher_time(receipt["created"]) >= _publisher_time(pr["merged_at"]):
                continue
            try:
                publisher_repair_completed_reads(read, pr, receipt)
            except QualificationError as exc:
                if str(exc) not in {
                    "publisher_repair_missing_authorized_native_" + job
                    for _, job in _REPAIR_NATIVE_STEPS
                }:
                    raise
                failure = exc
            else:
                if ordinary_source is not None and renewal_originals is not None:
                    # A direct D already passed the raw upload and archive checks above.
                    expiry, job_id = min(horizons), int(receipt["job"])
                    if receipt["action"] == "contract":
                        original_job, original_artifact = renewal_originals[receipt["run"]]
                        require(
                            original_artifact["name"] == _CADDY_REPAIR_ZIP_NAME,
                            "caddy_ordinary_original_raw_transport",
                        )
                        upload_start, verification_end = _publisher_checked_upload_window(
                            original_job
                        )
                        require(
                            upload_start
                            <= _publisher_time(original_artifact["created_at"])
                            <= verification_end,
                            "publisher_repair_original_uploaded_artifact",
                        )
                        expiry = min(expiry, _publisher_time(original_artifact["expires_at"]))
                        job_id = original_job["id"]
                    ordinary_source.append((expiry, job_id))
                return receipt
        if failure is not None:
            raise failure
        if records:
            raise QualificationError("publisher_repair_dispatch_after_merge")
        return None
    now = datetime.now(timezone.utc)
    active = [
        r for r in records if _publisher_time(r["created"]) <= now < _publisher_time(r["expires"])
    ]
    require(len(active) <= 1, "publisher_repair_competing_dispatches")
    return active[0] if active else None


def _publisher_active_step(
    steps: Any, expected: str, job_start: datetime, expires: datetime | None
) -> bool:
    """Corroborate a lagging workflow aggregate with the exact call site's active step."""
    if not isinstance(steps, list) or not all(isinstance(step, dict) for step in steps):
        return False
    active = [step for step in steps if step.get("status") == "in_progress"]
    if len(active) != 1 or sum(step.get("name") == expected for step in steps) != 1:
        return False
    step = active[0]
    if (
        step.get("name") != expected
        or type(step.get("number")) is not int
        or step["number"] <= 0
        or step.get("conclusion", False) is not None
        or step.get("completed_at", False) is not None
        or not isinstance(step.get("started_at"), str)
    ):
        return False
    started = _publisher_time(step["started_at"])
    return job_start <= started and (expires is None or started < expires)


def publisher_repair_run(
    read: Callable[[str], Any],
    grant: dict[str, str],
    selected: str,
    workflow: str,
    job: str,
    *,
    current_step: str = "Prepare exact AM subject before material execution",
) -> None:
    """Bind the actual named running job/attempt to independently designated source and time."""
    from scripts.ci.prometheus_source_image import require

    env = os.environ
    run_id, attempt = env["GITHUB_RUN_ID"], env["GITHUB_RUN_ATTEMPT"]
    require(
        re.fullmatch(_REPAIR_ID, run_id) is not None
        and re.fullmatch(_REPAIR_ID, attempt) is not None,
        "publisher_repair_run_coordinates",
    )
    operation = env["GITHUB_EVENT_NAME"]
    ref = env["GITHUB_REF"]
    caller = ".github/workflows/" + workflow
    require(
        env["GITHUB_JOB"] == job
        and env["GITHUB_WORKFLOW_REF"] == f"{CADDY_REPOSITORY}/{caller}@{ref}"
        and env["GITHUB_REPOSITORY_ID"] == "1043311030",
        "publisher_repair_job_source",
    )
    workflow_sha = env["GITHUB_WORKFLOW_SHA"]
    require(
        re.fullmatch(_REPAIR_SHA, workflow_sha) is not None
        and operation in ("pull_request", "workflow_dispatch", "push"),
        "publisher_repair_executing_workflow",
    )
    if workflow_sha != selected:
        merge = read("/git/commits/" + workflow_sha)
        head = read("/git/commits/" + selected)
        require(
            operation == "pull_request"
            and merge["sha"] == workflow_sha
            and head["sha"] == selected
            and [parent["sha"] for parent in merge["parents"]] == [grant["base"], selected]
            and merge["tree"]["sha"] == head["tree"]["sha"],
            "publisher_repair_executing_merge",
        )
    run, matched = _publisher_attempt_job(
        read, int(run_id), int(attempt), selected, workflow, job, operation
    )
    original = read(f"/actions/runs/{run_id}")
    require(
        all(
            original[key] == run[key]
            for key in ("id", "event", "head_sha", "head_branch", "workflow_id", "path")
        )
        and original["repository"]["id"] == original["head_repository"]["id"] == 1043311030
        and _publisher_time(grant["created"])
        < _publisher_time(original["created_at"])
        <= _publisher_time(run["run_started_at"]),
        "publisher_repair_original_event_after_dispatch",
    )
    started = _publisher_time(run["run_started_at"])
    expiry = _publisher_time(grant["expires"])
    main_caddy = (
        operation == "push"
        and ref == "refs/heads/main"
        and job == "caddy-contract"
        and workflow == "frontend-ci.yml"
    )
    aggregate_live = (
        type(original.get("run_attempt")) is int
        and original["run_attempt"] == int(attempt)
        and all(
            row.get("status") in ("queued", "in_progress") and row.get("conclusion", False) is None
            for row in (run, original)
        )
    )
    job_live = (
        matched is not None
        and matched.get("head_branch") == run["head_branch"]
        and matched.get("status") == "in_progress"
        and matched.get("conclusion", False) is None
        and matched.get("completed_at", False) is None
        and isinstance(matched.get("started_at"), str)
    )
    job_start = _publisher_time(matched["started_at"]) if matched is not None and job_live else None
    in_window = (
        job_start is not None and started <= job_start and (main_caddy or job_start < expiry)
    )
    queued = any(row.get("status") == "queued" for row in (run, original))
    step_live = (
        queued
        and aggregate_live
        and in_window
        and matched is not None
        and job_start is not None
        and _publisher_active_step(
            matched.get("steps"), current_step, job_start, None if main_caddy else expiry
        )
    )
    if not (aggregate_live and job_live and in_window and (not queued or step_live)):
        print(
            "Publisher repair current job rejected "
            + json.dumps(
                {
                    "run": int(run_id),
                    "attempt": int(attempt),
                    "job_id": matched["id"] if matched is not None else None,
                    "aggregate_live": aggregate_live,
                    "queued": queued,
                    "job_live": job_live,
                    "in_window": in_window,
                    "active_step_proven": step_live,
                },
                sort_keys=True,
            ),
            file=sys.stderr,
        )
        require(False, "publisher_repair_actual_job_after_dispatch")


def _publisher_jobs(read: Callable[[str], Any], path: str) -> list[dict[str, Any]]:
    from scripts.ci.prometheus_source_image import require

    first = read(path + "1")
    count = first["total_count"]
    require(type(count) is int and 0 <= count <= 1000, "publisher_repair_job_count")
    jobs: list[dict[str, Any]] = []
    for page in range(1, (count + 99) // 100 + 1):
        result = first if page == 1 else read(path + str(page))
        require(
            result["total_count"] == count and len(result["jobs"]) == min(100, count - len(jobs)),
            "publisher_repair_complete_job_inventory",
        )
        jobs.extend(result["jobs"])
    require(len({row["id"] for row in jobs}) == count, "publisher_repair_distinct_jobs")
    return jobs


def _publisher_attempt_job(
    read: Callable[[str], Any],
    run_id: int,
    attempt: int,
    selected: str,
    workflow: str,
    job: str,
    operation: str,
    *,
    workflow_record: dict[str, Any] | None = None,
    job_inventory: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    from scripts.ci.prometheus_source_image import require

    try:
        run = read(f"/actions/runs/{run_id}/attempts/{attempt}")
    except (KeyError, RuntimeError, ValueError) as error:
        raise ValueError("publisher_repair_missing_native_attempt") from error
    require(type(run) is dict and bool(run), "publisher_repair_missing_native_attempt")
    expected = (
        read("/actions/workflows/" + workflow) if workflow_record is None else workflow_record
    )
    caller = ".github/workflows/" + workflow
    require(
        type(expected["id"]) is int
        and expected["id"] > 0
        and run["path"] == expected["path"] == caller
        and type(run["workflow_id"]) is int
        and run["workflow_id"] == expected["id"]
        and run["event"] == operation
        and type(run["id"]) is int
        and run["id"] == run_id
        and type(run["run_attempt"]) is int
        and run["run_attempt"] == attempt
        and all(
            isinstance(run.get(side), dict)
            and type(run[side].get("id")) is int
            and run[side]["id"] == 1043311030
            for side in ("repository", "head_repository")
        )
        and run["head_sha"] == selected,
        "publisher_repair_actual_run_attempt",
    )
    jobs = _publisher_jobs(
        read, f"/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100&page="
    )
    if job_inventory is not None:
        job_inventory.extend(jobs)
    matches = [row for row in jobs if row["name"] == job]
    require(len(matches) <= 1, "publisher_repair_unique_job")
    if matches:
        matched = matches[0]
        require(
            type(matched["id"]) is int
            and matched["id"] > 0
            and type(matched["run_id"]) is int
            and matched["run_id"] == run_id
            and type(matched.get("run_attempt")) is int
            and matched.get("run_attempt") == attempt
            and matched["head_sha"] == selected,
            "publisher_repair_attempt_job_identity",
        )
    return dict(run), matches[0] if matches else None


_REPAIR_NATIVE_STEPS = {
    ("ci.yml", "lint"): (
        "Prepare exact AM subject before material execution",
        "Native OBS2A checkpoint lifecycle and owned-task challenge",
    ),
    ("cd.yml", "prometheus-image-security-pr"): (
        "Prepare exact AM subject before material execution",
        "Scan accepted AM and execute all four current controls",
        "Run full accepted AM native controls on this runner",
    ),
}


def _publisher_original_pr(
    read: Callable[[str], Any],
    pr: dict[str, Any],
    grant: dict[str, str],
    run: dict[str, Any],
    head: str,
) -> bool:
    """Bind an original PR event even after GitHub clears its run's PR list on merge."""
    from urllib.parse import urlencode
    from scripts.ci.prometheus_source_image import require

    original_created = _publisher_time(run["created_at"])
    entries = run["pull_requests"]
    if (
        type(entries) is not list
        or run["head_branch"] != pr["head"]["ref"]
        or not _publisher_time(pr["created_at"])
        <= original_created
        <= _publisher_time(pr["merged_at"])
    ):
        return False

    def matches(row: dict[str, Any]) -> bool:
        return bool(
            row["number"] == pr["number"]
            and row["head"]["repo"]["id"] == row["base"]["repo"]["id"] == 1043311030
            and row["base"]["ref"] == "main"
        )

    if entries:
        return (
            len(entries) == 1
            and matches(entries[0])
            and entries[0]["head"]["sha"] == head
            and entries[0]["base"]["sha"] == grant["base"]
        )
    associated = read(f"/commits/{head}/pulls?per_page=2")
    if (
        type(associated) is not list
        or len(associated) != 1
        or not matches(associated[0])
        or associated[0]["head"]["ref"] != run["head_branch"]
    ):
        return False
    # Enumerating the head across ALL bases excludes a different contemporaneous
    # PR on the same topic branch. Reuse of the branch later is harmless.
    query = urlencode(
        {
            "state": "all",
            "head": CADDY_REPOSITORY.split("/")[0] + ":" + run["head_branch"],
            "per_page": 100,
        }
    )
    rows = read("/pulls?" + query)
    require(
        type(rows) is list and len(rows) < 100 and len({r["number"] for r in rows}) == len(rows),
        "publisher_repair_complete_original_ref_PRs",
    )
    possible = [
        r
        for r in rows
        if r["head"]["repo"]["id"] == 1043311030
        and r["head"]["ref"] == run["head_branch"]
        and _publisher_time(r["created_at"]) <= original_created
        and (r["closed_at"] is None or original_created <= _publisher_time(r["closed_at"]))
    ]
    return len(possible) == 1 and matches(possible[0])


def publisher_repair_completed_reads(
    read: Callable[[str], Any], pr: dict[str, Any], grant: dict[str, str]
) -> None:
    """Require both native PR job receipts from a permitted, pre-merge source and grant window."""
    from scripts.ci.prometheus_source_image import require

    end = min(_publisher_time(pr["merged_at"]), _publisher_time(grant["expires"]))
    for (workflow, job), required_steps in _REPAIR_NATIVE_STEPS.items():
        workflow_record = read("/actions/workflows/" + workflow)
        caller = ".github/workflows/" + workflow
        require(
            isinstance(workflow_record, dict)
            and type(workflow_record.get("id")) is int
            and workflow_record["id"] > 0
            and workflow_record.get("path") == caller,
            "publisher_repair_original_workflow_identity",
        )
        proven = False
        for head in dict.fromkeys((pr["head"]["sha"], grant["callers"])):
            endpoint = (
                f"/actions/workflows/{workflow}/runs?event=pull_request"
                f"&head_sha={head}&per_page=100&page=1"
            )
            result = read(endpoint)
            runs, total = result["workflow_runs"], result["total_count"]
            require(
                type(total) is int
                and isinstance(runs, list)
                and 0 <= total == len(runs) <= 100
                and all(
                    isinstance(r, dict) and type(r.get("id")) is int and r["id"] > 0 for r in runs
                )
                and len({r["id"] for r in runs}) == total,
                "publisher_repair_complete_head_runs",
            )
            local_runs = []
            for candidate in runs:
                latest = candidate.get("run_attempt")
                require(
                    type(latest) is int and 1 <= latest <= 100,
                    "publisher_repair_attempt_inventory",
                )
                destination, source = candidate.get("repository"), candidate.get("head_repository")
                require(
                    isinstance(destination, dict)
                    and type(destination.get("id")) is int
                    and destination["id"] == 1043311030
                    and isinstance(source, dict)
                    and type(source.get("id")) is int
                    and source["id"] > 0
                    and candidate.get("head_sha") == head
                    and candidate.get("event") == "pull_request"
                    and candidate.get("path") == caller
                    and type(candidate.get("workflow_id")) is int
                    and candidate["workflow_id"] == workflow_record["id"]
                    and isinstance(candidate.get("head_branch"), str)
                    and bool(candidate["head_branch"]),
                    "publisher_repair_original_run_identity",
                )
                if source["id"] == 1043311030:
                    local_runs.append(candidate)
            # A fork can contain the same Git commit. Only local candidates may contribute a job.
            for candidate in local_runs:
                run_id = candidate["id"]
                for attempt in range(candidate["run_attempt"], 0, -1):
                    run, receipt = _publisher_attempt_job(
                        read,
                        run_id,
                        attempt,
                        head,
                        workflow,
                        job,
                        "pull_request",
                        workflow_record=workflow_record,
                    )
                    if (
                        receipt is None
                        or run["status"] != "completed"
                        or receipt["status"] != "completed"
                        or receipt["conclusion"] != "success"
                    ):
                        continue
                    # The attempt endpoint timestamps a re-run independently. The list
                    # row identifies the original event that must belong to this PR.
                    require(
                        all(
                            candidate[key] == run[key]
                            for key in (
                                "id",
                                "head_sha",
                                "head_branch",
                                "workflow_id",
                                "event",
                                "path",
                            )
                        ),
                        "publisher_repair_original_run_identity",
                    )
                    if not _publisher_original_pr(read, pr, grant, candidate, head):
                        continue
                    started = _publisher_time(run["run_started_at"])
                    job_start = _publisher_time(receipt["started_at"])
                    completed = _publisher_time(receipt["completed_at"])
                    if (
                        not _publisher_time(grant["created"])
                        < _publisher_time(candidate["created_at"])
                        <= started
                        <= job_start
                        <= completed
                        < end
                    ):
                        continue
                    selected_steps = [
                        step for step in receipt["steps"] if step["name"] in required_steps
                    ]
                    if [row["name"] for row in selected_steps] == list(required_steps) and all(
                        step["status"] == "completed"
                        and step["conclusion"] == "success"
                        and job_start
                        <= _publisher_time(step["started_at"])
                        <= _publisher_time(step["completed_at"])
                        <= completed
                        for step in selected_steps
                    ):
                        proven = True
                        break
                if proven:
                    break
            if proven:
                break
        require(proven, "publisher_repair_missing_authorized_native_" + job)


def caddy_bound_pr(
    api: Callable[[str], Any],
    selected: str,
    *,
    current_step: str = "Admit existing Caddy producer or exact retained subject",
) -> dict[str, Any]:
    """Bind a designated receiver to the native PR, explicit dispatch or exact main merge."""
    from urllib.parse import urlencode

    from scripts.ci.prometheus_source_image import QualificationError, exact_data

    env = os.environ
    event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_bytes())
    kind, ref = env["GITHUB_EVENT_NAME"], env["GITHUB_REF"]
    if kind == "pull_request":
        snapshot = event["pull_request"]
        number = snapshot["number"]
        if type(number) is not int or ref != f"refs/pull/{number}/merge":
            raise ValueError("Caddy source PR scope differs")
        branches = [snapshot["head"]["ref"]]
    elif kind == "workflow_dispatch":
        if not ref.startswith("refs/heads/") or selected != env["GITHUB_SHA"]:
            raise ValueError("Caddy dispatch must select current accepted PR head")
        if event.get("ref") not in (ref, ref.removeprefix("refs/heads/")):
            raise ValueError(
                "Caddy source branch is not designated by the owner's exact frozen source dispatch"
            )
        branches = [ref.removeprefix("refs/heads/")]
    elif kind == "push":
        if (
            ref != "refs/heads/main"
            or event["ref"] != ref
            or event["after"] != env["GITHUB_SHA"]
            or selected != event["after"]
        ):
            raise ValueError("Caddy source main scope differs")
        branches = list(CADDY_PR_NUMBERS)
    else:
        raise ValueError("Caddy source event not admitted")

    matches = []
    for branch in branches:
        maintenance = branch not in CADDY_PR_NUMBERS
        expected_number = CADDY_PR_NUMBERS.get(branch)
        listed = None
        if expected_number is None:
            # Two records already prove ambiguity. One complete first page binds the only candidate.
            query = urlencode(
                {
                    "state": "open" if maintenance and kind != "push" else "all",
                    "head": CADDY_REPOSITORY.split("/")[0] + ":" + branch,
                    "base": "main",
                    "per_page": 2,
                }
            )
            rows = api("/pulls?" + query)
            if not isinstance(rows, list) or len(rows) > 1:
                raise ValueError("Caddy transition PR lookup is ambiguous")
            if not rows:
                continue
            listed = rows[0]
            if not isinstance(listed, dict):
                raise ValueError("Caddy transition PR identity differs")
            expected_number = listed.get("number")
            if (
                type(expected_number) is not int
                or expected_number <= 0
                or expected_number in CADDY_PR_NUMBERS.values()
            ):
                raise ValueError("Caddy transition PR identity differs")
        pr = api(f"/pulls/{expected_number}")
        if kind == "push":
            state, merged, merge_sha = pr["state"], pr["merged"], pr["merge_commit_sha"]
            if (
                state not in ("open", "closed")
                or type(merged) is not bool
                or (merged and (state != "closed" or merge_sha is None))
                or (
                    merge_sha is not None
                    and (type(merge_sha) is not str or not re.fullmatch(r"[0-9a-f]{40}", merge_sha))
                )
            ):
                raise ValueError("Caddy main merge evidence is invalid")
            if not merged or merge_sha != selected:
                continue
        records = [event["pull_request"], pr] if kind == "pull_request" else [pr]
        if listed is not None:
            if listed.get("state") != pr["state"] or any(
                listed.get(side, {}).get("sha") != pr[side].get("sha") for side in ("head", "base")
            ):
                raise ValueError("Caddy corrective PR listing changed")
            records.append(listed)
        for record in records:
            try:
                exact_data(record["number"], expected_number)
                exact_data(record["head"]["ref"], branch)
                exact_data(record["base"]["ref"], "main")
                for side in ("head", "base"):
                    exact_data(record[side]["repo"]["full_name"], CADDY_REPOSITORY)
                    exact_data(record[side]["repo"]["id"], 1043311030)
            except QualificationError as exc:
                raise ValueError("Caddy original PR identity differs") from exc
            source = record["head"]["sha"]
            if type(source) is not str or not re.fullmatch(r"[0-9a-f]{40}", source):
                raise ValueError("Caddy PR source head is invalid")
            if kind != "push" and (record["state"] != "open" or source != selected):
                raise ValueError("Caddy current authenticated PR source changed")
        if branch == CADDY_COPY_BRANCH:
            if kind == "push":
                if event.get("before") != CADDY_COPY_BASE:
                    raise ValueError("Caddy corrective main parent differs")
            else:
                main = api("/git/ref/heads/main")
                if (
                    any(record["base"].get("sha") != CADDY_COPY_BASE for record in records)
                    or main.get("ref") != "refs/heads/main"
                    or main.get("object", {}).get("type") != "commit"
                    or main["object"].get("sha") != CADDY_COPY_BASE
                    or (
                        kind == "pull_request"
                        and (
                            type(event.get("number")) is not int
                            or event["number"] != expected_number
                        )
                    )
                ):
                    raise ValueError("Caddy corrective PR base or event differs")
        if maintenance:
            pr = _caddy_repair_pr(api, pr, selected, kind, event, current_step)
        matches.append(pr)
    if kind == "push" and not matches:
        rows = api(f"/commits/{selected}/pulls?per_page=2")
        if type(rows) is list and len(rows) == 1:
            associated = rows[0]["number"]
            if type(associated) is not int or associated <= 0:
                raise ValueError("Caddy squash association differs")
            pr = api(f"/pulls/{associated}")
            exact_data(pr["number"], associated)
            if pr["head"]["ref"] not in CADDY_PR_NUMBERS and pr["merge_commit_sha"] == selected:
                matches.append(_caddy_repair_pr(api, pr, selected, kind, event, current_step))
    if len(matches) != 1:
        raise ValueError("Caddy observation requires one exact accepted PR or main merge")
    return dict(matches[0])


_CHECKPOINT_VERIFIER = "scripts/verify_premium_alias_telemetry.py"
_CHECKPOINT_WRAPPERS = ("scripts/deploy.sh", "scripts/deploy_production.sh")
_CHECKPOINT_FILES = frozenset(
    {
        _CHECKPOINT_VERIFIER,
        *_CHECKPOINT_WRAPPERS,
        "tests/test_premium_alias_telemetry_verifier.py",
        "scripts/AGENTS.md",
        "docs/deploy/OPERATIONAL_SIGNALS.md",
        "docs/roadmap/BACKLOG_LEDGER.md",
    }
)


# Reviewed PostgreSQL OpenSSL repair on a1e7300d. Compare regular Git objects
# directly, including the signed APK index and ledger above the blob read limit.
_POSTGRES_RECEIVER_BRANCH = "codex/pg-main-openssl-20261215"
_POSTGRES_RECEIVER_BLOBS = {
    ".pre-commit-config.yaml": (
        "fac56b3d0c6cdea1262605b78246134db55cfd39",  # pragma: allowlist secret - public Git blob
        "7297ad2cdd567bb9548a372be18ef677365c1b71",  # pragma: allowlist secret - public Git blob
    ),
    "deploy/AGENTS.md": (
        "97f82aa0b6ae99375770387ddd213320bc48c9ad",  # pragma: allowlist secret - public Git blob
        "904d3767c72ad397bce64d695649402c353378da",  # pragma: allowlist secret - public Git blob
    ),
    "deploy/postgres-pgvector/Containerfile": (
        "e88dc847a2f03296da9cee26f4b43ac7d759acf5",  # pragma: allowlist secret - public Git blob
        "ce9f8ce1e3a5b3c9409bd80519d7057fa383bf07",  # pragma: allowlist secret - public Git blob
    ),
    "deploy/postgres-pgvector/builder-apk-index.tar.gz": (
        "a571d465c21fa0f48b28c87f88b37469710c76df",  # pragma: allowlist secret - public Git blob
        "df2443e02d33c58e483302605c815f6119204994",  # pragma: allowlist secret - public Git blob
    ),
    "deploy/postgres-pgvector/builder-apk-inputs.tsv": (
        "e9e83d4497b2e2b81cd1c2f9f1c830c794ad750e",  # pragma: allowlist secret - public Git blob
        "d171d7b218584053ecde5447f91307ae27657e73",  # pragma: allowlist secret - public Git blob
    ),
    "deploy/postgres-pgvector/image-manifest.json": (
        "b3be8996db26b986b680562023456803df46a98c",  # pragma: allowlist secret - public Git blob
        "2777c7ed15d2a01f2d21b989e615b64417b8d425",  # pragma: allowlist secret - public Git blob
    ),
    "docs/deploy/OPERATIONAL_SIGNALS.md": (
        "1983bfc9ac42190205af5e0fb7c990a5f71eb3f3",  # pragma: allowlist secret - public Git blob
        "5317c3fdb47269c835b21ca73336021a4c1b6dd2",  # pragma: allowlist secret - public Git blob
    ),
    "docs/deploy/STAGING.md": (
        "5faf47baf91d588ee7b2850646f9a7ad4a2feb10",  # pragma: allowlist secret - public Git blob
        "5f6b40e4a6f645016e316af02937759e0a696857",  # pragma: allowlist secret - public Git blob
    ),
    "docs/roadmap/BACKLOG_LEDGER.md": (
        "9e643157003e657cfac64060a54a2ca887c1cab9",  # pragma: allowlist secret - public Git blob
        "32ea22f5e70c453adbb7a15ff252d729fd764a01",  # pragma: allowlist secret - public Git blob
    ),
    "docs/security/MAIN_RECOVERY_1_CONTAINER_PUBLICATION.md": (
        "fdf4c1f768b26263a31c9236a14262c645838317",  # pragma: allowlist secret - public Git blob
        "cd5fd21b3f3405a02669365a61761a3d3e12324e",  # pragma: allowlist secret - public Git blob
    ),
    "scripts/ops/staging_runtime_diagnostics.py": (
        "56f1fb19bd2e68c8fe995416ac76c79650cad7c1",  # pragma: allowlist secret - public Git blob
        "13827af46c3ccded5a510c5fd1bf58328613377c",  # pragma: allowlist secret - public Git blob
    ),
    "tests/test_deploy_contract_scripts.py": (
        "177671476c4e11955cef9de7577b03dfc028a9b9",  # pragma: allowlist secret - public Git blob
        "1eb4759c57c4a23d4c622b96ad1f45293eb49f69",  # pragma: allowlist secret - public Git blob
    ),
    "tests/test_pgvector_attestations.py": (
        "61d0fd7587a3be43eef80a5e2f48e07f48bfde84",  # pragma: allowlist secret - public Git blob
        "562ba72320886cda31fe26fd6b576424eb6de8ad",  # pragma: allowlist secret - public Git blob
    ),
    "tests/test_pgvector_compat.py": (
        "aac4d0b608574fd76604db7d152777fe1cebbf1f",  # pragma: allowlist secret - public Git blob
        "436cfd737b9d8f84a62360e63fd452e69e2ededd",  # pragma: allowlist secret - public Git blob
    ),
    "tests/test_staging_runtime_diagnostics.py": (
        "0814015cc7dd064afb94cf6813c731f346a2f65e",  # pragma: allowlist secret - public Git blob
        "be0edcb2666ddb7039f95e0187662ed22f591d3f",  # pragma: allowlist secret - public Git blob
    ),
}
_POSTGRES_CD = ".github/workflows/cd.yml"
_POSTGRES_COMPOSE = (
    "deploy/docker-compose.staging.yaml",
    "deploy/docker-compose.production.selfhosted.yaml",
)
_POSTGRES_IMAGE_LINE = (
    b"    image: ghcr.io/katsiarynakavaleuskaya/pulseplate:"
    b"postgres-15.20-pgvector0.8.6-alpine3.23@sha256:"
)
_POSTGRES_OLD = (
    _POSTGRES_IMAGE_LINE + b"5b81202040bbcfbf4fc29ee32c6e6a8c824c27c50aa41c80e62418c5c2ec3adc\n"
)
_POSTGRES_NEW = (
    _POSTGRES_IMAGE_LINE + b"517ec996837b1ccacf9f21921e736f7b2c2b99d91a713a466fd98acefb7b8741\n"
)
_OTEL_POSTGRES_NEW = (
    _POSTGRES_IMAGE_LINE + b"d173b5a67ef2cbdfec2233b8ae14aea552a6e040d38bf451de2fddca63fd6f78\n"
)


def render_2507_postgres_compose(path: str, raw: bytes, *, reverse: bool = False) -> bytes:
    """Apply the two exact PostgreSQL transitions independently of the AM image change."""
    from scripts.ci.prometheus_source_image import require

    diagnostic = "publisher_2507_exact_postgres_compose"
    require(type(reverse) is bool and type(raw) is bytes, diagnostic)
    if path == "deploy/docker-compose.production.yaml":
        require(_POSTGRES_IMAGE_LINE not in raw, diagnostic)
        return raw
    before, after = _POSTGRES_OLD, _OTEL_POSTGRES_NEW
    if reverse:
        before, after = after, before
    require(
        path in _POSTGRES_COMPOSE
        and raw.count(_POSTGRES_IMAGE_LINE) == 1
        and raw.splitlines().count(b"  postgres:") == 1
        and b"\n  postgres:\n" + before in raw,
        diagnostic,
    )
    return raw.replace(before, after, 1)


_POSTGRES_BLOCK_DIGESTS = (
    (
        "5e9ea3323598cfcdbf5aa1722276219528003f8be291d893ce572413a3e01c72",  # pragma: allowlist secret - public PG block SHA-256
        "620ef34ea0fd9dee83781a5d9d78f1c7e33902a671520e97466026848bd57a06",  # pragma: allowlist secret - public PG block SHA-256
    ),
    (
        "192bd745978bf1747ceba6739c5caf5eae68a07da9d30aa3feece44f0e1952bc",  # pragma: allowlist secret - public PG block SHA-256
        "44cb0e2a6b4d702951117c90a95aeb04497be49b25dd16e90e8e8e303a7799d8",  # pragma: allowlist secret - public PG block SHA-256
    ),
    (
        "018703490f30217c54ee2eb08b0b2066ed353c8800a2c90b9cf12655f94f2740",  # pragma: allowlist secret - public PG block SHA-256
        "2b74ee7f7c689b96b18ec31d61bb536b6f7adc3b898483e1e2814ba9feaff2bb",  # pragma: allowlist secret - public PG block SHA-256
    ),
    (
        "deb4ebed249243a9bf8c6bec5d1fb80e0b89944fbe1fa5ccb25e83f7feaf1ba4",  # pragma: allowlist secret - public PG block SHA-256
        "84f36bb79feb52b73bc4834113b4018e33f4d6d0deb287da77da0695de98d9b1",  # pragma: allowlist secret - public PG block SHA-256
    ),
)


def _postgres_receiver_bytes(path: str, old: bytes, new: bytes) -> bool:
    """Compare each reviewed replacement and every byte outside it, including caller pins."""
    if path in _POSTGRES_COMPOSE:
        return (
            old.count(_POSTGRES_IMAGE_LINE) == 1
            and _POSTGRES_OLD in old.splitlines(keepends=True)
            and old.replace(_POSTGRES_OLD, _POSTGRES_NEW, 1) == new
        )
    if path == _POSTGRES_CD:
        blocks = [(b"  postgres-pgvector-contract:", b"  postgres-pgvector-reuse:", 0)]
    elif path in _CHECKPOINT_WRAPPERS:
        blocks = [
            (
                (
                    b"validate_postgres_image_manifest() {",
                    b"validate_postgres_compose_identity() {",
                    1,
                )
                if path == _CHECKPOINT_WRAPPERS[0]
                else (
                    b"read_postgres_runtime_ref() {",
                    b"validate_prometheus_compose_identity() {",
                    1,
                )
            ),
            (b"validate_postgres_image_metadata() {", b"validate_pulled_postgres_image() {", 2),
            (
                b"validate_existing_postgres_image_identity() {",
                b"read_existing_postgres_runtime_state() {",
                3,
            ),
        ]
    else:
        return False
    for first, last, index in blocks:
        start, end = b"\n" + first + b"\n", b"\n" + last + b"\n"
        if any(raw.count(start) != 1 or raw.count(end) != 1 for raw in (old, new)):
            return False
        left, _, before = old.partition(start)
        other, _, after = new.partition(start)
        original, boundary, old = before.partition(end)
        replacement, other_boundary, new = after.partition(end)
        if (
            left != other
            or boundary != end
            or other_boundary != end
            or (hashlib.sha256(original).hexdigest(), hashlib.sha256(replacement).hexdigest())
            != _POSTGRES_BLOCK_DIGESTS[index]
        ):
            return False
    return old == new


def _postgres_receiver_baseline(read: Callable[[str], Any], delta: _PublisherDelta) -> None:
    """Accept only native equivalence or the three reviewed public Compose fingerprints."""
    from scripts.ci.prometheus_source_image import canonical_data, one_object, require

    failure = "postgres_receiver_baseline"

    def raw(path: str, side: int) -> bytes:
        entry = delta[path][side]
        if entry is None or entry[0] != "100644":
            raise ValueError(failure)
        return _publisher_git_blob(read, entry[1])

    prior, current = delta[".secrets.baseline"]
    if prior is None or current is None:
        raise ValueError(failure)
    projections = [_publisher_baseline_projection(read, entry[1]) for entry in (prior, current)]
    if projections[0] == projections[1]:
        return
    remaining = []
    for side, projection in enumerate(projections):
        # These two diagnostic blobs are independently pinned by the full receiver tree.
        digest = hashlib.sha256(raw("deploy/docker-compose.staging.yaml", side)).hexdigest()
        baseline = one_object(projection)
        original = one_object(raw(".secrets.baseline", side))
        for path, positions in (
            ("scripts/ops/staging_runtime_diagnostics.py", [(79, digest)]),
            ("tests/test_staging_runtime_diagnostics.py", [(60, digest[:32]), (61, digest[32:])]),
        ):
            lines = raw(path, side).splitlines()
            rows = original["results"].get(path)
            require(type(rows) is list and len(rows) == len(positions), failure)
            for line, value in positions:
                quoted = f'"{value}"'.encode()
                require(len(lines) >= line and lines[line - 1].count(quoted) == 1, failure)
                expected = canonical_data(
                    {
                        "type": "Hex High Entropy String",
                        "filename": path,
                        "line_number": line,
                        "hashed_secret": hashlib.sha1(
                            value.encode("ascii"), usedforsecurity=False
                        ).hexdigest(),
                        "is_verified": False,
                    }
                )
                require(sum(canonical_data(row) == expected for row in rows) == 1, failure)
            del baseline["results"][path]
        remaining.append(canonical_data(baseline))
    require(remaining[0] == remaining[1], failure)


def _postgres_receiver_material(
    read: Callable[[str], Any], pr: dict[str, Any], base: str, head: str
) -> None:
    """One complete receiver delta for both ordinary PR readers and their squash checks."""
    from functools import cache
    from scripts.ci.prometheus_source_image import require

    read = cache(read)  # Only immutable Git objects in this proof.

    require(
        pr["head"]["ref"] == _POSTGRES_RECEIVER_BRANCH
        and pr["head"]["sha"] == head
        and pr["base"]["ref"] == "main"
        and type(pr["number"]) is int
        and pr["number"] > 0
        and pr["number"] not in (2484, 2494, 2495, 2497, 2501, 2513)
        and all(type(sha) is str and re.fullmatch(_REPAIR_SHA, sha) for sha in (base, head))
        and all(
            pr[side]["repo"]["full_name"] == CADDY_REPOSITORY
            and type(pr[side]["repo"]["id"]) is int
            and pr[side]["repo"]["id"] == 1043311030
            for side in ("head", "base")
        ),
        "postgres_receiver_identity",
    )
    mapping = f"docs/review/PR_{pr['number']}_FIXED_MAPPING.md"
    paths = {*_POSTGRES_RECEIVER_BLOBS, *_POSTGRES_COMPOSE, *_CHECKPOINT_WRAPPERS, _POSTGRES_CD}
    delta = _publisher_tree_delta(read, base, head, paths | {mapping, ".secrets.baseline"})
    require(paths <= set(delta), "postgres_receiver_complete_inventory")
    if mapping in delta:
        parent = _prometheus_repair_parent(read, head)
        old, new = delta.pop(mapping)
        require(
            old is None
            and new is not None
            and new[0] == "100644"
            and _publisher_tree_delta(read, parent, head, {mapping}) == {mapping: (old, new)},
            "postgres_receiver_direct_mapping",
        )
    helper = "scripts/ci/fetch_docker_source_artifacts.py"
    digest = hashlib.sha256(_publisher_source_files(read, base, (helper,))[helper]).hexdigest()
    pin = (
        f'\nALERTMANAGER_CONTRACT_HELPER_SHA256="{digest}"'
        "  # pragma: allowlist secret - public AM helper SHA-256\n"
    ).encode()
    for path, (old, new) in delta.items():
        mode = "100755" if path in _CHECKPOINT_WRAPPERS else "100644"
        if old is None or new is None or old[0] != mode or new[0] != mode:
            raise ValueError("postgres_receiver_regular_delta")
        if path == ".secrets.baseline":
            _postgres_receiver_baseline(read, delta)
        elif path in _POSTGRES_RECEIVER_BLOBS:
            require(
                (old[1], new[1]) == _POSTGRES_RECEIVER_BLOBS[path],
                "postgres_receiver_reviewed_blobs",
            )
        else:
            before, after = (_publisher_git_blob(read, row[1]) for row in (old, new))
            if path in _CHECKPOINT_WRAPPERS:
                require(
                    before.count(b"ALERTMANAGER_CONTRACT_HELPER_SHA256=") == 1
                    and before.count(pin) == 1,
                    "postgres_receiver_incumbent_helper",
                )
            require(_postgres_receiver_bytes(path, before, after), "postgres_receiver_exact_bytes")


def _caddy_receiver_material(
    read: Callable[[str], Any], pr: dict[str, Any], base: str, head: str
) -> bool:
    """PostgreSQL and verifier receivers are disjoint and never fall back after selection."""
    from scripts.ci.prometheus_source_image import require

    if pr["head"]["ref"] == _POSTGRES_RECEIVER_BRANCH:
        _postgres_receiver_material(read, pr, base, head)
        return True
    sources = [
        _publisher_source_files(read, revision, (_CHECKPOINT_VERIFIER,))[_CHECKPOINT_VERIFIER]
        for revision in (base, head)
    ]
    if sources[0] == sources[1]:
        return False
    mapping = f"docs/review/PR_{pr['number']}_FIXED_MAPPING.md"
    delta = _publisher_tree_delta(read, base, head, _CHECKPOINT_FILES | {mapping})
    if mapping in delta:
        parent = _prometheus_repair_parent(read, head)
        closeout = _publisher_tree_delta(read, parent, head, {mapping})
        before, after = delta[mapping]
        require(
            (before, after) == closeout.get(mapping)
            and before is None
            and after is not None
            and after[0] == "100644",
            "caddy_receiver_mapping_successor",
        )
    prefix = b"    '" + _CHECKPOINT_VERIFIER.encode("ascii") + b"': 'sha256:"
    pins = [prefix + hashlib.sha256(raw).hexdigest().encode("ascii") + b"',\n" for raw in sources]
    require(
        {_CHECKPOINT_VERIFIER, *_CHECKPOINT_WRAPPERS} <= set(delta),
        "caddy_receiver_verifier_and_both_wrappers",
    )
    for path, (old, new) in delta.items():
        if path == mapping:
            continue
        mode = "100755" if path in _CHECKPOINT_WRAPPERS else "100644"
        if old is None or new is None or old[0] != mode or new[0] != mode:
            raise ValueError("caddy_receiver_regular_delta")
        if path not in _CHECKPOINT_WRAPPERS:
            continue
        original = _publisher_git_blob(read, old[1])
        updated = _publisher_git_blob(read, new[1])
        require(
            original.count(prefix) == 1
            and pins[0] in original.splitlines(keepends=True)
            and original.replace(pins[0], pins[1], 1) == updated,
            "caddy_receiver_exact_verifier_pin",
        )
    return True


def _caddy_main_import_upload(
    run: dict[str, Any],
    job: dict[str, Any],
    inventory: list[dict[str, Any]],
    *,
    listed: dict[str, Any],
    merged_at: str,
    uploaded_at: datetime,
) -> bool:
    """Bind one native upload. Return False for a known negative and reject incomplete evidence."""
    from scripts.ci.prometheus_source_image import require

    def completed(row: dict[str, Any]) -> bool:
        return (
            row.get("status") == "completed"
            and type(row.get("conclusion")) is str
            and row["conclusion"] in _CADDY_TERMINAL_CONCLUSIONS
        )

    require(
        run["workflow_id"] == _REPAIR_CADDY_WORKFLOW
        and all(
            run[key] == listed[key]
            for key in ("id", "event", "path", "workflow_id", "head_sha", "head_branch")
        )
        and run["head_branch"] == job["head_branch"] == "main"
        and run["status"] == job["status"] == "completed"
        and _publisher_time(merged_at)
        <= _publisher_time(run["created_at"])
        <= _publisher_time(job["started_at"])
        <= uploaded_at
        <= _publisher_time(job["completed_at"]),
        "caddy_issuer_main_run",
    )
    require(completed(run) and completed(job), "caddy_issuer_main_artifact_conclusion")
    required = {
        "Download original retained Caddy candidate": "success",
        _REPAIR_IMPORT_STEP: "success",
        _REPAIR_BUILD_STEP: "skipped",
        _REPAIR_DECISION_STEP: "success",
        _REPAIR_UPLOAD_STEP: "success",
    }
    steps = [step for step in job["steps"] if step["name"] in required]
    require(
        [step["name"] for step in steps] == list(required)
        and all(completed(step) for step in steps),
        "caddy_issuer_main_import_steps",
    )
    decision, upload = steps[-2:]
    require(
        _publisher_time(job["started_at"])
        <= _publisher_time(decision.get("completed_at"))
        <= _publisher_time(upload.get("started_at"))
        <= uploaded_at
        <= _publisher_time(upload.get("completed_at"))
        <= _publisher_time(job["completed_at"]),
        "caddy_issuer_main_import_artifact",
    )
    if job["conclusion"] != "success" or run["conclusion"] not in {"success", "failure"}:
        return False
    if run["conclusion"] == "failure":
        # Only these three jobs exist in the bound Frontend workflow. Caddy needs changes.
        expected = {"changes": "success", "caddy-contract": "success", "build-and-test": "failure"}
        require(
            len(inventory) == len(expected)
            and {row["name"] for row in inventory} == set(expected)
            and any(row["conclusion"] != "success" for row in inventory)
            and all(
                type(row["run_id"]) is int
                and row["run_id"] == run["id"]
                and type(row["run_attempt"]) is int
                and row["run_attempt"] == run["run_attempt"]
                and row["head_sha"] == run["head_sha"]
                and row["head_branch"] == "main"
                and completed(row)
                for row in inventory
            ),
            "caddy_issuer_main_independent_failure",
        )
        if any(row["conclusion"] != expected[row["name"]] for row in inventory):
            return False
    return all(step["conclusion"] == required[step["name"]] for step in steps)


def _caddy_main_witness_candidates(
    read: Callable[[str], Any],
    listed: dict[str, Any],
    artifacts: list[dict[str, Any]],
    *,
    merged_at: str,
) -> list[dict[str, Any]]:
    """When failed reruns uploaded evidence too, attribute each upload before excluding it."""
    from functools import cache
    from scripts.ci.prometheus_source_image import exact_data, require

    if len(artifacts) <= 1:
        return artifacts
    run_id = listed["id"]
    jobs = _publisher_jobs(read, f"/actions/runs/{run_id}/jobs?filter=all&per_page=100&page=")
    # A finalized artifact may outlive a failed or cancelled upload action.
    # Bind its unique native interval before evaluating that attempt's eligibility.
    uploads = []
    for candidate_job in jobs:
        if candidate_job["name"] != "caddy-contract":
            continue
        for step in candidate_job["steps"]:
            if step["name"] != _REPAIR_UPLOAD_STEP:
                continue
            require(step.get("status") == "completed", "caddy_issuer_main_artifact_owner")
            if (
                step.get("conclusion") == "skipped"
                and step.get("started_at") is None
                and step.get("completed_at") is None
            ):
                continue
            start = _publisher_time(step.get("started_at"))
            end = _publisher_time(step.get("completed_at"))
            require(start <= end, "caddy_issuer_main_artifact_owner")
            uploads.append((candidate_job, start, end))

    @cache
    def observe(attempt: int) -> tuple[dict[str, Any], dict[str, Any] | None, list[dict[str, Any]]]:
        inventory: list[dict[str, Any]] = []
        run, job = _publisher_attempt_job(
            read,
            run_id,
            attempt,
            listed["head_sha"],
            "frontend-ci.yml",
            "caddy-contract",
            "push",
            job_inventory=inventory,
        )
        return run, job, inventory

    candidates = []
    for artifact in artifacts:
        relation = artifact["workflow_run"]
        exact_data(
            [
                relation[k]
                for k in ("repository_id", "head_repository_id", "id", "head_sha", "head_branch")
            ],
            [1043311030, 1043311030, run_id, listed["head_sha"], "main"],
        )
        created = _publisher_time(artifact["created_at"])
        owners = [job for job, start, end in uploads if start <= created <= end]
        require(len(owners) == 1, "caddy_issuer_main_artifact_owner")
        owner = owners[0]
        attempt = owner["run_attempt"]
        require(
            type(attempt) is int and 1 <= attempt <= listed["run_attempt"],
            "caddy_issuer_main_attempt",
        )
        run, job, inventory = observe(attempt)
        require(job == owner, "caddy_issuer_main_artifact_owner")
        if _caddy_main_import_upload(
            run, owner, inventory, listed=listed, merged_at=merged_at, uploaded_at=created
        ):
            candidates.append(artifact)
    return candidates


def _caddy_main_import(
    read: Callable[[str], Any],
    issuer: dict[str, Any],
    grant: dict[str, str],
    *,
    source_expiry: datetime,
    source_job: int,
) -> dict[str, str]:
    """Bind the successful trusted-main import to the original native D in its uploaded bytes."""
    from scripts.ci.prometheus_source_image import require

    sha = issuer["merge_commit_sha"]
    listing = read(
        f"/actions/workflows/frontend-ci.yml/runs?event=push&branch=main&head_sha={sha}"
        "&per_page=2&page=1"
    )
    rows = listing["workflow_runs"]
    require(
        type(listing["total_count"]) is int
        and listing["total_count"] == 1
        and type(rows) is list
        and len(rows) == 1,
        "caddy_issuer_main_run",
    )
    listed = rows[0]
    run_id = listed["id"]
    require(
        type(run_id) is int
        and run_id > 0
        and type(listed["run_attempt"]) is int
        and listed["run_attempt"] > 0
        and listed["event"] == "push"
        and listed["head_sha"] == sha
        and listed["head_branch"] == "main"
        and listed["workflow_id"] == _REPAIR_CADDY_WORKFLOW
        and listed["path"] == ".github/workflows/frontend-ci.yml"
        and listed["repository"]["id"] == listed["head_repository"]["id"] == 1043311030,
        "caddy_issuer_main_run",
    )
    items = read(f"/actions/runs/{run_id}/artifacts?per_page=100&page=1")
    require(
        type(items["total_count"]) is int
        and type(items["artifacts"]) is list
        and items["total_count"] == len(items["artifacts"]) <= 100,
        "caddy_issuer_main_artifact_inventory",
    )
    artifacts = [a for a in items["artifacts"] if a["name"] == "caddy-contract-evidence"]
    require(
        all(type(a.get("id")) is int and a["id"] > 0 for a in artifacts),
        "caddy_issuer_main_artifact_id",
    )
    require(all(type(a["expired"]) is bool for a in artifacts), "caddy_issuer_main_import_artifact")
    expiries = {a["id"]: _publisher_time(a["expires_at"]) for a in artifacts}
    require(len(expiries) == len(artifacts), "caddy_issuer_main_artifact_inventory")
    artifacts = _caddy_main_witness_candidates(
        read, listed, artifacts, merged_at=issuer["merged_at"]
    )
    now = datetime.now(timezone.utc)
    available = [a for a in artifacts if not a["expired"] and expiries[a["id"]] > now]
    require(not artifacts or bool(available), "caddy_issuer_main_import_artifact")
    require(len(available) == 1, "caddy_issuer_main_artifact_inventory")
    artifact = available[0]
    expiry = min(expiries[artifact["id"]], source_expiry)
    require(
        artifact["workflow_run"]["head_branch"] == "main" and now < expiry,
        "caddy_issuer_main_import_artifact",
    )
    original = _publisher_artifact_record(read, artifact, listed, {}, main_import=grant)
    require(original["producer_job"] == str(source_job), "caddy_main_import_original_job")
    require(datetime.now(timezone.utc) < expiry, "caddy_issuer_main_import_artifact")
    attempt = int(original["main_attempt"])
    require(1 <= attempt <= listed["run_attempt"], "caddy_issuer_main_attempt")
    inventory: list[dict[str, Any]] = []
    run, job = _publisher_attempt_job(
        read,
        run_id,
        attempt,
        sha,
        "frontend-ci.yml",
        "caddy-contract",
        "push",
        job_inventory=inventory,
    )
    if job is None:
        raise ValueError("caddy_issuer_main_run")
    require(
        _caddy_main_import_upload(
            run,
            job,
            inventory,
            listed=listed,
            merged_at=issuer["merged_at"],
            uploaded_at=_publisher_time(artifact["created_at"]),
        ),
        "caddy_issuer_main_import_ineligible",
    )
    require(datetime.now(timezone.utc) < expiry, "caddy_issuer_main_import_artifact")
    return {
        **original,
        "evidence_expires_at": _publisher_utc(expiry),
        "main_run": str(run_id),
        "main_job": str(job["id"]),
        "main_artifact": str(artifact["id"]),
        "main_digest": artifact["digest"],
    }


def _caddy_ordinary_pr(
    read: Callable[[str], Any], pr: dict[str, Any], selected: str, kind: str, event: dict[str, Any]
) -> dict[str, Any] | None:
    from functools import cache
    from types import SimpleNamespace
    from typing import cast
    from scripts.ci.prometheus_source_image import (
        GitHubRead,
        exact_data,
        require,
        require_native_ancestor,
    )

    head = pr["head"]["sha"]
    base = event["before"] if kind == "push" else pr["base"]["sha"]
    require(
        all(isinstance(sha, str) and re.fullmatch(_REPAIR_SHA, sha) for sha in (base, head)),
        "caddy_receiver_revisions",
    )
    git_read = cache(read)  # Used only for immutable Git objects named by full SHA.
    if not _caddy_receiver_material(git_read, pr, base, head):
        return None
    native = cast(
        GitHubRead,
        SimpleNamespace(json=lambda path: read(path.removeprefix("/repos/" + CADDY_REPOSITORY))),
    )
    require_native_ancestor(native, base, head)
    require(
        pr["base"]["ref"] == "main"
        and all(
            pr[k]["repo"]["full_name"] == CADDY_REPOSITORY and pr[k]["repo"]["id"] == 1043311030
            for k in ("base", "head")
        ),
        "caddy_receiver_repository",
    )
    ref = "refs/heads/main" if kind == "push" else f"refs/pull/{pr['number']}/merge"
    workflow_sha = os.environ["GITHUB_WORKFLOW_SHA"]
    require(
        os.environ["GITHUB_JOB"] == "caddy-contract"
        and os.environ["GITHUB_REF"] == ref
        and os.environ["GITHUB_WORKFLOW_REF"]
        == f"{CADDY_REPOSITORY}/.github/workflows/frontend-ci.yml@{ref}"
        and re.fullmatch(_REPAIR_SHA, workflow_sha) is not None,
        "caddy_receiver_executing_workflow",
    )
    if kind == "push":
        require(
            workflow_sha == selected
            and pr["state"] == "closed"
            and pr["merged"] is True
            and pr["merge_commit_sha"] == selected
            and _prometheus_repair_parent(git_read, selected) == base,
            "caddy_receiver_squash",
        )
        exact_data(
            git_read("/git/commits/" + selected)["tree"], git_read("/git/commits/" + head)["tree"]
        )
    else:
        require(
            kind == "pull_request"
            and type(event["number"]) is int
            and event["number"] == pr["number"]
            and pr["state"] == "open"
            and pr["merged"] is False
            and head == selected
            and event["pull_request"]["base"]["sha"] == base,
            "caddy_receiver_pr_event",
        )
        _publisher_live_base(read, base)
        if workflow_sha != head:
            merged = git_read("/git/commits/" + workflow_sha)
            exact_data(
                [merged["sha"], [p["sha"] for p in merged["parents"]], merged["tree"]],
                [workflow_sha, [base, head], git_read("/git/commits/" + head)["tree"]],
            )
    callers = _publisher_source_files(
        git_read, base, (".github/workflows/ci.yml", ".github/workflows/cd.yml")
    )
    pins = [re.findall(_PUBLISHER_CONTROLLER_PIN, raw, re.M) for raw in callers.values()]
    require(len(pins) == 2 and len(pins[0]) == 1 and pins[0] == pins[1], "caddy_issuer_controller")
    controller = pins[0][0].decode("ascii")
    candidates = read(f"/commits/{controller}/pulls?per_page=2")
    require(type(candidates) is list and len(candidates) == 1, "caddy_issuer_merged_pr")
    number = candidates[0]["number"]
    require(type(number) is int and number > 0 and number != pr["number"], "caddy_issuer_merged_pr")
    issuer = read(f"/pulls/{number}")
    require(
        issuer["number"] == number and issuer["state"] == "closed" and issuer["merged"] is True,
        "caddy_issuer_merged_pr",
    )
    require_native_ancestor(native, issuer["merge_commit_sha"], base)

    def historical_read(endpoint: str) -> Any:
        # Reuse immutable Git objects within this call. All original live observations stay fresh.
        if re.fullmatch(r"/git/(?:blobs|commits|trees)/[0-9a-f]{40}", endpoint):
            return git_read(endpoint)
        return read(endpoint)

    source: list[tuple[datetime, int]] = []
    grant = publisher_repair_dispatch(
        historical_read, issuer, historical=True, ordinary_source=source
    )
    if grant is None or grant["controller"] != controller or len(source) != 1:
        raise ValueError("caddy_issuer_historical_grant")
    expiry, job_id = source[0]
    witness = _caddy_main_import(read, issuer, grant, source_expiry=expiry, source_job=job_id)
    # Acquiring source and native evidence can span minutes. Bind this receiver again afterwards.
    fresh = read(f"/pulls/{pr['number']}")
    for key in ("number", "state", "merged"):
        exact_data(fresh[key], pr[key])
    for side in ("head", "base"):
        for key in ("ref", "sha"):
            exact_data(fresh[side][key], pr[side][key])
        for key in ("id", "full_name"):
            exact_data(fresh[side]["repo"][key], pr[side]["repo"][key])
    if kind == "push":
        exact_data(fresh["merge_commit_sha"], selected)
    else:
        _publisher_live_base(read, base)
    require(
        datetime.now(timezone.utc) < _publisher_time(witness["evidence_expires_at"]),
        "caddy_ordinary_evidence_expired",
    )
    return {
        **pr,
        "ordinary_reader": {
            **witness,
            "base": base,
            "controller": controller,
            "issuer_pr": number,
            "issuer_head": issuer["head"]["sha"],
            "issuer_branch": issuer["head"]["ref"],
            "issuer_merge": issuer["merge_commit_sha"],
            "producer_head": grant["producer_head"],
            "producer_run": grant["producer_run"],
        },
    }


_FRONTEND_WORKFLOW = ".github/workflows/frontend-ci.yml"
_FRONTEND_PACKAGE = "frontend/package.json"
_FRONTEND_COMPANIONS = {
    ".secrets.baseline",
    "docs/roadmap/BACKLOG_LEDGER.md",
    "frontend/AGENTS.md",
    "tests/test_ci_workflow_pr_size_governance_contract.py",
}


def _caddy_frontend_lint(before: bytes, after: bytes, package: bytes, revised: bytes) -> None:
    """Permit one literal command and one bounded script body, leaving all YAML controls fixed."""
    from scripts.ci.prometheus_source_image import one_object, require

    lint = 'eslint --config eslint.config.js "src/**/*.{ts,tsx}" --max-warnings=0'
    anchor = b'    "lint:foundation": '
    scripts = one_object(package)["scripts"]
    existing = "lint" in scripts
    if existing:
        require(scripts["lint"] == lint and revised == package, "caddy_frontend_lint_script")
    else:
        inserted = b'    "lint": ' + json.dumps(lint).encode() + b",\n"
        require(
            package.count(anchor) == 1
            and revised == package.replace(anchor, inserted + anchor)
            and one_object(revised)["scripts"]["lint"] == lint,
            "caddy_frontend_lint_script",
        )
    header = (
        b"      - name: Verify foundation ESLint native controls\n"
        b'        env:\n          ESLINT_CONTROL_TIMEOUT_MS: "15000"\n        run: |\n'
    )
    end = b"\n      - name: Setup environment variables\n"
    vitest = b"      - name: Run vitest suite\n"
    extra = b"      - name: Lint complete frontend source\n        run: npm run lint\n\n"
    diagnostic = "caddy_frontend_workflow_delta"
    require(
        all(raw.count(marker) == 1 for raw in (before, after) for marker in (header, end, vitest))
        and before.count(extra) == int(existing)
        and after.count(extra) == 1,
        diagnostic,
    )
    prefix, body = before.split(header)
    _, suffix = body.split(end)
    require(vitest in suffix and b"\n  caddy-contract:\n" in suffix.split(vitest)[1], diagnostic)
    if existing:
        require(extra + vitest in suffix, diagnostic)
    else:
        suffix = suffix.replace(vitest, extra + vitest)
    new_prefix, updated = after.split(header)
    script, new_suffix = updated.split(end)
    text = script.decode("utf-8")
    require(
        new_prefix == prefix
        and new_suffix == suffix
        and script.startswith(b"          set -euo pipefail\n")
        and script.endswith(b"          NODE\n")
        and "${{" not in text
        and all(line.startswith("          ") or not line for line in text.split("\n"))
        and all(c not in text for c in "\r\t\x00\x85\u2028\u2029"),
        diagnostic,
    )


def _caddy_frontend_material(
    git: Callable[[str], Any], base: str, head: str, mapping: str, delta: _PublisherDelta
) -> str:
    """Trace direct mapping-only closeouts through verified two-parent advances of main."""
    from scripts.ci.prometheus_source_image import require

    diagnostic = "caddy_frontend_mapping"
    material = head
    inherited = None
    if mapping in delta:
        old, new = delta[mapping]
        require(old is None and new is not None, diagnostic)
        parents = git("/git/commits/" + head)["parents"]
        if type(parents) is list and len(parents) == 1:
            material = _prometheus_repair_parent(git, head)
            edge = _publisher_tree_delta(git, material, head, {mapping})
            require(set(edge) == {mapping} and edge[mapping][1] == new, diagnostic)
            inherited = edge[mapping][0]
        else:
            inherited = new

    node = git("/git/commits/" + material)
    parents = node["parents"]
    require(node["sha"] == material and type(parents) is list, diagnostic)
    if len(parents) != 2:
        require(inherited is None, diagnostic)
        return material
    previous = parents[0]["sha"]
    require(
        type(previous) is str
        and re.fullmatch(_REPAIR_SHA, previous) is not None
        and previous not in {base, material},
        diagnostic,
    )
    if inherited is None:
        # A sync without a closeout must not silently drop the first parent's mapping.
        prior = git("/git/commits/" + previous)
        require(prior["sha"] == previous, diagnostic)
        oid = prior["tree"]["sha"]
        for part in mapping.split("/"):
            require(type(oid) is str and re.fullmatch(_REPAIR_SHA, oid) is not None, diagnostic)
            tree = git("/git/trees/" + oid)
            require(
                tree["sha"] == oid
                and tree["truncated"] is False
                and type(tree["tree"]) is list
                and len(tree["tree"]) <= 25000,
                diagnostic,
            )
            matches = [item for item in tree["tree"] if item["path"] == part]
            if not matches:
                return material
            require(
                len(matches) == 1
                and matches[0]["mode"] == "040000"
                and matches[0]["type"] == "tree",
                diagnostic,
            )
            oid = matches[0]["sha"]
        raise ValueError(diagnostic)
    # Each successful iteration consumes two distinct members of the first bounded
    # comparison: the mapping-only child and its direct material parent.
    remaining: set[str] | None = None
    while inherited is not None:
        require(parents[1]["sha"] == base and inherited[0] == "100644", diagnostic)
        original = _prometheus_repair_parent(git, previous)
        edge = _publisher_tree_delta(git, original, previous, {mapping})
        require(set(edge) == {mapping} and edge[mapping][1] == inherited, diagnostic)
        relation = git(f"/compare/{base}...{previous}")
        common = relation["merge_base_commit"]["sha"]
        rows = relation["commits"]
        advance = "caddy_frontend_base_advance"
        require(
            relation["base_commit"]["sha"] == base
            and relation["status"] == "diverged"
            and type(common) is str
            and re.fullmatch(_REPAIR_SHA, common) is not None
            and common not in {base, previous, original}
            and type(relation["behind_by"]) is int
            and relation["behind_by"] > 0
            and type(relation["ahead_by"]) is int
            and 1 < relation["ahead_by"] <= 250
            and type(relation["total_commits"]) is int
            and type(rows) is list
            and len(rows) == relation["total_commits"] == relation["ahead_by"]
            and all(
                type(row["sha"]) is str and re.fullmatch(_REPAIR_SHA, row["sha"]) for row in rows
            ),
            advance,
        )
        members = {row["sha"] for row in rows}
        require(
            len(members) == len(rows)
            and previous != original
            and {previous, original} <= members
            and not {base, common} & members
            and (remaining is None or members == remaining),
            advance,
        )
        remaining = members - {previous, original}
        inherited = edge[mapping][0]
        if inherited is None:
            break
        # The previous sync must really have selected the common main ancestor,
        # with the same mapping blob as its own first parent.
        base = common
        parents = git("/git/commits/" + original)["parents"]
        require(type(parents) is list and len(parents) == 2, diagnostic)
        previous = parents[0]["sha"]
        require(type(previous) is str and previous in remaining, diagnostic)
    return material


def _caddy_frontend_pr(
    read: Callable[[str], Any], pr: dict[str, Any], selected: str, kind: str, event: dict[str, Any]
) -> dict[str, Any] | None:
    """Bind an authored source change to one current owner build, its PR and its squash."""
    from functools import cache
    from types import SimpleNamespace
    from typing import cast
    from scripts.ci.prometheus_source_image import (
        GitHubRead,
        exact_data,
        require,
        require_native_ancestor,
    )

    number = pr["number"]
    require(type(number) is int and number > 0, "caddy_frontend_pr")
    if number in {_STABILIZATION_PR, 2508} or pr["head"]["ref"] in {
        _STABILIZATION_BRANCH,
        _AM_READER_BRANCH,
        _PROM_REPAIR_BRANCH,
        _OPS_REPAIR_BRANCH,
        _AM_HISTORY_BRANCH,
        _AM_IOS_BRANCH,
        _DEP_SOURCE_BRANCH,
        _POSTGRES_RECEIVER_BRANCH,
    }:
        return None
    # Candidate path hints never authorize a change. Independently walk both Git trees below.
    rows = read(f"/pulls/{number}/files?per_page=100&page=1")
    require(type(rows) is list and len(rows) <= 100, "caddy_frontend_files")

    def authored(path: str) -> bool:
        return (
            path.startswith("frontend/src/")
            and path.endswith((".ts", ".tsx"))
            and path != "frontend/src/api/schema.ts"
        )

    paths = {row["filename"] for row in rows}
    sources = {path for path in paths if authored(path)}
    lint = {_FRONTEND_WORKFLOW, _FRONTEND_PACKAGE}
    mapping = f"docs/review/PR_{number}_FIXED_MAPPING.md"
    if not sources and (_FRONTEND_WORKFLOW not in paths or paths & _PUBLISHER_REPAIR_CONTROLS):
        return None
    require(
        type(pr["changed_files"]) is int
        and pr["changed_files"] == len(paths) == len(rows)
        and paths <= sources | _FRONTEND_COMPANIONS | lint | {mapping}
        and (_FRONTEND_PACKAGE not in paths or _FRONTEND_WORKFLOW in paths)
        and all(row["status"] in {"modified", "added", "removed", "renamed"} for row in rows),
        "caddy_frontend_files",
    )
    # Native counts are by PR row. Git trees prove each distinct endpoint independently.
    statuses = {row["filename"]: row["status"] for row in rows}
    for row in rows:
        if row["status"] != "renamed":
            require("previous_filename" not in row, "caddy_frontend_files")
            continue
        previous = row.get("previous_filename")
        require(
            type(previous) is str
            and authored(previous)
            and previous not in paths
            and row["filename"] in sources,
            "caddy_frontend_rename",
        )
        statuses[previous] = "removed"
        statuses[row["filename"]] = "added"
        paths.add(previous)
        sources.add(previous)
    branch, head = pr["head"]["ref"], pr["head"]["sha"]
    base = event["before"] if kind == "push" else pr["base"]["sha"]
    require(
        all(type(value) is str and re.fullmatch(_REPAIR_SHA, value) for value in (base, head))
        and type(branch) is str
        and branch
        and branch != "main"
        and branch not in CADDY_PR_NUMBERS
        and pr["base"]["ref"] == "main"
        and all(
            pr[k]["repo"]["full_name"] == CADDY_REPOSITORY
            and type(pr[k]["repo"]["id"]) is int
            and pr[k]["repo"]["id"] == 1043311030
            for k in ("base", "head")
        ),
        "caddy_frontend_repository",
    )
    git = cache(read)
    delta = _publisher_tree_delta(git, base, head, paths)
    require(set(delta) == paths, "caddy_frontend_files")
    for path, (old, new) in delta.items():
        status = "added" if old is None else "removed" if new is None else "modified"
        require(statuses[path] == status, "caddy_frontend_files")
        require(
            all(row is None or row[0] == "100644" for row in (old, new))
            and (path in sources or path == mapping or (old is not None and new is not None)),
            "caddy_frontend_regular_delta",
        )
        if path == ".secrets.baseline" and old and new:
            exact_data(
                _publisher_baseline_projection(git, old[1]),
                _publisher_baseline_projection(git, new[1]),
            )
    material = _caddy_frontend_material(git, base, head, mapping, delta)
    if _FRONTEND_WORKFLOW in paths:

        def blobs(path: str) -> tuple[bytes, bytes]:
            original, revised = delta[path]
            if original is None or revised is None:
                raise ValueError("Caddy frontend control is not an existing regular blob")
            return _publisher_git_blob(git, original[1]), _publisher_git_blob(git, revised[1])

        if _FRONTEND_PACKAGE in paths:
            packages = blobs(_FRONTEND_PACKAGE)
        else:
            package = _publisher_source_files(git, base, (_FRONTEND_PACKAGE,))[_FRONTEND_PACKAGE]
            packages = (package, package)
        _caddy_frontend_lint(*blobs(_FRONTEND_WORKFLOW), *packages)
    native = cast(
        GitHubRead,
        SimpleNamespace(json=lambda path: read(path.removeprefix("/repos/" + CADDY_REPOSITORY))),
    )
    require_native_ancestor(native, base, material)
    env = os.environ
    ref = {
        "push": "refs/heads/main",
        "pull_request": f"refs/pull/{number}/merge",
        "workflow_dispatch": "refs/heads/" + branch,
    }[kind]
    workflow_sha = env["GITHUB_WORKFLOW_SHA"]
    require(
        env["GITHUB_JOB"] == "caddy-contract"
        and env["GITHUB_REF"] == ref
        and env["GITHUB_WORKFLOW_REF"] == f"{CADDY_REPOSITORY}/{_FRONTEND_WORKFLOW}@{ref}"
        and re.fullmatch(_REPAIR_SHA, workflow_sha) is not None
        and env["GITHUB_SHA"] == workflow_sha,
        "caddy_frontend_workflow",
    )
    if kind == "push":
        require(
            workflow_sha == selected == pr["merge_commit_sha"]
            and pr["base"]["sha"] == base
            and pr["state"] == "closed"
            and pr["merged"] is True
            and _prometheus_repair_parent(git, selected) == base,
            "caddy_frontend_squash",
        )
        exact_data(git("/git/commits/" + selected)["tree"], git("/git/commits/" + head)["tree"])
    else:
        require(
            pr["state"] == "open" and pr["merged"] is False and head == selected,
            "caddy_frontend_head",
        )
        if kind == "workflow_dispatch":
            require(workflow_sha == material == head, "caddy_frontend_dispatch")
            caddy_owner_dispatch(material, frontend_branch=branch)
        else:
            exact_data([event["number"], event["pull_request"]["base"]["sha"]], [number, base])
            require(workflow_sha not in (base, head), "caddy_frontend_merge")
            merged = git("/git/commits/" + workflow_sha)
            exact_data(
                [merged["sha"], [p["sha"] for p in merged["parents"]], merged["tree"]],
                [workflow_sha, [base, head], git("/git/commits/" + head)["tree"]],
            )
        from urllib.parse import quote

        live = read("/git/ref/heads/" + quote(branch, safe="/"))
        exact_data(
            [live["ref"], live["object"]["type"], live["object"]["sha"]],
            ["refs/heads/" + branch, "commit", head],
        )
        _publisher_live_base(read, base)
    return {**pr, "frontend_source": {"base": base, "material": material, "branch": branch}}


def caddy_frontend_import(state: dict[str, Any], retained: Path, candidate: dict[str, Any]) -> None:
    """Check the original owner build's existing evidence before loading any image."""
    from scripts.ci.prometheus_source_image import (
        QualificationError,
        exact_data,
        one_object,
        require,
    )

    def member(name: str) -> bytes:
        path = retained / name
        info = path.lstat()
        require(
            stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and 0 < info.st_size <= 4 * 1024**2,
            "caddy_frontend_retained_member",
        )
        return path.read_bytes()

    admission = one_object(member("admission.json"))
    decision = member("source-decision.json")
    origin = state["producer"]
    material = state["frontend_source"]["material"]
    expected = {
        **{key: state[key] for key in ("source_pr", "source_branch", "frontend_source", "inputs")},
        "mode": "build",
        "repository": CADDY_REPOSITORY,
        "repository_id": 1043311030,
        "current_run_id": origin["run_id"],
        "current_run_attempt": 1,
        "current_head": material,
        "pr_head": material,
        "producer": None,
    }
    for key, value in expected.items():
        try:
            exact_data(admission[key], value)
        except (KeyError, QualificationError) as error:
            raise QualificationError("caddy_frontend_admission_" + key) from error
    require(
        candidate["source_decision_sha256"] == hashlib.sha256(decision).hexdigest(),
        "caddy_frontend_decision_digest",
    )
    exact_data(
        [
            candidate["repository"],
            candidate["build_action_invocations"],
            candidate["producer_run_id"],
            candidate["producer_run_attempt"],
            candidate["producer_head"],
            candidate["inputs"],
            one_object(decision)["current_head"],
        ],
        [
            CADDY_REPOSITORY,
            1,
            origin["run_id"],
            1,
            material,
            state["inputs"],
            material,
        ],
    )
    require(
        state["mode"] == "reuse"
        and "publisher_repair" not in admission
        and "ordinary_reader" not in admission,
        "caddy_frontend_original_build",
    )
    caddy_frontend_artifacts(origin)


_CADDY_COMPILER_RETENTION = "Retain qualified Caddy compiler"


def caddy_frontend_skipped_build(job: dict[str, Any]) -> None:
    """Reject contradictory native results before treating a build as unspent."""
    steps = job["steps"]
    # A frontend candidate-D dispatch cannot import. The always() diagnostic
    # upload can still succeed after a failed prebuild check.
    must_skip = {
        _REPAIR_IMPORT_STEP,
        _REPAIR_DECISION_STEP,
        "Charge retained Caddy compiler upload budget",
        _CADDY_COMPILER_RETENTION,
    }
    seen: set[str] = set()
    for step in steps:
        name = step["name"]
        if job["conclusion"] == "skipped" or name in must_skip:
            if name in seen:
                raise ValueError("Caddy source build history ambiguous")
            seen.add(name)
            start, end = step["started_at"], step["completed_at"]
            if (
                step["status"] != "completed"
                or step["conclusion"] != "skipped"
                or not (
                    (start is None and end is None)
                    or (
                        start is not None
                        and end is not None
                        and _publisher_time(start) == _publisher_time(end)
                    )
                )
            ):
                raise ValueError("Caddy skipped build contradicts native steps")


def caddy_producer_steps(job: dict[str, Any], *, frontend: bool) -> list[dict[str, Any]]:
    """Bind the ordered successful native steps to their exact attempt evidence."""
    steps = job.get("steps")
    if (
        type(steps) is not list
        or any(
            type(row) is not dict or type(row.get("number")) is not int or row["number"] <= 0
            for row in steps
        )
        or len({row["number"] for row in steps}) != len(steps)
    ):
        raise ValueError("Caddy original producer step inventory differs")
    required = [
        "Prepare the retained Caddy compiler",
        "Install pinned compiler metadata scanner and DB",
        "Qualify Caddy compiler and two independent root derivations",
        _REPAIR_BUILD_STEP,
        _REPAIR_DECISION_STEP,
        _CADDY_COMPILER_RETENTION,
    ]
    if frontend:
        required.append(_REPAIR_UPLOAD_STEP)
    fields = ("number", "name", "status", "conclusion", "started_at", "completed_at")
    prior_number = 0
    prior_end = _publisher_time(job["started_at"])
    observed = []
    for name in required:
        matches = [s for s in steps if s["name"] == name]
        if (
            len(matches) != 1
            or matches[0]["status"] != "completed"
            or matches[0]["conclusion"] != "success"
        ):
            raise ValueError("Caddy original compiler qualification step did not succeed: " + name)
        step = matches[0]
        started = _publisher_time(step["started_at"])
        completed = _publisher_time(step["completed_at"])
        if step["number"] <= prior_number or not (
            prior_end <= started <= completed <= _publisher_time(job["completed_at"])
        ):
            raise ValueError("Caddy original compiler qualification step order differs: " + name)
        prior_number, prior_end = step["number"], completed
        observed.append({key: step[key] for key in fields})
    return observed


def caddy_frontend_artifacts(
    producer: dict[str, Any], read: Callable[[str], Any] | None = None
) -> None:
    """Both transports must still belong to the original successful attempt and be unexpired."""
    from scripts.ci.prometheus_source_image import exact_data, require

    if read is not None:
        run, job = _publisher_attempt_job(
            read,
            producer["run_id"],
            1,
            producer["head"],
            "frontend-ci.yml",
            "caddy-contract",
            "workflow_dispatch",
        )
        if job is None:
            raise ValueError("Caddy original frontend job missing")
        require(
            job["id"] == producer["job_id"]
            and run["workflow_id"] == _REPAIR_CADDY_WORKFLOW
            and run["head_branch"]
            == job["head_branch"]
            == producer["artifact"]["workflow_run"]["head_branch"]
            and run["status"] == job["status"] == "completed"
            and run["conclusion"] == job["conclusion"] == "success"
            and all(_publisher_account(run[key]) for key in ("actor", "triggering_actor")),
            "caddy_frontend_original_job",
        )
        exact_data(caddy_producer_steps(job, frontend=True), producer["native_steps"])
    for key in ("artifact", "compiler_artifact"):
        artifact = producer[key]
        if read is not None:
            current = read(f"/actions/artifacts/{artifact['id']}")
            fields = (
                "id",
                "name",
                "workflow_run",
                "digest",
                "size_in_bytes",
                "created_at",
                "expires_at",
            )
            exact_data([current[k] for k in fields], [artifact[k] for k in fields])
            require(current["expired"] is False, "caddy_frontend_artifact_expired")
        require(
            artifact["expired"] is False
            and _publisher_time(artifact["created_at"])
            <= datetime.now(timezone.utc)
            < _publisher_time(artifact["expires_at"]),
            "caddy_frontend_artifact_expired",
        )


def caddy_recheck_admission(
    read: Callable[[str], Any], admission: dict[str, Any], pr: dict[str, Any]
) -> None:
    """Rebind the admitted source and retained frontend transports to fresh GitHub reads."""
    from scripts.ci.prometheus_source_image import QualificationError, exact_data

    try:
        exact_data(pr["number"], admission["source_pr"])
        exact_data(pr["head"]["sha"], admission["pr_head"])
        for key in ("publisher_repair", "ordinary_reader", "frontend_source"):
            exact_data(pr.get(key), admission.get(key))
    except QualificationError as error:
        raise ValueError("Caddy current authenticated PR source changed") from error
    if admission.get("frontend_source") and admission["mode"] == "reuse":
        caddy_frontend_artifacts(admission["producer"], read)


def _caddy_repair_pr(
    read: Callable[[str], Any],
    pr: dict[str, Any],
    selected: str,
    kind: str,
    event: dict[str, Any],
    current_step: str,
) -> dict[str, Any]:
    historical = kind == "push"
    if pr["number"] in (2484, 2494, 2495, 2497, 2501):
        raise ValueError("Caddy ordinary PR cannot claim publisher repair")
    if kind == "workflow_dispatch":
        bound = event["inputs"].get("caddy_source_sha")
        if bound == selected and not _otel_repair_pr(pr):
            frontend = _caddy_frontend_pr(read, pr, selected, kind, event)
            if frontend is not None:
                return frontend
        if (
            not _publisher_account(event["sender"])
            or not isinstance(bound, str)
            or re.fullmatch("repair-v1:" + selected + r":[0-9a-f]{64}", bound) is None
        ):
            raise ValueError("Caddy requires exact delegated dispatch input")
    if not _otel_repair_pr(pr) and kind in {"pull_request", "push"}:
        ordinary = _caddy_ordinary_pr(read, pr, selected, kind, event)
        if ordinary is not None:
            return ordinary
        frontend = _caddy_frontend_pr(read, pr, selected, kind, event)
        if frontend is not None:
            return frontend
    receipt = publisher_repair_dispatch(
        read, pr, historical=historical, current_event=kind == "workflow_dispatch"
    )
    if receipt is None:
        raise ValueError("Caddy source has no qualifying publisher repair dispatch")
    if historical and (event["before"] != receipt["base"] or selected != pr["merge_commit_sha"]):
        raise ValueError("Caddy repair merge source differs")
    if kind != "workflow_dispatch":
        publisher_repair_run(
            read, receipt, selected, "frontend-ci.yml", "caddy-contract", current_step=current_step
        )
    return {**pr, "publisher_repair": receipt}


def caddy_repair_d_admitted(receipt: dict[str, str], source: str, run_id: int) -> bool:
    """The original D must be the independently observed, source-bound build selected for reuse."""
    return source == receipt["producer_head"] and str(run_id) == receipt["producer_run"]


def caddy_producer_in_pr(
    api: Callable[[str], Any], number: int, source: str, final: str, branch: str
) -> bool:
    """Return false only for a producer absent from a complete authenticated PR graph."""
    from types import SimpleNamespace
    from typing import cast

    from scripts.ci.prometheus_source_image import (
        GitHubRead,
        QualificationError,
        authenticate_pr_source,
    )

    prefix = "/repos/" + CADDY_REPOSITORY

    def read(endpoint: str) -> Any:
        return api(endpoint.removeprefix(prefix))

    proof_api = SimpleNamespace(json=read)

    def pages(endpoint: str, key: str | None, count: int) -> list[dict[str, Any]]:
        commits: list[dict[str, Any]] = GitHubRead.pages(
            cast(GitHubRead, proof_api), endpoint, key, count
        )
        heads = [row.get("sha") for row in commits]
        if (
            any(type(sha) is not str or not re.fullmatch(r"[0-9a-f]{40}", sha) for sha in heads)
            or len(set(heads)) != count
            or final not in heads
        ):
            raise ValueError("Caddy authenticated PR commit inventory differs")
        for row in commits:
            parents = row.get("parents")
            if type(parents) is not list or any(
                type(parent) is not dict
                or type(parent.get("sha")) is not str
                or not re.fullmatch(r"[0-9a-f]{40}", parent["sha"])
                for parent in parents
            ):
                raise ValueError("Caddy authenticated PR parent inventory differs")
        return commits

    proof_api.pages = pages
    try:
        authenticate_pr_source(
            cast(GitHubRead, proof_api), number, source, final, "refs/heads/" + branch
        )
    except QualificationError as exc:
        if str(exc) not in {"producer_and_final_within_PR", "producer_ancestor_within_PR"}:
            raise
        return False
    return True


def caddy_owner_dispatch(
    head: str,
    *,
    repair_branch: str | None = None,
    repair_input: str | None = None,
    frontend_branch: str | None = None,
) -> None:
    """Bind the candidate build to the owner's exact dispatch input and sender."""
    env = os.environ
    event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_bytes())
    sender = event["sender"]
    if (
        env["GITHUB_EVENT_NAME"] != "workflow_dispatch"
        or env["GITHUB_RUN_ATTEMPT"] != "1"
        or not (
            env["GITHUB_REF"]
            in {
                "refs/heads/" + branch
                for branch in CADDY_PR_NUMBERS
                if branch != CADDY_ORIGINAL_BRANCH
            }
            or repair_branch is not None
            and env["GITHUB_REF"] == "refs/heads/" + repair_branch
            or frontend_branch is not None
            and env["GITHUB_REF"] == "refs/heads/" + frontend_branch
        )
        or (
            frontend_branch is not None
            and (
                repair_branch is not None
                or repair_input is not None
                or not _publisher_account(sender)
            )
        )
        or env["GITHUB_SHA"] != head
        or event["ref"] not in (env["GITHUB_REF"].removeprefix("refs/heads/"), env["GITHUB_REF"])
        or (
            repair_branch is not None
            and (
                not isinstance(repair_input, str)
                or re.fullmatch("repair-v1:" + head + r":[0-9a-f]{64}", repair_input) is None
            )
        )
        or event["inputs"]
        != {
            "caddy_action": "candidate-D",
            "caddy_source_sha": repair_input if repair_branch is not None else head,
        }
        or sender["type"] != "User"
        or sender["login"] != CADDY_REPOSITORY.split("/")[0]
        or sender["login"] != env["GITHUB_ACTOR"]
        or type(sender["id"]) is not int
        or sender["id"] <= 0
        or (repair_branch is not None and sender["id"] != 169792616)
        or str(sender["id"]) != env["GITHUB_ACTOR_ID"]
    ):
        raise ValueError("Caddy requires the owner's exact frozen source dispatch")


def _caddy_otel_replay_bounds(inventory: list[dict[str, Any]]) -> None:
    """Reserve 16 MiB for the 15 new files without lending it to the #2508 profile."""
    prior_bytes = extension_bytes = 0
    observed: set[str] = set()
    for row in inventory:
        name = row["path"]
        if name.startswith("otel-"):
            extension_bytes += row["size"]
            observed.add(name)
        else:
            prior_bytes += row["size"]
    if (
        observed != _CADDY_OTEL_MEMBERS
        or prior_bytes > _CADDY_REPLAY_MAX_BYTES
        or extension_bytes > _CADDY_OTEL_MAX_BYTES
    ):
        raise ValueError("Caddy OTel replay members or byte limits differ")


def validate_caddy_prebuild(
    work: Path, inputs: dict[str, dict[str, object]], checked_head: str, deadline: float
) -> dict[str, Any]:
    """Bind the current metadata step and return the checked build admission."""
    from scripts.ci.prometheus_source_image import (
        canonical_data,
        exact_data,
        _xnet062_member,
        one_object,
        real_directory,
        tree_inventory,
    )

    def read_object(path: Path, limit: int) -> tuple[dict[str, Any], str]:
        if path.lstat().st_size > limit:
            raise ValueError("Caddy prebuild JSON exceeds size bound")
        raw = _xnet062_member(path.parent, path.name, deadline)
        if len(raw) > limit:
            raise ValueError("Caddy prebuild JSON exceeds size bound")
        return one_object(raw), hashlib.sha256(raw).hexdigest()

    env = os.environ
    state, _ = read_object(work / "caddy-admission/admission.json", 4 * 1024**2)
    repository = "Katsiarynakavaleuskaya/PulsePlate"
    if (
        env["GITHUB_EVENT_NAME"] != "workflow_dispatch"
        or env["CADDY_ACTION"] != "candidate-D"
        or env["GITHUB_REPOSITORY"] != repository
        or env["GITHUB_REPOSITORY_ID"] != "1043311030"
        or not env["GITHUB_REF"].startswith("refs/heads/")
        or not re.fullmatch(r"[0-9a-f]{40}", checked_head)
        or env["GITHUB_SHA"] != checked_head
        or env["GITHUB_RUN_ATTEMPT"] != "1"
        or not re.fullmatch(r"[1-9][0-9]*", env["GITHUB_RUN_ID"])
    ):
        raise ValueError("Caddy prebuild event or source differs")
    if env["GITHUB_REF"] != "refs/heads/" + CADDY_ORIGINAL_BRANCH:
        caddy_owner_dispatch(
            checked_head,
            repair_branch=state.get("source_branch") if state.get("publisher_repair") else None,
            repair_input=state.get("publisher_repair", {}).get("input"),
            frontend_branch=state.get("frontend_source", {}).get("branch"),
        )
    run_id = int(env["GITHUB_RUN_ID"])
    expected_state = {
        "mode": "build",
        "repository": repository,
        "repository_id": 1043311030,
        "current_head": checked_head,
        "current_run_id": run_id,
        "current_run_attempt": 1,
        "inputs": inputs,
    }
    if env["GITHUB_REF"] != "refs/heads/" + CADDY_ORIGINAL_BRANCH:
        expected_state["source_branch"] = env["GITHUB_REF"].removeprefix("refs/heads/")
        expected_state["pr_head"] = checked_head
        if type(state.get("source_pr")) is not int or state["source_pr"] <= 0:
            raise ValueError("Caddy admitted PR number is invalid")
    exact_data({key: state.get(key) for key in expected_state}, expected_state)
    metadata = work / "caddy-xnet062-metadata"
    report, report_hash = read_object(metadata / "evidence/qualification.json", 16 * 1024**2)
    recipe = inputs["frontend/Dockerfile.caddy-spa"]["sha256"]
    if not isinstance(recipe, str):
        raise ValueError("Caddy qualification identity or cleanup differs")
    compress = caddy_metadata_requires_compress(recipe)
    otel = recipe == CADDY_OTEL_RECIPE_SHA256
    xnet064 = otel or recipe == CADDY_XNET064_RECIPE_SHA256
    expected_report = {
        "status": CADDY_COMPRESS_METADATA_SUCCESS if compress else CADDY_XNET062_METADATA_SUCCESS,
        "failure": None,
        "go_build_invocations": 0,
        "authored_action": (
            "github.com/klauspost/compress@v1.20.2" if compress else "golang.org/x/net@v0.62.0"
        ),
        "source_head": checked_head,
        "run_id": run_id,
        "run_attempt": 1,
        "recipe_sha256": recipe,
    }
    if otel:
        expected_report.update(
            status=CADDY_OTEL_METADATA_SUCCESS, authored_action=CADDY_OTEL_ACTION
        )
    elif xnet064:
        expected_report.update(
            status=CADDY_XNET064_METADATA_SUCCESS, authored_action="golang.org/x/net@v0.64.0"
        )
    exact_data({key: report[key] for key in expected_report}, expected_report)
    from scripts.ci.caddy_compiler.retained import CADDY_COMPILER_SOURCE

    compiler_digest = (
        "sha256:6fa4e6dc2fc42920e53eb6b6a7e928155dc68282060f0901ec3cdd134c3a0eb5"
        if recipe == _CADDY_STOCK_RECIPE
        else "sha256:b07c4ffeb19edb75ab2d5e367aaa288abae4d7735cfe6f171d2f06166bee6bb3"  # pragma: allowlist secret - historical compiler digest
    )
    version_digest = "3008ffc50874cac169bf0446997798346d244c5c1ff94af771a02191f465a4b1"  # pragma: allowlist secret - historical compiler version
    if xnet064:
        compiler_digest = CADDY_COMPILER_SOURCE.partition("@")[2]
        version_digest = "16786534b3f9b86388a2a8cec9bd30656ede36985087ac7cacede25b2456272c"  # pragma: allowlist secret - Go 1.26.12 version
    if (
        report["compiler_platform"]["digest"] != compiler_digest
        or report.get("cleanup_failure") is not None
        or set(report["derivations"]) != {"a", "b"}
        or report["compiler_go_version_sha256"] != version_digest
        or type(report["compiler_scan"]["Secrets_fields_absent"]) is not int
        or report["compiler_scan"]["Secrets_fields_absent"] <= 0
    ):
        raise ValueError("Caddy qualification identity or cleanup differs")

    # The current successful producer validates the native commands and cleanup, then
    # exports its report/inventory binding. Require every distinct replay and version start.
    native = report["native_commands"]
    if not isinstance(native, list) or not native:
        raise ValueError("Caddy native evidence missing")
    starts = [row for row in native if row["argv"][3:5] == ["start", "--attach"]]
    replay = _caddy_replay_phases(compress, xnet064, otel)
    channels = {
        f"{lane}-{phase}-{network}-native.stdout"
        for lane in ("a", "b")
        for phase in replay
        for network in ("online", "offline")
    } | {"compiler-native-version.stdout"}
    ids = {row["argv"][-1] for row in starts}
    if (
        not all(
            type(row["exit"]) is int and row["exit"] == 0 and row["failure"] is None
            for row in native
        )
        or {Path(row["stdout"]).name for row in starts} != channels
        or len(starts) != len(ids)
        or len(ids) != len(channels)
        or not all(isinstance(cid, str) and re.fullmatch(r"[0-9a-f]{64}", cid) for cid in ids)
        or Path(native[-1]["stdout"]).name != "cleanup-absence.stdout"
    ):
        raise ValueError("Caddy native replay or terminal cleanup evidence differs")

    left, right = metadata / "a/output", metadata / "b/output"
    real_directory(left)
    real_directory(right)
    if left.samefile(right):
        raise ValueError("Caddy replay roots alias")
    previous = None
    expected_members = 54 if compress else 39
    expected_profile = CADDY_COMPRESS_PROFILE_SHA256 if compress else CADDY_XNET062_PROFILE_SHA256
    if otel:
        expected_members = 84
        expected_profile = CADDY_OTEL_PROFILE_SHA256
    elif xnet064:
        expected_members = 69
        expected_profile = CADDY_XNET064_PROFILE_SHA256
    for label, output in (("a", left), ("b", right)):
        # Each action adds two six-member captures, two post-get locks and its delta.
        with os.scandir(output) as entries:
            count = 0
            for entry in entries:
                count += 1
                if (
                    count > expected_members
                    or not entry.is_file(follow_symlinks=False)
                    or entry.stat(follow_symlinks=False).st_nlink != 1
                ):
                    raise ValueError("Caddy replay member inventory differs")
        if count != expected_members:
            raise ValueError("Caddy replay member inventory differs")
        maximum = _CADDY_REPLAY_MAX_BYTES + (_CADDY_OTEL_MAX_BYTES if otel else 0)
        inventory = tree_inventory(output, maximum=maximum, deadline=deadline)
        if otel:
            _caddy_otel_replay_bounds(inventory)
        if previous is not None:
            exact_data(inventory, previous)
        previous = inventory
        binding = hashlib.sha256(canonical_data([report_hash, inventory])).hexdigest()
        if binding != env["CADDY_METADATA_BINDING"]:
            raise ValueError("Caddy metadata step binding differs")
        result = validate_caddy_xnet062_metadata(
            output, deadline=deadline, compress=compress, xnet064=xnet064, otel=otel
        )
        exact_data(result, report["derivations"][label])
        if _caddy_xnet062_profile(output, inventory, result, deadline) != expected_profile:
            raise ValueError("Caddy reviewed selected-source profile differs")
    return state


# The original module checksum remains pre-replacement source evidence.
CADDY_SOURCE_MODULES = {
    "github.com/go-jose/go-jose/v3": ("v3.0.5", "h1:BLLJWbC4nMZOfuPVxoZIxeYsn6Nl2r1fITaJ78UQlVQ="),
    "github.com/go-jose/go-jose/v4": ("v4.1.6", "h1:sNRkftxFJxwsILiQukqp5z83QBSmntVwmgRY7AqBDO4="),
}
CADDY_D_CONFIG = (
    b'{"admin":{"disabled":true,"config":{"persist":false}},"apps":{"http":{"servers":'
    b'{"ci":{"listen":["127.0.0.1:18080"],"automatic_https":{"disable":true},'
    b'"routes":[{"handle":[{"handler":"static_response","body":'
    b'"pulseplate-caddy-D\\nHOME={env.HOME}\\nTMPDIR={env.TMPDIR}\\n"}]}]}}}}}\n'
)
CADDY_PATCHED_ROOT = "/opt/go-jose-v3.0.5-patched"
CADDY_BUILD_EVIDENCE_PATH = "/usr/share/pulseplate-caddy-build"
CADDY_V3_BUILD_MEMBERS = frozenset(
    {
        "patch-tool.txt",
        "inputs.sha256",
        "original-tree.sha256",
        "copied-tree.sha256",
        "patched-tree.sha256",
        "post-unit-tree.sha256",
        "post-build-tree.sha256",
        "original-post-build-tree.sha256",
        "jose-tests.jsonl",
        "compat-tests.jsonl",
        "modules.json",
        "module-graph.txt",
        "import-graph.txt",
        "build-module.sha256",
        "build-info.txt",
        "binary.sha256",
    }
)
CADDY_STDLIB_ROOT = "/opt/go1.26.12-http-patched"
CADDY_STDLIB_BASELINE_ROOT = "/opt/go1.26.12-http-baseline"
CADDY_STDLIB_ORIGINAL_TREE = "8e2c8b62260d331663e556555c58e065b516114e283e1dd21a244f5e14ba9222"
CADDY_STDLIB_BASELINE_TREE = "c0c302993cf428af95981aa52080846bfe1f5e21968be9b6e83ec3c5b1c0a978"
CADDY_STDLIB_PATCHED_TREE = "b54452b42c5eb16148285741b76674e00b7c7d90e2cd4bbcb813720a51d8e447"
CADDY_STDLIB_ORIGINAL_COUNT = 15066
CADDY_STDLIB_PATCH_SHA256 = "9beb880c561244794fda6176ac17f3f9c1690ae31fc26ac069afbf452e1c3f22"
CADDY_STDLIB_FIXTURE_SHA256 = "2dc6f44b2e7a95a1b970cdbbcf70ddc532c35921c4b83ff80ca6e48b20a1c32e"
CADDY_STDLIB_BEFORE_SHA256 = "51b8bad342f6c505b1be224bf7074f293fb2b2a36f4a0bacc28ad27329a585f4"
CADDY_STDLIB_AFTER_SHA256 = "2e8683b4bbfda8eef2517ad67566d766b93beffc7516f290dd12efa062a72823"
CADDY_GO_BINARY_SHA256 = "1ab3b2ed59d179838467f14adbbbb9d0a852b203653aead268356465c3d4039f"
CADDY_STDLIB_MEMBERS = frozenset(
    {
        "stdlib-inputs.sha256",
        "stdlib-original-tree.sha256",
        "stdlib-baseline-tree.sha256",
        "stdlib-patched-tree.sha256",
        "stdlib-post-tests-tree.sha256",
        "stdlib-post-build-tree.sha256",
        "stdlib-original-post-build-tree.sha256",
        "stdlib-baseline-red.jsonl",
        "stdlib-baseline-controls.jsonl",
        "stdlib-patched-tests.jsonl",
        "stdlib-test-inventory.txt",
        "stdlib-test-commands.txt",
    }
)
CADDY_BUILD_MEMBERS = CADDY_V3_BUILD_MEMBERS | CADDY_STDLIB_MEMBERS
CADDY_V3_TOTAL_BYTES = 8 * 1024**2
CADDY_STDLIB_TOTAL_BYTES = 16 * 1024**2
CADDY_SOURCE_TOTAL_BYTES = 24 * 1024**2
CADDY_SOURCE_TAR_BYTES = CADDY_SOURCE_TOTAL_BYTES + 1024**2
CADDY_STDLIB_MEMBER_LIMITS = {
    "stdlib-inputs.sha256": 4096,
    "stdlib-test-inventory.txt": 65536,
    "stdlib-test-commands.txt": 16384,
}
CADDY_STDLIB_CUSTOM_TOPS = [
    "TestPPHTTPConnectionBaseline",
    "TestPPHTTPConnectionSurvivors",
    "TestPPHTTPConnectionFieldNameCase",
    "TestPPHTTPBoundaryControls",
    "TestPPHTTPFramingControls",
    "TestPPHTTPMalformedReaderControls",
    "TestPPHTTPMalformedAcceptedParity",
    "TestPPHTTPResponseWriteRoundTrip",
    "TestPPHTTPTransportCloseNominees",
    "TestPPHTTPTransportPersistenceOptions",
    "TestPPHTTPPersistenceOptions",
    "TestPPHTTPPersistenceBoundaryControls",
    "TestPPHTTPPersistenceWriteRoundTrip",
]
CADDY_STDLIB_CUSTOM_SUBTESTS = {
    "TestPPHTTPConnectionSurvivors": [
        "close_only",
        "repeated_close",
        "first",
        "middle",
        "last",
        "separate_fields",
        "duplicates_and_spelling",
        "ows_empty",
        "opaque_near_misses",
    ],
    "TestPPHTTPBoundaryControls": [
        "no_connection",
        "upgrade_no_close",
        "empty_elements_no_close",
        "near_misses_no_close",
        "http10_close",
        "http10_keepalive",
        "http10_close_keepalive",
        "request_false_flag",
    ],
    "TestPPHTTPFramingControls": [
        "content_length_nomination",
        "chunked_trailer",
        "eof_delimited",
        "truncated_content_length",
        "head",
        "no_content",
        "not_modified",
    ],
    "TestPPHTTPMalformedReaderControls": [
        "embedded_cr",
        "nul_value",
        "invalid_field_name",
        "bare_lf_broken_field",
        "invalid_content_length",
        "invalid_transfer_coding",
    ],
    "TestPPHTTPMalformedAcceptedParity": [
        "legacy_space_field_name",
        "opaque_obs_text",
        "bare_lf_lines",
        "folded_ows",
    ],
    "TestPPHTTPPersistenceOptions": [
        "same_line",
        "reversed",
        "split_fields",
        "case_duplicate_controls",
        "nominees",
        "duplicate_nominees",
        "ows_empty",
        "opaque_near_misses",
    ],
    "TestPPHTTPPersistenceBoundaryControls": [
        "keepalive_only",
        "keepalive_with_nominees",
        "eof_close_without_close_token",
        "request_both_controls",
    ],
    "TestPPHTTPPersistenceWriteRoundTrip": ["controls_only", "controls_and_nominees"],
}
CADDY_STDLIB_BASELINE_CUSTOM = {
    "TestPPHTTPBoundaryControls",
    "TestPPHTTPMalformedReaderControls",
    "TestPPHTTPMalformedAcceptedParity",
    "TestPPHTTPPersistenceBoundaryControls",
}
CADDY_STDLIB_UPSTREAM_TOPS = [
    "TestReadResponse",
    "TestWriteResponse",
    "TestReadResponseErrors",
    "TestResponseWritesOnlySingleConnectionClose",
    "TestReadResponseCloseInMiddle",
    "TestResponseContentLengthShortBody",
    "TestTransportConnectionCloseOnResponse",
    "TestTransportConnectionCloseOnRequest",
    "TestTransportRespectRequestWantsClose",
    "TestTransportReadToEndReusesConn",
    "TestIssue3644",
    "TestTransportResponseBodyWritableOnProtocolSwitch",
]
CADDY_STDLIB_HELPERS = {
    "src/net/http/internal/ascii/print.go": "f2af00c0c1b74c279c0bd7d1b0054a5440cb4046cbd60292dfc1aa4ada76845e",
    "src/net/http/server.go": "832934b96383a274d363bc3a3e77d2eac8507ab6a7c401858c53294b753eaeaa",
    "src/net/textproto/reader.go": "fe649123b4df42a4aeb7713aa3f8028de61897072874f37c67c497bd6bbf734f",
    "src/net/textproto/textproto.go": "e4f0d94752345b5dec4fe7f4805531e8036a9cd44131d807cafa700dd5323901",
    "src/vendor/golang.org/x/net/http/httpguts/httplex.go": "8cfd5819dc821d45f82fde10afff4b2e652535b0091e0559fc8ad7766051a2c2",
}

CADDY_ORIGINAL_TREE = "1c0d532bafdf2a7de4fea465082117f97e6e8bcf31e1704203f838a873901ce1"
CADDY_PATCHED_TREE = "e71a63d7a08abecf4c3f2f72c41c1f469c097d853eafe854fdb6e782a70e1065"
CADDY_PATCH_SHA256 = "f0e1b6f4791089dfebbc9a742533af650268e87bffec09847190e59da04aad27"
CADDY_COMPAT_SHA256 = "628d25c62a2141fb35bea13003483a22f277b3b2c9ba319ff5a53b7b591e7de6"
CADDY_IMPORT_CHAIN = (
    "github.com/caddyserver/caddy/v2/cmd/caddy",
    "github.com/caddyserver/caddy/v2/modules/standard",
    "github.com/caddyserver/caddy/v2/modules/caddypki",
    "github.com/smallstep/certificates/authority",
    "go.step.sm/crypto/jose",
    "github.com/go-jose/go-jose/v3",
)


CADDY_MODULE = "github.com/caddyserver/caddy/v2"
CADDY_UPGRADE_CVE = "CVE-2026-55458"

CADDY_CI_FIXED_SOURCES = {
    ".github/workflows/frontend-ci.yml",
    "deploy/Caddyfile",
    "deploy/Caddyfile.production",
    "scripts/ci/check_docker_runtime_dependency_surface.py",
    "scripts/ci/prometheus_source_image.py",
    "scripts/ci/caddy_compiler/Dockerfile",
    "scripts/ci/caddy_compiler/payload.pinned",
    "scripts/ci/caddy_compiler/produce.sh",
    "scripts/ci/caddy_compiler/repair.sh",
    "scripts/ci/caddy_compiler/retained.py",
    "scripts/ci/check_trivy_ignore_policy_expiry.py",
    "trivy/ignore-policy.rego",
}


def caddy_ci_checkout_inventory(
    root: Path, git: str, remaining: Callable[[float], float]
) -> dict[str, dict[str, object]]:
    """Re-enumerate all tracked frontend files and require a clean governed worktree."""
    from scripts.ci.prometheus_source_image import Native

    if not Path(git).is_absolute() or git != shutil.which("git"):
        raise ValueError("Caddy checkout requires the resolved Git executable")
    fixed = sorted(CADDY_CI_FIXED_SOURCES)
    argv = [
        git,
        "--no-replace-objects",
        "-c",
        "core.fsmonitor=false",
        "-c",
        "core.hooksPath=" + os.devnull,
    ]
    env = {
        "PATH": os.defpath,
        "LANG": "C",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_TERMINAL_PROMPT": "0",
    }
    with tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"]) as work:
        native = Native(
            Path(work).resolve(strict=True), time.monotonic() + remaining(float("inf")), 0
        )
        status = native.run(
            [*argv, "status", "--porcelain", "--untracked-files=all", "--", "frontend/", *fixed],
            "status",
            env,
            cwd=root,
            maximum_seconds=60,
            output_bound=8 * 1024**2,
        )
        if status:
            raise ValueError("Caddy build context is dirty")
        raw = native.run(
            [*argv, "ls-files", "-z", "--", "frontend/"],
            "tracked",
            env,
            cwd=root,
            maximum_seconds=60,
            output_bound=8 * 1024**2,
        )
    if not raw.endswith(b"\0"):
        raise ValueError("Caddy tracked frontend inventory is incomplete")
    return caddy_ci_source_inventory(root, raw[:-1].decode().split("\0") + fixed)


def caddy_ci_source_inventory(root: Path, paths: list[str]) -> dict[str, dict[str, object]]:
    """Hash the caller-enumerated complete tracked build context and fixed CI owners."""
    fixed = CADDY_CI_FIXED_SOURCES
    selected = set(paths)
    if (
        len(selected) != len(paths)
        or not fixed <= selected
        or not {
            "frontend/Dockerfile.caddy-spa",
            "frontend/package-lock.json",
            "frontend/.dockerignore",
        }
        <= selected
        or any(not (name.startswith("frontend/") or name in fixed) for name in selected)
    ):
        raise ValueError("Caddy relevant source inventory is incomplete or ambiguous")
    inventory: dict[str, dict[str, object]] = {}
    for name in sorted(selected):
        relative = PurePosixPath(name)
        if (
            relative.is_absolute()
            or relative.as_posix() != name
            or ".." in relative.parts
            or "\\" in name
        ):
            raise ValueError("Caddy relevant source path alias")
        path = root / name
        for parent in path.parents:
            if parent == root:
                break
            if parent.is_symlink() or not parent.is_dir():
                raise ValueError("Caddy relevant source parent alias")
        if path.is_symlink() or not stat.S_ISREG(path.stat().st_mode):
            raise ValueError("Caddy relevant source is not a regular file")
        raw = path.read_bytes()
        inventory[name] = {
            "sha256": hashlib.sha256(raw).hexdigest(),
            "bytes": len(raw),
            "mode": stat.S_IMODE(path.stat().st_mode),
        }
    return inventory


def clean_staged_caddy_build_context(work: Path, context: Path, identity: tuple[int, int]) -> None:
    """Remove only the staged directory observed at creation."""
    if context.parent != work or not context.name.startswith("caddy-build-context-"):
        raise ValueError("Caddy staged build context ownership differs")
    parent = os.open(work, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.stat(context.name, dir_fd=parent, follow_symlinks=False)
        if not stat.S_ISDIR(info.st_mode) or (info.st_dev, info.st_ino) != identity:
            raise ValueError("Caddy staged build context identity differs")
        if not shutil.rmtree.avoids_symlink_attacks:
            raise ValueError("Caddy staged build context requires fd-safe cleanup")
        shutil.rmtree(context.name, dir_fd=parent)
    finally:
        os.close(parent)


def stage_caddy_build_context(
    root: Path,
    work: Path,
    inputs: dict[str, dict[str, object]],
    remaining: Callable[[float], float],
) -> tuple[Path, tuple[int, int]]:
    """Populate the Docker context and retain its identity for the cleanup handoff."""
    context = Path(tempfile.mkdtemp(prefix="caddy-build-context-", dir=work))
    created = context.lstat()
    identity = (created.st_dev, created.st_ino)
    try:
        for name, expected in inputs.items():
            if not name.startswith("frontend/"):
                continue
            remaining(1)
            source = root / name
            with os.fdopen(
                os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
            ) as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size != expected["bytes"]:
                    raise ValueError("Caddy build context source changed before staging")
                raw = stream.read(info.st_size + 1)
            mode = stat.S_IMODE(info.st_mode)
            if {
                "sha256": hashlib.sha256(raw).hexdigest(),
                "bytes": len(raw),
                "mode": mode,
            } != expected:
                raise ValueError("Caddy build context source changed before staging")
            target = context / source.relative_to(root / "frontend")
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as stream:
                stream.write(raw)
            target.chmod(mode)
    except BaseException as error:
        try:
            clean_staged_caddy_build_context(work, context, identity)
        except (OSError, ValueError) as cleanup_error:
            error.add_note(f"Caddy staged build context cleanup failed: {cleanup_error}")
        raise
    return context, identity


_CADDY_SYNTHETIC_ENVIRONMENT = (
    "HOME=/run/pulseplate-caddy-tmp",
    "TMPDIR=/run/pulseplate-caddy-tmp",
    "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
    "CADDY_VERSION=v2.11.9",
    "XDG_CONFIG_HOME=/config",
    "XDG_DATA_HOME=/data",
)


def _is_caddy_synthetic_environment(value: object) -> bool:
    """Require the six reviewed bindings of the patched candidate."""
    return (
        type(value) is list
        and len(value) == len(_CADDY_SYNTHETIC_ENVIRONMENT)
        and all(type(entry) is str for entry in value)
        and Counter(value) == Counter(_CADDY_SYNTHETIC_ENVIRONMENT)
    )


# This is a second, finite runtime contour. CADDY_D_CONFIG remains byte-for-byte static.
CADDY_UPGRADE_CONFIG = (
    b'{"admin":{"disabled":true,"config":{"persist":false}},"apps":{"http":{"servers":'
    b'{"ci":{"listen":["127.0.0.1:18080"],"automatic_https":{"disable":true},'
    b'"routes":[{"match":[{"path":["/ws"]}],"handle":[{"handler":"reverse_proxy",'
    b'"upstreams":[{"dial":"127.0.0.1:18081"}],"transport":{"protocol":"http",'
    b'"dial_timeout":2000000000,"response_header_timeout":5000000000}}]},'
    b'{"handle":[{"handler":"static_response","body":'
    b'"pulseplate-caddy-D\\nHOME={env.HOME}\\nTMPDIR={env.TMPDIR}\\n"}]}]}}}}}\n'
)


def _caddy_upgrade_cases() -> dict[str, tuple[bytes, bytes, bool]]:
    """Closed synthetic HTTP/1.1 cases; no general network-protocol parser or generator."""
    request = (
        b"GET /ws HTTP/1.1\r\nHost: localhost\r\nConnection: Upgrade\r\n"
        b"Upgrade: websocket\r\nSec-WebSocket-Version: 13\r\n"
        b"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n"
    )
    preserved = (
        b"X-End-To-End: first\r\nx-end-to-end: second\r\n"
        b"Sec-WebSocket-Accept: s3pPLMBiTxaQ9kYGzzhZRbK+xOo=\r\n"
    )
    return {
        "upgrade": (
            request,
            b"HTTP/1.1 101 Switching Protocols\r\nConnection: upgrade\r\nUpgrade: websocket\r\n"
            + preserved
            + b"\r\n",
            True,
        ),
        "ordinary-200": (
            b"GET /ws HTTP/1.1\r\nHost: localhost\r\n\r\n",
            b"HTTP/1.1 200 OK\r\nContent-Length: 15\r\n"
            b"Connection: keep-alive\r\nKeep-Alive: timeout=5\r\n"
            b"X-End-To-End: first\r\nx-end-to-end: second\r\n\r\nordinary-body\r\n",
            False,
        ),
    }


def _caddy_websocket_frame(payload: bytes, *, masked: bool) -> bytes:
    """One short, final text frame for the two literal ASCII sentinels."""
    if payload not in (b"PP2494-client", b"PP2494-server"):
        raise ValueError("Caddy fixture sentinel differs")
    if not masked:
        return bytes((0x81, len(payload))) + payload
    mask = b"\x13\x57\x9b\xdf"
    return (
        bytes((0x81, 0x80 | len(payload)))
        + mask
        + bytes(value ^ mask[index % 4] for index, value in enumerate(payload))
    )


_CADDY_UPGRADE_GUEST = r"""
set -eu
set -o pipefail
cd /run/pulseplate-caddy-tmp
mkdir "$1"
cd "$1"
ulimit -f 8
server_pid=
client_pid=
finish() {
  primary=$?
  trap - EXIT HUP INT TERM
  set +e
  for role in server client; do
    if [ "$role" = server ]; then pid=$server_pid; else pid=$client_pid; fi
    stop=255
    if [ -n "$pid" ]; then kill -STOP "$pid" 2>stop-"$role".stderr; stop=$?; fi
    printf '%s\n' "$stop" >stop-"$role".result
  done
  for role in server client; do
    if [ "$role" = server ]; then pid=$server_pid; else pid=$client_pid; fi
    killed=255
    if [ -n "$pid" ]; then kill -KILL "$pid" 2>kill-"$role".stderr; killed=$?; fi
    waited=255
    if [ -n "$pid" ]; then wait "$pid" 2>wait-"$role".stderr; waited=$?; fi
    printf 'TERMINAL role=%s stop=%s kill=%s wait=%s\n' \
      "$role" "$(cat stop-"$role".result)" "$killed" "$waited"
  done
  capture=0
  for channel in server-received client-received server-sent server-stderr client-stderr \
      stop-server.stderr stop-client.stderr kill-server.stderr kill-client.stderr \
      wait-server.stderr wait-client.stderr; do
    if [ ! -f "$channel" ]; then
      printf 'FILE name=%s missing=1\n' "$channel"
      capture=1
      continue
    fi
    bytes=$(wc -c <"$channel")
    if [ "$bytes" -gt 8192 ]; then capture=1; fi
    hex=$(head -c 8192 "$channel" | od -An -v -tx1 | tr -d ' \n')
    if [ "$?" -ne 0 ]; then capture=1; fi
    printf 'FILE name=%s bytes=%s hex=%s\n' "$channel" "$bytes" "$hex"
  done
  printf 'RESULT primary=%s capture=%s\n' "$primary" "$capture"
  if [ "$primary" -ne 0 ]; then exit "$primary"; fi
  exit "$capture"
}
trap finish EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
for file in server-received client-received server-stderr client-stderr \
    stop-server.stderr stop-client.stderr kill-server.stderr kill-client.stderr \
    wait-server.stderr wait-client.stderr; do : >"$file"; done
mkfifo server-in client-in
exec 3<>server-in
exec 4<>client-in
/bin/busybox nc -l -p 18081 -s 127.0.0.1 <server-in >server-received 2>server-stderr 3>&- 4>&- &
server_pid=$!
i=0
until /bin/busybox awk '$2 == "0100007F:46A1" && $4 == "0A" { found=1 } END { exit !found }' /proc/net/tcp; do
  i=$((i+1)); [ "$i" -le 4 ]; sleep 1
done
/bin/busybox nc 127.0.0.1 18080 <client-in >client-received 2>client-stderr 3>&- 4>&- &
client_pid=$!
printf '%b' "$2" >&4
i=0
until od -An -v -tx1 server-received | tr -d ' \n' | grep -q '0d0a0d0a'; do
  i=$((i+1)); [ "$i" -le 4 ]; sleep 1
done
printf '%b' "$3" | /bin/busybox tee server-sent >&3
i=0
until od -An -v -tx1 client-received | tr -d ' \n' | grep -q '0d0a0d0a'; do
  i=$((i+1)); [ "$i" -le 4 ]; sleep 1
done
if [ "$4" = duplex ]; then
  printf '%b' "$5" >&4
  printf '%b' "$6" | /bin/busybox tee -a server-sent >&3
  i=0
  until od -An -v -tx1 server-received | tr -d ' \n' | grep -q "$7" &&
      od -An -v -tx1 client-received | tr -d ' \n' | grep -q "$8"; do
    i=$((i+1)); [ "$i" -le 4 ]; sleep 1
  done
elif [ "$1" = ordinary-200 ]; then
  i=0
  until od -An -v -tx1 client-received | tr -d ' \n' | grep -q '6f7264696e6172792d626f64790d0a'; do
    i=$((i+1)); [ "$i" -le 4 ]; sleep 1
  done
fi
exit 0
"""


def _caddy_fixture_http(raw: bytes) -> tuple[bytes, list[tuple[bytes, bytes]], bytes]:
    """Read one bounded fixture message, preserving all repeated native headers."""
    if len(raw) > 8192 or b"\r\n\r\n" not in raw:
        raise ValueError("Caddy fixture missing or oversized HTTP header")
    head, body = raw.split(b"\r\n\r\n", 1)
    lines = head.split(b"\r\n")
    headers = []
    for line in lines[1:]:
        if b":" not in line or line[:1] in (b" ", b"\t"):
            raise ValueError("Caddy fixture malformed header")
        name, value = line.split(b":", 1)
        if re.fullmatch(rb"[A-Za-z0-9-]+", name) is None:
            raise ValueError("Caddy fixture malformed header name")
        headers.append((name.lower(), value.strip(b" \t")))
    return lines[0], headers, body


def _validate_caddy_upgrade_exchange(case: str, raw: bytes) -> dict[str, object]:
    cases = _caddy_upgrade_cases()
    if case not in cases:
        raise ValueError("Caddy fixture case differs")
    _, upstream_response, duplex = cases[case]
    lines = raw.decode("ascii").splitlines()
    files: dict[str, bytes] = {}
    roles: dict[str, tuple[int, int, int]] = {}
    expected_files = {
        "server-sent",
        "server-received",
        "client-received",
        "server-stderr",
        "client-stderr",
        "stop-server.stderr",
        "stop-client.stderr",
        "kill-server.stderr",
        "kill-client.stderr",
        "wait-server.stderr",
        "wait-client.stderr",
    }
    for line in lines[:-1]:
        terminal = re.fullmatch(
            r"TERMINAL role=(server|client) stop=([0-9]+) kill=([0-9]+) wait=([0-9]+)", line
        )
        channel = re.fullmatch(r"FILE name=([a-z.-]+) bytes=([0-9]+) hex=([0-9a-f]*)", line)
        if terminal:
            name = terminal[1]
            if name in roles:
                raise ValueError("Caddy fixture duplicate role")
            roles[name] = (int(terminal[2]), int(terminal[3]), int(terminal[4]))
        elif channel:
            name, size = channel[1], int(channel[2])
            data = bytes.fromhex(channel[3])
            if name in files or name not in expected_files or size != len(data) or size > 8192:
                raise ValueError("Caddy fixture channel binding differs")
            files[name] = data
        else:
            raise ValueError("Caddy fixture unrecognized native output")
    if (
        len(lines) != len(expected_files) + 3
        or lines[-1] != "RESULT primary=0 capture=0"
        or set(files) != expected_files
        or set(roles) != {"server", "client"}
    ):
        raise ValueError("Caddy fixture incomplete native terminal result")
    for name, result in roles.items():
        natural_exit = result[2] == 0 and all(code in (0, 1) for code in result[:2])
        if result != (0, 0, 137) and (duplex or not natural_exit):
            raise ValueError("Caddy fixture role did not terminate as expected")
        if result == (0, 0, 137):
            if (
                files["stop-" + name + ".stderr"]
                or files["kill-" + name + ".stderr"]
                or files["wait-" + name + ".stderr"] != b"Killed\n"
            ):
                raise ValueError("Caddy fixture controlled termination diagnostics differ")
        elif files["wait-" + name + ".stderr"]:
            raise ValueError("Caddy fixture natural termination diagnostic")
    if files["server-stderr"] or files["client-stderr"]:
        raise ValueError("Caddy fixture socket diagnostic")
    if duplex:
        upstream_response += _caddy_websocket_frame(b"PP2494-server", masked=False)
    if files["server-sent"] != upstream_response:
        raise ValueError("Caddy captured upstream response differs")
    request, request_headers, sent = _caddy_fixture_http(files["server-received"])
    status, headers, received = _caddy_fixture_http(files["client-received"])
    if request != b"GET /ws HTTP/1.1":
        raise ValueError("Caddy fixture did not traverse /ws reverse_proxy")

    def values(name: bytes) -> list[bytes]:
        return [value for key, value in headers if key == name]

    if duplex:
        if (
            status != b"HTTP/1.1 101 Switching Protocols"
            or values(b"upgrade") != [b"websocket"]
            or values(b"sec-websocket-accept") != [b"s3pPLMBiTxaQ9kYGzzhZRbK+xOo="]
            or sent != _caddy_websocket_frame(b"PP2494-client", masked=True)
            or received != _caddy_websocket_frame(b"PP2494-server", masked=False)
            or [v.lower() for k, v in request_headers if k == b"upgrade"] != [b"websocket"]
        ):
            raise ValueError("Caddy fixture valid 101 or real duplex frames differ")
        if values(b"connection") != [b"Upgrade"]:
            raise ValueError("Caddy canonical upgrade Connection differs")
    elif (
        status != b"HTTP/1.1 200 OK"
        or sent
        or received != b"ordinary-body\r\n"
        or values(b"content-length") != [b"15"]
        or values(b"keep-alive")
        or values(b"upgrade")
    ):
        raise ValueError("Caddy ordinary response differs")
    if values(b"x-end-to-end") != [b"first", b"second"] or values(b"alt-svc"):
        raise ValueError("Caddy ordinary response headers differ")
    return {
        "case": case,
        "duplex": duplex,
        "roles": roles,
        "native_stdout_sha256": hashlib.sha256(raw).hexdigest(),
        "request_sha256": hashlib.sha256(files["server-received"]).hexdigest(),
        "upstream_response_sha256": hashlib.sha256(files["server-sent"]).hexdigest(),
        "response_sha256": hashlib.sha256(files["client-received"]).hexdigest(),
    }


def _observe_caddy_upgrade_exchanges(name: str, directory: Path) -> list[dict[str, object]]:
    from scripts.ci.prometheus_source_image import Native

    if DOCKER_BINARY is None or not Path(DOCKER_BINARY).is_absolute() or _CADDY_REMAINING is None:
        raise ValueError("Caddy upgrade requires the existing bounded native runtime phase")
    workspace = directory / "upgrade-native"
    workspace.mkdir(mode=0o700)
    config = workspace / "docker-config"
    config.mkdir(mode=0o700)
    native = Native(workspace, time.monotonic() + _CADDY_REMAINING(float("inf")), 0)
    environment = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(workspace.resolve()),
        "DOCKER_CONFIG": str(config.resolve()),
        "LANG": "C.UTF-8",
    }
    results = []
    client_frame = _caddy_websocket_frame(b"PP2494-client", masked=True)
    server_frame = _caddy_websocket_frame(b"PP2494-server", masked=False)

    def octal(value: bytes) -> str:
        return "".join("\\0" + format(byte, "03o") for byte in value)

    primary_error: BaseException | None = None
    try:
        for case, (request, response, duplex) in _caddy_upgrade_cases().items():
            raw = native.run(
                [
                    DOCKER_BINARY,
                    "--config",
                    str(config.resolve()),
                    "exec",
                    name,
                    "/bin/busybox",
                    "sh",
                    "-c",
                    _CADDY_UPGRADE_GUEST,
                    "fixture",
                    case,
                    octal(request),
                    octal(response),
                    "duplex" if duplex else "ordinary",
                    octal(client_frame),
                    octal(server_frame),
                    client_frame.hex(),
                    server_frame.hex(),
                ],
                case,
                environment,
                cwd=directory.resolve(),
                maximum_seconds=35,
                output_bound=65536,
            )
            if (workspace / (case + ".stderr")).read_bytes():
                raise ValueError("Caddy upgrade guest emitted unexpected stderr")
            results.append(_validate_caddy_upgrade_exchange(case, raw))
    except BaseException as error:
        primary_error = error
    finally:
        try:
            with (workspace / "native-records.json").open("x", encoding="utf-8") as stream:
                json.dump(native.records, stream, indent=2)
        except BaseException as capture_error:
            if primary_error is None:
                primary_error = capture_error
            else:
                primary_error.add_note(
                    "Caddy upgrade record capture also failed: " + type(capture_error).__name__
                )
        try:
            config.rmdir()
        except BaseException as cleanup_error:
            if primary_error is None:
                primary_error = cleanup_error
            else:
                primary_error.add_note(
                    "Caddy upgrade config cleanup also failed: " + type(cleanup_error).__name__
                )
    if primary_error is not None:
        raise primary_error
    return results


def observe_caddy_ci_runtime(
    image: str,
    directory: Path,
    *,
    report_path: Path,
    strict_report: Path,
    binary_metadata: bytes,
    source_evidence: Path,
    binary_sha256: str,
    recipe: bytes,
    native_exit: int,
    expected_report_sha256: str,
    controls: dict[str, Any],
    control_directory: Path,
) -> tuple[dict[str, Any], dict[str, object]]:
    """Validate both static subjects and the candidate source before any serving operation."""
    with caddy_ci_phase("REPORT_BINDINGS"):
        decision = validate_caddy_ci_report(
            image,
            report_path,
            binary_metadata=binary_metadata,
            source_evidence=source_evidence,
            binary_sha256=binary_sha256,
            recipe=recipe,
            native_exit=native_exit,
            expected_report_sha256=expected_report_sha256,
        )
        validate_caddy_policy_projection(image, report_path, strict_report)
        if controls.get("failure") is not None or controls.get("container_cleanup") is not True:
            raise ValueError("Caddy current native control execution incomplete")
        decision["controls"] = validate_caddy_control_reports(
            json.loads(report_path.read_bytes()),
            controls,
            control_directory,
            candidate_binary_sha256=binary_sha256,
        )
    directory.mkdir(mode=0o700)
    with caddy_ci_phase("RUNTIME"):
        loaded = _observe_validated_caddy_runtime(decision, directory)
        upgrade = directory / "upgrade"
        upgrade.mkdir(mode=0o700)
        loaded["normal_upgrade"] = _observe_validated_caddy_runtime(decision, upgrade, upgrade=True)
    return decision, loaded


def _observe_validated_caddy_runtime(
    decision: dict[str, Any], directory: Path, *, upgrade: bool = False
) -> dict[str, object]:
    """Observe only the candidate from the source and six-report decisions."""
    global _CADDY_REMAINING
    source = decision["source"]
    subjects = decision["controls"]["subjects"]
    candidate = subjects["candidate"]
    image = decision["image"]
    if (
        decision["decision"] != "source_CVE116587_correction_with_unsuppressed_scan"
        or decision["controls"]["native_controls"] != "observed_exact_current_epoch"
        or source["compiled_module_versions"].get(CADDY_MODULE) != "v2.11.9"
        or not re.fullmatch(r"[0-9a-f]{64}", source["binary_sha256"])
        or not re.fullmatch(r"sha256:[0-9a-f]{64}", image)
        or candidate["image"] != image
        or candidate["version"] != "v2.11.9"
        or candidate["binary_sha256"] != source["binary_sha256"]
        or subjects["official"]["image"] == image
        or subjects["official"]["version"] != "v2.11.4"
        or type(upgrade) is not bool
    ):
        raise ValueError("Caddy runtime requires the source-qualified patched candidate")
    selected_config = CADDY_UPGRADE_CONFIG if upgrade else CADDY_D_CONFIG
    config = directory / "loaded-ci-config.json"
    with config.open("xb") as stream:
        stream.write(selected_config)
    config.chmod(0o444)
    name = "pulseplate-caddy-D-" + uuid.uuid4().hex
    arguments = [
        "create",
        "--pull",
        "never",
        "--name",
        name,
        "--label",
        "pulseplate.caddy-D=" + name,
        "--network",
        "none",
        "--read-only",
        "--user",
        "65532:65532",
        "--cap-drop",
        "ALL",
        "--cap-add",
        "NET_BIND_SERVICE",
        "--security-opt",
        "no-new-privileges",
        "--cpus",
        "1",
        "--memory",
        "256m",
        "--pids-limit",
        "64",
        "--tmpfs",
        "/run/pulseplate-caddy-tmp:size=8m,uid=65532,gid=65532,mode=0700",
        "--tmpfs",
        "/data:size=8m,uid=65532,gid=65532,mode=0700",
        "--tmpfs",
        "/config:size=8m,uid=65532,gid=65532,mode=0700",
        "--mount",
        f"type=bind,source={config.resolve()},target=/ci.json,readonly",
        "--env",
        "HOME=/run/pulseplate-caddy-tmp",
        "--env",
        "TMPDIR=/run/pulseplate-caddy-tmp",
        "--entrypoint",
        "/usr/bin/caddy",
        image,
        "run",
        "--config",
        "/ci.json",
    ]
    created = False
    diagnostic_errors: list[tuple[str, Exception]] = []
    primary_error: BaseException | None = None
    evidence: dict[str, object] = {"image_config_id": image, "argv": arguments}
    phase = "create"
    observed_channels: tuple[tuple[str, str], ...] = ()
    outer_remaining = _CADDY_REMAINING
    if outer_remaining is not None:
        work_deadline = (
            time.monotonic() + outer_remaining(float("inf")) - 2 * DOCKER_TIMEOUT_SECONDS
        )

        def work_remaining(cap: float) -> float:
            value = min(cap, work_deadline - time.monotonic())
            if value <= 0:
                raise ValueError("Caddy runtime work exhausted reserved cleanup budget")
            return value

        _CADDY_REMAINING = work_remaining
    try:
        _run_docker(arguments)
        created = True
        # Keep the closed synthetic input gate; do not model all environment
        # transformations performed inside the serving process.
        phase = "pre-start-inspect"
        inspection = _run_docker(["inspect", name])
        observed_channels = (("inspect.stdout", inspection.stdout),)
        prepared = json.loads(inspection.stdout)[0]
        prepared_config = prepared["Config"]
        if (
            re.fullmatch(r"[0-9a-f]{64}", prepared["Id"]) is None
            or prepared["Image"] != image
            or prepared["Path"] != "/usr/bin/caddy"
            or prepared["Args"] != ["run", "--config", "/ci.json"]
            or prepared["State"]["Status"] != "created"
            or prepared["State"]["Running"]
            or prepared["RestartCount"] != 0
            or prepared_config["Labels"].get("pulseplate.caddy-D") != name
            or prepared_config["Tty"] is not False
            or prepared_config["WorkingDir"] != "/srv"
            or prepared_config["Hostname"] != prepared["Id"][:12]
            or not _is_caddy_synthetic_environment(prepared_config.get("Env"))
        ):
            raise ValueError("Caddy pre-start synthetic environment binding differs")
        phase, observed_channels = "pre-start-binary", ()
        container_id = prepared["Id"]
        with tempfile.TemporaryDirectory(dir=directory) as scratch:
            binary = Path(scratch) / "caddy"
            _run_docker(["cp", container_id + ":/usr/bin/caddy", str(binary)])
            if (
                binary.is_symlink()
                or not binary.is_file()
                or not 0 < binary.stat().st_size <= 256 * 1024 * 1024
            ):
                raise ValueError("Caddy pre-start binary is not a bounded regular file")
            with binary.open("rb") as binary_stream:
                if (
                    hashlib.file_digest(binary_stream, "sha256").hexdigest()
                    != source["binary_sha256"]
                ):
                    raise ValueError("Caddy pre-start binary differs from qualified source")
        phase, observed_channels = "start", ()
        _run_docker(["start", container_id])
        # The same request proves readiness and only the two required getenv values.
        # Literal placeholders stay in CADDY_D_CONFIG; expected values stay here.
        expected_response = (
            "pulseplate-caddy-D\n"
            "HOME=/run/pulseplate-caddy-tmp\n"
            "TMPDIR=/run/pulseplate-caddy-tmp\n"
        )
        phase, observed_channels = "readiness-private-environment", ()
        probe = _run_docker(
            [
                "exec",
                container_id,
                "/bin/busybox",
                "sh",
                "-c",
                "for i in 1 2 3 4 5; do "
                "wget -q -T 1 -O - http://127.0.0.1:18080/ && exit 0; "
                "sleep 1; done; exit 1",
            ],
            preserve_newlines=True,
        )
        observed_channels = (("response.stdout", probe.stdout), ("response.stderr", probe.stderr))
        if probe.stdout != expected_response:
            raise ValueError("Caddy loaded configuration/private environment response differs")
        phase, observed_channels = "config-readback", ()
        config_result = _run_docker(
            ["exec", container_id, "/bin/busybox", "cat", "/ci.json"], preserve_newlines=True
        )
        loaded = config_result.stdout.encode()
        observed_channels = (("config.stdout", config_result.stdout),)
        phase = "process-command"
        command = _run_docker(
            ["exec", container_id, "/bin/busybox", "cat", "/proc/1/cmdline"], preserve_newlines=True
        ).stdout
        observed_channels += (("command.stdout", command),)
        if (
            loaded != selected_config
            or command != "/usr/bin/caddy\x00run\x00--config\x00/ci.json\x00"
        ):
            mismatch = ValueError("Caddy actual process/config binding differs")
            mismatch.add_note(
                "Caddy config_equal="
                + str(loaded == CADDY_D_CONFIG)
                + " command_equal="
                + str(command == "/usr/bin/caddy\x00run\x00--config\x00/ci.json\x00")
            )
            raise mismatch
        if upgrade:
            phase, observed_channels = "normal-upgrade", ()
            evidence["upgrade_exchanges"] = _observe_caddy_upgrade_exchanges(
                container_id, directory
            )
        sockets = {}
        for kind in ("tcp", "tcp6", "udp", "udp6"):
            phase, observed_channels = "sockets-" + kind, ()
            raw = _run_docker(
                ["exec", container_id, "/bin/busybox", "cat", "/proc/net/" + kind]
            ).stdout
            observed_channels = (("sockets.stdout", raw),)
            rows = [line.split() for line in raw.splitlines()[1:] if line.strip()]
            if any(len(row) < 4 for row in rows):
                raise ValueError("Caddy native socket inventory malformed")
            sockets[kind] = raw
            listening = [row[1] for row in rows if kind.startswith("udp") or row[3] == "0A"]
            if listening != (["0100007F:46A0"] if kind == "tcp" else []):
                raise ValueError("Caddy native listener/admin boundary differs")
        phase, observed_channels = "runtime-inspect", ()
        inspection = _run_docker(["inspect", container_id])
        observed_channels = (("inspect.stdout", inspection.stdout),)
        inspected = json.loads(inspection.stdout)[0]
        if not _is_caddy_synthetic_environment(inspected["Config"].get("Env")):
            raise ValueError("Caddy synthetic environment changed after startup")
        for channel, output in (("stdout", inspection.stdout), ("stderr", inspection.stderr)):
            try:
                with (directory / ("container-inspect." + channel)).open(
                    "x", encoding="utf-8"
                ) as inspect_stream:
                    inspect_stream.write(output)
            except Exception as capture_error:
                diagnostic_errors.append(("container-inspect." + channel, capture_error))
        host, native_config, state = (
            inspected["HostConfig"],
            inspected["Config"],
            inspected["State"],
        )
        phase = "isolation-state"
        if (
            inspected["Image"] != image
            or inspected["Id"] != prepared["Id"]
            or native_config["Tty"] is not False
            or type(state.get("Pid")) is not int
            or state["Pid"] <= 0
            or not isinstance(state.get("StartedAt"), str)
            or not state["StartedAt"]
            or state["StartedAt"].startswith("0001-")
            or not state["Running"]
            or state["Restarting"]
            or state["OOMKilled"]
            or inspected["RestartCount"] != 0
            or host["NetworkMode"] != "none"
            or not host["ReadonlyRootfs"]
            or host["PortBindings"]
            or host["Privileged"]
            or host["CapAdd"] != ["CAP_NET_BIND_SERVICE"]
            or host["CapDrop"] != ["ALL"]
            or native_config["User"] != "65532:65532"
            or native_config["Labels"].get("pulseplate.caddy-D") != name
        ):
            raise ValueError("Caddy native isolation/state differs")
        phase = "private-tmpfs"
        # Docker's legacy --tmpfs entries live in HostConfig.Tmpfs, not Mounts.
        if host.get("Tmpfs") != {
            "/run/pulseplate-caddy-tmp": "size=8m,uid=65532,gid=65532,mode=0700",
            "/data": "size=8m,uid=65532,gid=65532,mode=0700",
            "/config": "size=8m,uid=65532,gid=65532,mode=0700",
        }:
            raise ValueError("Caddy native tmpfs configuration differs")
        phase = "configuration-mount"
        mounts = inspected["Mounts"]
        if (
            not isinstance(mounts, list)
            or len(mounts) != 1
            or not isinstance(mounts[0], dict)
            or mounts[0].get("Type") != "bind"
            or mounts[0].get("Destination") != "/ci.json"
            or mounts[0].get("Source") != str(config.resolve())
            or mounts[0].get("RW") is not False
        ):
            raise ValueError("Caddy immutable configuration mount differs")
        phase = "configured-private-environment"
        private_environment = ["HOME=/run/pulseplate-caddy-tmp", "TMPDIR=/run/pulseplate-caddy-tmp"]
        configured_environment = native_config.get("Env")
        if (
            not isinstance(configured_environment, list)
            or not all(isinstance(value, str) for value in configured_environment)
            or sorted(
                value
                for value in configured_environment
                if value.split("=", 1)[0] in ("HOME", "TMPDIR")
            )
            != private_environment
        ):
            raise ValueError("Caddy private temporary environment differs")
        phase, observed_channels = "native-log-bounds", ()
        logs = _run_docker(["logs", container_id], preserve_newlines=True)
        observed_channels = (("logs.stdout", logs.stdout), ("logs.stderr", logs.stderr))
        if len(logs.stdout.encode("utf-8")) > 65536 or len(logs.stderr.encode("utf-8")) > 65536:
            raise ValueError("Caddy native log output exceeds retained bound")
        # Logs are opaque diagnostic channels, never process-environment truth.
        # Retain digests only; no unknown stdout or stderr values are uploaded.
        phase, observed_channels = "private-directory", ()
        private_directory = _run_docker(
            [
                "exec",
                container_id,
                "/bin/busybox",
                "stat",
                "-c",
                "%u:%g:%a:%F",
                "/run/pulseplate-caddy-tmp",
            ],
            preserve_newlines=True,
        ).stdout
        observed_channels = (("stat.stdout", private_directory),)
        if private_directory != "65532:65532:700:directory\n":
            raise ValueError("Caddy private temporary directory owner/mode differs")
        evidence.update(
            config_sha256=hashlib.sha256(loaded).hexdigest(),
            response=probe.stdout,
            process_command=command,
            sockets=sockets,
            inspected=inspected,
            startup_stdout_sha256=hashlib.sha256(logs.stdout.encode("utf-8")).hexdigest(),
            startup_stderr_sha256=hashlib.sha256(logs.stderr.encode("utf-8")).hexdigest(),
            private_temporary_environment=private_environment,
            private_temporary_directory=private_directory,
        )
    except BaseException as operation_error:
        operation_error.add_note("Caddy runtime phase: " + phase)
        for channel, output in observed_channels:
            diagnostic_bytes = output.encode("utf-8")
            operation_error.add_note(
                "Caddy "
                + channel
                + " utf8_bytes="
                + str(len(diagnostic_bytes))
                + " sha256="
                + hashlib.sha256(diagnostic_bytes).hexdigest()
            )
        primary_error = operation_error
        raise
    finally:
        _CADDY_REMAINING = outer_remaining
        try:
            if created:
                inspection = _run_docker(["inspect", name])
                current = json.loads(inspection.stdout)[0]
                if _is_caddy_synthetic_environment(current["Config"].get("Env")):
                    for channel, output in (
                        ("stdout", inspection.stdout),
                        ("stderr", inspection.stderr),
                    ):
                        try:
                            with (directory / ("cleanup-inspect." + channel)).open(
                                "x", encoding="utf-8"
                            ) as cleanup_stream:
                                cleanup_stream.write(output)
                        except Exception as capture_error:
                            diagnostic_errors.append(("cleanup-inspect." + channel, capture_error))
                else:
                    diagnostic_errors.append(
                        ("cleanup-inspect", ValueError("Caddy synthetic inspection not retained"))
                    )
                if current["Config"]["Labels"].get("pulseplate.caddy-D") != name:
                    raise ValueError("Caddy cleanup ownership differs")
                if primary_error is None:
                    try:
                        final_state = current["State"]
                        if (
                            current["Id"] != prepared["Id"]
                            or current["Image"] != image
                            or current["Path"] != "/usr/bin/caddy"
                            or current["Args"] != ["run", "--config", "/ci.json"]
                            or current["Config"]["Tty"] is not False
                            or final_state["Pid"] != state["Pid"]
                            or final_state["StartedAt"] != state["StartedAt"]
                            or current["RestartCount"] != 0
                            or not final_state["Running"]
                            or final_state["Restarting"]
                            or final_state["OOMKilled"]
                        ):
                            primary_error = ValueError("Caddy final process identity differs")
                            primary_error.add_note("Caddy runtime phase: final-identity")
                    except Exception as identity_error:
                        identity_error.add_note("Caddy runtime phase: final-identity")
                        primary_error = identity_error
                _run_docker(["rm", "--force", name])
        except BaseException as cleanup_error:
            cleanup_error.add_note("Caddy runtime phase: cleanup")
            if primary_error is None:
                primary_error = cleanup_error
            else:
                primary_error.add_note("Caddy cleanup also failed: " + type(cleanup_error).__name__)
        if diagnostic_errors:
            if primary_error is None:
                primary_error = diagnostic_errors[0][1]
            for filename, recorded_error in diagnostic_errors:
                primary_error.add_note(
                    "Caddy diagnostic write failed ("
                    + filename
                    + "): "
                    + type(recorded_error).__name__
                )
        if primary_error is not None:
            raise primary_error
    return evidence


CADDY_API_WORKER = r"""
import hashlib
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import stat
import sys
from urllib.request import Request

root = Path(sys.argv[1])
expected = sys.argv[2]
endpoint = sys.argv[3]
cache = Path(sys.pycache_prefix)
if not root.is_absolute() or root.resolve(strict=True) != root or cache.is_symlink() or not cache.is_dir() or any(cache.iterdir()):
    raise ValueError("Caddy API fixed source/cache root differs")
for relative in ("scripts", "scripts/ci"):
    directory = root / relative
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("Caddy API namespace directory differs")
for relative in ("scripts.py", "scripts.pyc", "scripts/__init__.py", "scripts/__init__.pyc", "scripts/ci.py", "scripts/ci.pyc", "scripts/ci/__init__.py", "scripts/ci/__init__.pyc", "scripts/ci/prometheus_source_image.pyc"):
    path = root / relative
    if path.exists() or path.is_symlink():
        raise ValueError("Caddy API namespace shadow or bytecode")
for relative in ("__pycache__", "scripts/__pycache__", "scripts/ci/__pycache__"):
    directory = root / relative
    if directory.is_symlink() or (directory.exists() and (not directory.is_dir() or any(directory.glob("*.pyc")))):
        raise ValueError("Caddy API project bytecode is not a source input")
source = root / "scripts/ci/prometheus_source_image.py"
if source.is_symlink() or not stat.S_ISREG(source.stat().st_mode) or hashlib.sha256(source.read_bytes()).hexdigest() != expected:
    raise ValueError("Caddy API helper source drift")
# Standard-library roots remain ahead of this one explicit project root.
# This is a fixed standalone child import, not a generic module loader.
sys.path.append(str(root))
for name, relative in (("scripts", "scripts"), ("scripts.ci", "scripts/ci")):
    spec = importlib.util.find_spec(name)
    if spec is None or spec.loader is not None or spec.origin is not None or list(spec.submodule_search_locations or ()) != [str(root / relative)]:
        raise ValueError("Caddy API namespace resolver differs")
spec = importlib.util.find_spec("scripts.ci.prometheus_source_image")
if spec is None or spec.origin != str(source) or type(spec.loader) is not importlib.machinery.SourceFileLoader or not spec.cached or not Path(spec.cached).is_relative_to(cache) or Path(spec.cached).exists():
    raise ValueError("Caddy API canonical source resolver differs")
from scripts.ci.prometheus_source_image import opener
import scripts.ci.prometheus_source_image as owner
if owner.__file__ != str(source) or hashlib.sha256(source.read_bytes()).hexdigest() != expected:
    raise ValueError("Caddy API imported source drift")
url = "https://api.github.com/repos/Katsiarynakavaleuskaya/PulsePlate" + endpoint
request = Request(url, headers={"Authorization": "Bearer " + os.environ["GH_TOKEN"],
    "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
def fetch(seconds: float) -> bytes:
    with opener().open(request, timeout=seconds) as response:
        if len(sys.argv) != 5 and response.status != 200:
            raise HTTPError(url, response.status, "unexpected artifact metadata status", response.headers, None)
        if response.geturl() != url:
            raise ValueError("Caddy API redirect")
        raw = response.read(8388609)
    if len(raw) > 8388608:
        raise ValueError("Caddy API response bound")
    return raw

if len(sys.argv) == 5:
    sys.stdout.buffer.write(fetch(float(sys.argv[4])))
else:
    import re
    import ssl
    import time
    from email.utils import parsedate_to_datetime
    from urllib.error import HTTPError, URLError

    ident, deadline = sys.argv[5], float(sys.argv[6])
    if not re.fullmatch(r"[1-9][0-9]{0,18}", ident) or endpoint != "/actions/artifacts/" + ident:
        raise ValueError("Caddy fresh artifact ID differs")
    # Only this successful upload's numeric metadata GET may wait for visibility.
    attempts, reason = 0, "deadline"
    for attempt in range(1, 4):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        attempts = attempt
        delay = float(attempt)
        try:
            raw = fetch(min(float(sys.argv[4]), remaining / (4 - attempt)))
        except HTTPError as error:
            with error:
                if error.geturl() != url:
                    reason = "redirect"
                    break
                status = error.code
                delays = error.headers.get_all("Retry-After", []) if error.headers is not None else []
            reason = "http_" + str(status)
            if status not in (404, 429, 500, 502, 503, 504) or len(delays) > 1:
                break
            if delays:
                retry_after = delays[0]
                try:
                    if re.fullmatch(r"[0-9]{1,9}", retry_after):
                        requested = float(retry_after)
                    else:
                        when = parsedate_to_datetime(retry_after)
                        if when.tzinfo is None:
                            break
                        requested = when.timestamp() - time.time()
                    delay = max(delay, requested)
                except (ValueError, TypeError, OverflowError, OSError):
                    break
        except (URLError, TimeoutError, ConnectionResetError, ssl.SSLError) as error:
            cause = error.reason if isinstance(error, URLError) else error
            if isinstance(cause, TimeoutError):
                reason = "timeout"
            elif isinstance(cause, ConnectionResetError):
                reason = "reset"
            else:
                reason = "tls" if isinstance(cause, ssl.SSLError) else "transport"
                break
        else:
            # Distinct framing keeps an HTTP response body from impersonating a transport error.
            sys.stdout.buffer.write(b"=" + raw)
            sys.exit(0)
        if attempt == 3 or delay >= deadline - time.monotonic():
            break
        time.sleep(delay)
    sys.stdout.buffer.write(f"!{attempts}:{reason}".encode("ascii"))
"""


def _caddy_api_source(root: Path, expected: str) -> None:
    source = root / "scripts/ci/prometheus_source_image.py"
    if (
        not root.is_absolute()
        or source.resolve(strict=True) != source
        or not source.is_file()
        or re.fullmatch(r"[0-9a-f]{64}", expected) is None
        or hashlib.sha256(source.read_bytes()).hexdigest() != expected
    ):
        raise ValueError("Caddy API source differs")


def _caddy_api_failure(
    stage: str,
    ordinal: int,
    endpoint_class: str,
    started: float,
    error: BaseException,
    evidence: Path,
    sequence: int,
    argv: list[str] | None,
    native_error: type[Exception] | None,
    fresh_failure: tuple[int, str] | None = None,
) -> ValueError:
    """Only project closed fields; raw native evidence remains private."""
    is_native = native_error is not None and isinstance(error, native_error)
    native_exit = None
    category = "failure"
    if fresh_failure is not None:
        native_exit = 0  # The worker returned its closed HTTP outcome to the failing caller.
        category = "fresh_artifact_" + fresh_failure[1]
    elif isinstance(error, (TimeoutError, subprocess.TimeoutExpired)) or (
        is_native and error.args == ("qualification_deadline",)
    ):
        category = "deadline"
    elif is_native and error.args == ("GitHub_native_failed",):
        category = "native_failure"
        try:
            receipt = evidence / f"GitHub-{sequence}.json"
            if argv is not None and receipt.resolve(strict=True) == receipt and receipt.is_file():
                with receipt.open("rb") as stream:
                    raw = stream.read(32769)
                if len(raw) <= 32768:
                    record = json.loads(raw)
                    code = record["exit"]
                    if (
                        set(record)
                        == {"argv", "exit", "stdout_bytes", "stdout_sha256", "stderr_sha256"}
                        and record["argv"] == argv
                        and type(record["stdout_bytes"]) is int
                        and 0 <= record["stdout_bytes"] <= 8388608
                        and all(
                            isinstance(record[key], str)
                            and re.fullmatch(r"[0-9a-f]{64}", record[key])
                            for key in ("stdout_sha256", "stderr_sha256")
                        )
                        and type(code) is int
                        and -255 <= code <= 255
                        and code != 0
                    ):
                        native_exit = code
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            native_exit = None
    summary = json.dumps(
        {
            "stage": stage,
            **({"request_attempts": fresh_failure[0]} if fresh_failure is not None else {}),
            "ordinal": ordinal if 0 <= ordinal <= 9999999 else None,
            "endpoint_class": endpoint_class,
            "category": category,
            "native_exit": native_exit,
            "elapsed_ms": int(max(0, time.monotonic() - started) * 1000),
        },
        sort_keys=True,
    )
    # The log also covers metadata-only jobs whose artifact upload is gated off.
    try:
        print("Caddy API failure " + summary, file=sys.stderr, flush=True)
    except (OSError, ValueError):
        pass
    try:
        runner = Path(os.environ["RUNNER_TEMP"])
        directory = runner / "caddy-contract"
        if (
            runner.is_absolute()
            and runner.resolve(strict=True) == runner
            and not directory.is_symlink()
        ):
            directory.mkdir(mode=0o700, exist_ok=True)
            with (directory / f"api-{stage}-failure.json").open("x", encoding="utf-8") as stream:
                stream.write(summary + "\n")
    except (OSError, ValueError, KeyError):
        pass
    return ValueError("Caddy API failure " + summary)


@contextmanager
def caddy_ci_reader(
    root: Path,
    directory: Path,
    remaining: Callable[[float], float],
    expected: str,
    *,
    fresh_upload_id: str | None = None,
) -> Iterator[Callable[[str], Any]]:
    """One mandatory authenticated owner per admission. Every GET still uses a fresh worker."""
    started = time.monotonic()
    evidence = directory / "evidence"
    native_error: type[Exception] | None = None
    auth_argv = None
    try:
        _caddy_api_source(root, expected)
        from scripts.ci.prometheus_source_image import (
            GitHubRead,
            QualificationError,
            reject_constant,
            unique_object,
        )

        native_error = QualificationError

        call_cap = int(os.environ["CADDY_API_CALL_SECONDS"])
        cleanup = int(os.environ["CADDY_API_CLEANUP_SECONDS"])
        if not 0 < cleanup <= 10 or not cleanup < call_cap <= 30:
            raise ValueError("Caddy API invalid call budget")
        phase_work_end = started + remaining(float("inf")) - cleanup

        def work_end() -> float:
            now = time.monotonic()
            limit = min(phase_work_end, now + min(call_cap, remaining(float("inf"))) - cleanup)
            if limit <= now:
                raise TimeoutError("Caddy API work slot expired")
            return limit

        first_deadline = min(started + call_cap - cleanup, work_end())
        directory.mkdir(mode=0o700)
        evidence.mkdir(mode=0o700)
        gh = shutil.which("gh")
        if gh is not None:
            auth_argv = [gh, "auth", "status", "--hostname", "github.com"]
        reader = GitHubRead(directory / "private", evidence, first_deadline, cleanup)
    except Exception as exc:
        raise _caddy_api_failure(
            "auth", 0, "none", started, exc, evidence, 1, auth_argv, native_error
        ) from None

    ordinal = 0
    usable = True
    pending_cache: Path | None = None

    def get(endpoint: str) -> Any:
        nonlocal ordinal, usable, pending_cache
        if not usable or reader.cleanup_deadline is not None or reader.process is not None:
            raise ValueError("Caddy API reader unavailable")
        usable = False
        ordinal += 1
        stage = "get"
        family = endpoint.split("/", 2)[1] if endpoint.startswith("/") else ""
        family = family if family in {"actions", "pulls", "git", "commits"} else "other"
        argv = None
        cache = directory / f"pycache-{ordinal}"
        fresh_failure = None
        try:
            if fresh_upload_id is not None and (
                ordinal != 1
                or re.fullmatch(_REPAIR_ID, fresh_upload_id) is None
                or endpoint != "/actions/artifacts/" + fresh_upload_id
            ):
                raise ValueError("Caddy fresh uploaded artifact operation differs")
            if ordinal > 1:
                reader.deadline = work_end()
            _caddy_api_source(root, expected)
            if re.fullmatch(r"/actions/artifacts/[1-9][0-9]{0,18}/zip", endpoint):
                # A retained image archive uses the declared download budget, within this same admission clock.
                cap = int(os.environ["CADDY_REUSE_DOWNLOAD_SECONDS"])
                if not 0 < cap <= 300:
                    raise ValueError("Caddy artifact download budget")
                reader.deadline = min(
                    phase_work_end, time.monotonic() + min(cap, remaining(float("inf"))) - cleanup
                )
                raw_archive = reader.raw(
                    "/repos/" + CADDY_REPOSITORY + endpoint, maximum=_REPAIR_ARCHIVE_MAX
                )
                usable = True
                return raw_archive
            cache.mkdir(mode=0o700)
            pending_cache = cache
            seconds = reader.deadline - time.monotonic()
            if seconds <= 0:
                raise TimeoutError("Caddy API work slot expired")
            argv = [
                sys.executable,
                "-E",
                "-S",
                "-B",
                "-X",
                "pycache_prefix=" + str(cache),
                "-c",
                CADDY_API_WORKER,
                str(root),
                expected,
                endpoint,
                str(seconds),
            ]
            if fresh_upload_id is not None:
                argv.extend([fresh_upload_id, str(reader.deadline)])
            raw = reader._capture(argv, 8388608 + int(fresh_upload_id is not None))
            if fresh_upload_id is not None:
                rejected = re.fullmatch(
                    rb"!([0-3]):(http_[1-5][0-9]{2}|timeout|reset|tls|transport|redirect|deadline)",
                    raw,
                )
                if rejected:
                    fresh_failure = (int(rejected[1]), rejected[2].decode("ascii"))
                    raise ValueError("Caddy fresh artifact HTTP request failed")
                if not raw.startswith(b"="):
                    raise ValueError("Caddy fresh artifact worker output differs")
                raw = raw[1:]
            stage = "decode"
            result = json.loads(
                raw.decode("utf-8"), object_pairs_hook=unique_object, parse_constant=reject_constant
            )
            if time.monotonic() >= reader.deadline:
                raise TimeoutError("Caddy API decode deadline expired")
            stage = "cleanup"
            cache.rmdir()
            pending_cache = None
            usable = True
            return result
        except Exception as exc:
            failure = _caddy_api_failure(
                stage,
                ordinal,
                family,
                started,
                exc,
                evidence,
                ordinal + 1,
                argv,
                native_error,
                fresh_failure,
            )
            raise failure from None

    primary: BaseException | None = None
    try:
        yield get
        if not usable:
            raise ValueError("Caddy API failed reader")
    except BaseException as error:
        primary = error
        raise
    finally:
        usable = False
        try:
            if primary is None and reader.process is None and reader.cleanup_deadline is None:
                reader.deadline = phase_work_end
            reader.close()
            if pending_cache is not None and reader.process is None:
                pending_cache.rmdir()
        except Exception as exc:
            close_error = _caddy_api_failure(
                "cleanup", ordinal, "none", started, exc, evidence, 0, None, native_error
            )
            if primary is None:
                raise close_error from None
            primary.add_note(str(close_error))


def require_caddy_build_window(state: dict[str, Any]) -> None:
    """Prove remaining time through a usable upload before the irreversible build charge."""
    from scripts.ci.prometheus_source_image import require

    receipt = state.get("publisher_repair")
    if not receipt:
        return
    budget = state["budget"]
    expiry = _publisher_time(receipt["started"]) + _REPAIR_WINDOW
    require(expiry == _publisher_time(receipt["expires"]), "publisher_repair_absolute_expiry")
    source_horizon = _publisher_time(receipt["source_horizon"])
    horizon = min(expiry, source_horizon)
    now = datetime.now(timezone.utc)
    # Setup and compiler/metadata preparation have completed. The remaining named phases
    # include the late source checks, controls, actual ZIP, upload and configured safety reserve.
    phases = (
        "ADMISSION",
        "PROCESSING",
        "BUILD",
        "CAPTURE",
        "RUNTIME_CONFIG",
        "OFFICIAL_PULL",
        "SOURCE16",
        "FINAL_SUBJECT",
        "SCANNER_BOOTSTRAP",
        "RUNTIME",
        "FIXTURE",
        "SCANS",
        "REPORT_BINDINGS",
        "CONVERSION",
        "CONTROL_CLEANUP",
        "RETENTION",
        "COMPILER_UPLOAD",
        "UPLOAD",
        "SAFETY",
    )
    left = sum(int(os.environ["CADDY_PHASE_" + name]) - budget["charged"][name] for name in phases)
    job_left = budget["started"] + budget["seconds"] - time.monotonic()
    require(
        left > 0
        and left <= job_left
        and now + timedelta(microseconds=math.ceil(left * 1000000)) < horizon,
        "publisher_repair_build_usable_window",
    )
    # upload-artifact clamps the requested retention to this run's repository maximum.
    retention = [
        os.environ.get(name, "")
        for name in ("CADDY_REPAIR_RETENTION_DAYS", "GITHUB_RETENTION_DAYS")
    ]
    require(
        all(re.fullmatch(r"[1-9][0-9]*", value) for value in retention),
        "publisher_repair_retention_days",
    )
    days, partial_day = divmod(source_horizon - now, timedelta(days=1))
    require(
        min(map(int, retention)) >= days + bool(partial_day), "publisher_repair_retention_horizon"
    )


def caddy_ci_charge_action(phase: str, seconds: int | None = None, *, reserve: int = 0) -> int:
    """Debit one existing action ceiling before its independently timed invocation."""
    # A joint repair upload also leaves one verification-length scheduler handoff
    # on the global job clock. Only the uploader is debited from the phase.
    handoff = reserve if phase == "UPLOAD" else 0
    with caddy_ci_phase(phase, handoff=handoff) as remaining:
        available = remaining(float("inf"))
        state_path = Path(os.environ["RUNNER_TEMP"]) / "caddy-admission/admission.json"
        state = json.loads(state_path.read_bytes())
        if phase == "BUILD" and state.get("mode") == "build":
            require_caddy_build_window(state)
        cap = int(os.environ["CADDY_PHASE_" + phase]) if seconds is None else seconds
        if (
            type(cap) is not int
            or cap <= 0
            or type(reserve) is not int
            or reserve < 0
            or available < cap + reserve - 0.05
        ):
            raise ValueError("Caddy complete action ceiling is unavailable: " + phase)
        state["budget"]["action_deadlines"][phase] = time.monotonic() + available
        state["budget"]["charged"][phase] += cap
        state_path.write_text(json.dumps(state, sort_keys=True))
        return cap


@contextmanager
def caddy_ci_phase(phase: str, *, handoff: int = 0) -> Iterator[Callable[[float], float]]:
    """Charge a finite Caddy phase against the same runner clock and existing state."""
    global _CADDY_REMAINING
    state_path = Path(os.environ["RUNNER_TEMP"]) / "caddy-admission/admission.json"
    if state_path.is_symlink() or not state_path.is_file():
        raise ValueError("Caddy budget state unavailable")
    state = json.loads(state_path.read_bytes())
    budget = state["budget"]
    if budget["boot_id"] != Path("/proc/sys/kernel/random/boot_id").read_text().strip():
        raise ValueError("Caddy monotonic clock host differs")
    caps = {
        key.removeprefix("CADDY_PHASE_"): int(value)
        for key, value in os.environ.items()
        if key.startswith("CADDY_PHASE_")
    }
    if (
        phase not in caps
        or any(value <= 0 for value in caps.values())
        or type(handoff) is not int
        or not 0 <= handoff <= caps.get("SAFETY", 0)
        or set(budget["charged"]) != set(caps)
        or budget["seconds"] != sum(caps.values())
        or type(budget["started"]) not in (int, float)
        or not math.isfinite(budget["started"])
        or any(
            type(value) not in (int, float)
            or not math.isfinite(value)
            or not 0 <= value <= caps[name]
            for name, value in budget["charged"].items()
        )
    ):
        raise ValueError("Caddy phase inventory differs")
    global_seconds = sum(caps.values())
    if state.get("mode") == "reuse":
        caps["BUILD"] = int(os.environ["CADDY_REUSE_TIMEOUT_SECONDS"])
    started = time.monotonic()
    if started < float(budget["started"]) or any(
        float(budget["charged"][name]) > cap for name, cap in caps.items()
    ):
        raise ValueError("Caddy future clock or mode phase charge differs")
    spent = float(budget["charged"][phase])
    if type(spent) not in (float, int) or not 0 <= spent <= caps[phase]:
        raise ValueError("Caddy phase charge differs")
    reserve = sum(
        caps[name] - float(budget["charged"][name])
        for name in caps
        if name not in (phase, "SAFETY")
    )
    deadline = min(
        started + caps[phase] - spent,
        float(budget["started"]) + global_seconds - reserve - handoff,
    )

    def remaining(cap: float) -> float:
        value = min(cap, deadline - time.monotonic())
        if value <= 0:
            raise ValueError("Caddy exhausted phase/global reserved budget: " + phase)
        return value

    previous = _CADDY_REMAINING
    _CADDY_REMAINING = remaining
    try:
        remaining(float("inf"))
        yield remaining
        remaining(float("inf"))
    finally:
        _CADDY_REMAINING = previous
        current = json.loads(state_path.read_bytes())
        if current["budget"]["started"] != budget["started"]:
            raise ValueError("Caddy budget clock reset")
        current["budget"]["charged"][phase] = min(
            caps[phase],
            max(current["budget"]["charged"][phase], spent + time.monotonic() - started),
        )
        state_path.write_text(json.dumps(current, sort_keys=True))


def _caddy_stdlib_require(condition: object, message: str) -> None:
    if not condition:
        raise ValueError("Caddy stdlib: " + message)


def _caddy_stdlib_custom_identities(tops: set[str]) -> set[str]:
    result = set(tops)
    for top in tops:
        result.update(top + "/" + suffix for suffix in CADDY_STDLIB_CUSTOM_SUBTESTS.get(top, ()))
    return result


def validate_caddy_stdlib_tests(raw: bytes, phase: str) -> dict[str, Any]:
    """Validate bounded phase-specific native events within final source-proof admission."""
    from scripts.ci.prometheus_source_image import decode_objects

    _caddy_stdlib_require(
        phase in {"baseline-controls", "baseline-red", "patched-tests"}, "native phase"
    )
    events = decode_objects(raw)
    red = phase == "baseline-red"
    custom = (
        {"TestPPHTTPConnectionBaseline"}
        if red
        else (
            CADDY_STDLIB_BASELINE_CUSTOM
            if phase == "baseline-controls"
            else set(CADDY_STDLIB_CUSTOM_TOPS)
        )
    )
    required_tops = {"net/http": custom | (set() if red else set(CADDY_STDLIB_UPSTREAM_TOPS))}
    if not red:
        required_tops["net/http/httputil"] = {"TestReverseProxyStripHeadersPresentInConnection"}
    starts: Counter[str] = Counter()
    runs: Counter[tuple[str, str]] = Counter()
    passes: Counter[tuple[str, str]] = Counter()
    fails: Counter[tuple[str, str]] = Counter()
    package_pass: Counter[str] = Counter()
    package_fail: Counter[str] = Counter()
    outputs: list[str] = []
    for event in events:
        _caddy_stdlib_require(
            type(event) is dict and event.get("Package") in required_tops, "native_package_identity"
        )
        action = event.get("Action")
        package = event["Package"]
        name = event.get("Test")
        _caddy_stdlib_require(
            action in {"start", "run", "pause", "cont", "output", "pass", "fail"},
            "native_unexpected_action_or_skip",
        )
        if name is not None:
            _caddy_stdlib_require(
                type(name) is str and name.split("/", 1)[0] in required_tops[package],
                "native_test_identity",
            )
        if action == "start":
            _caddy_stdlib_require(name is None, "package_start_shape")
            starts[package] += 1
        elif action == "run":
            _caddy_stdlib_require(
                name is not None
                and starts[package] == 1
                and not runs[(package, name)]
                and not package_pass[package]
                and not package_fail[package],
                "test_run_shape_order",
            )
            runs[(package, name)] += 1
        elif action in {"pass", "fail"}:
            if name is None:
                _caddy_stdlib_require(
                    starts[package] == 1
                    and not package_pass[package]
                    and not package_fail[package]
                    and all(p != package or passes[(p, n)] + fails[(p, n)] == 1 for p, n in runs),
                    "package_terminal_order",
                )
                (package_pass if action == "pass" else package_fail)[package] += 1
            else:
                _caddy_stdlib_require(
                    runs[(package, name)] == 1
                    and not passes[(package, name)]
                    and not fails[(package, name)]
                    and not package_pass[package]
                    and not package_fail[package],
                    "test_terminal_order",
                )
                (passes if action == "pass" else fails)[(package, name)] += 1
        elif action == "output":
            _caddy_stdlib_require(type(event.get("Output")) is str, "output_shape")
            outputs.append(event["Output"])
    _caddy_stdlib_require(
        starts == Counter({p: 1 for p in required_tops}), "complete_package_starts"
    )
    _caddy_stdlib_require(runs and all(n == 1 for n in runs.values()), "unique_native_runs")
    _caddy_stdlib_require(
        all(n == 1 for n in (passes + fails).values())
        and set(runs) == set(passes) | set(fails)
        and not (set(passes) & set(fails)),
        "unique_terminal_pairs",
    )
    for package, tops in required_tops.items():
        actual_tops = {name for pkg, name in runs if pkg == package and "/" not in name}
        _caddy_stdlib_require(actual_tops == tops, "complete_exact_top_inventory")
    actual_custom = {
        name for pkg, name in runs if pkg == "net/http" and name.startswith("TestPPHTTP")
    }
    _caddy_stdlib_require(
        actual_custom == _caddy_stdlib_custom_identities(custom),
        "A6_S2_exact_custom_top_subtest_inventory",
    )
    text = "".join(outputs)
    if red:
        expected = {("net/http", "TestPPHTTPConnectionBaseline")}
        _caddy_stdlib_require(
            set(fails) == expected
            and not passes
            and package_fail == Counter({"net/http": 1})
            and not package_pass,
            "exact_expected_RED",
        )
        _caddy_stdlib_require(
            text.count("PP_BASELINE_SETUP_BODY_CLOSE_OK\n") == 1
            and text.count('PP_EXPECTED_NOMINATION_MISMATCH: got=[] want=["X-A" "X-B"]\n') == 1,
            "RED_setup_and_specific_assertion",
        )
        _caddy_stdlib_require(
            all(
                word not in text
                for word in (
                    "PP_BASELINE_SETUP_OR_BODY_CLOSE_FAILURE",
                    "PP_SETUP_READ",
                    "PP_BODY_CLOSE",
                    "panic:",
                    "test timed out",
                    "build failed",
                    "[build failed]",
                )
            ),
            "RED_not_infrastructure",
        )
    else:
        _caddy_stdlib_require(
            not fails
            and not package_fail
            and package_pass == Counter({p: 1 for p in required_tops}),
            "all_selected_packages_PASS",
        )
    parity: list[str] = []
    rejections: list[str] = []
    headers: list[str] = []
    for line in text.splitlines():
        for marker, target in (
            ("PP_ACCEPTED_PARITY ", parity),
            ("PP_READER_REJECT ", rejections),
            ("PP_ACCEPTED_HEADER ", headers),
        ):
            if marker in line:
                _caddy_stdlib_require(line.count(marker) == 1, "parity_marker_unique")
                target.append(line[line.index(marker) :])
    if not red:
        _caddy_stdlib_require(
            len(parity) == 4
            and len(set(parity)) == 4
            and len(rejections) == 6
            and len(set(rejections)) == 6
            and len(headers) == 4,
            "complete_malformed_controls",
        )
        for case in CADDY_STDLIB_CUSTOM_SUBTESTS["TestPPHTTPMalformedAcceptedParity"]:
            wanted = (
                f'PP_ACCEPTED_PARITY name={case} close=false length=0 body="" error=<nil> field=["x"]'
                if case == "legacy_space_field_name"
                else f'PP_ACCEPTED_PARITY name={case} close=true length=1 body="x" error=<nil>'
            )
            _caddy_stdlib_require(wanted in parity, "accepted_framing_parity")
        for case in CADDY_STDLIB_CUSTOM_SUBTESTS["TestPPHTTPMalformedReaderControls"]:
            _caddy_stdlib_require(
                sum(x.startswith("PP_READER_REJECT name=" + case + " error=") for x in rejections)
                == 1,
                "reader_rejection_case",
            )
        for case in CADDY_STDLIB_CUSTOM_SUBTESTS["TestPPHTTPMalformedAcceptedParity"]:
            value = (
                "[]"
                if phase == "baseline-controls" or case == "legacy_space_field_name"
                else (
                    '["cloſe" "\\"close\\"" "close;parameter"]'
                    if case == "opaque_obs_text"
                    else '["X-A"]'
                )
            )
            _caddy_stdlib_require(
                "PP_ACCEPTED_HEADER name=" + case + " values=" + value in headers,
                "accepted_header_observation",
            )
    return {
        "runs": [[p, n] for p, n in sorted(runs)],
        "passes": [[p, n] for p, n in sorted(passes)],
        "fails": [[p, n] for p, n in sorted(fails)],
        "package_pass": dict(package_pass),
        "package_fail": dict(package_fail),
        "parity": sorted(parity),
        "reader_rejections": sorted(rejections),
        "accepted_headers": sorted(headers),
    }


def _caddy_stdlib_list(raw: bytes) -> list[str]:
    lines = raw.decode("utf-8").splitlines()
    names = [line for line in lines if line.startswith("Test")]
    _caddy_stdlib_require(
        len(names) == len(set(names))
        and set(names)
        == set(CADDY_STDLIB_UPSTREAM_TOPS)
        | set(CADDY_STDLIB_CUSTOM_TOPS)
        | {"TestReverseProxyStripHeadersPresentInConnection"},
        "exact_native_list",
    )
    rest = [line for line in lines if not line.startswith("Test")]
    _caddy_stdlib_require(
        len(rest) == 2
        and all(
            re.fullmatch(r"ok[ \t]+net/http(?:/httputil)?[ \t]+[0-9.]+s", line) for line in rest
        )
        and any(re.match(r"ok[ \t]+net/http[ \t]", line) for line in rest)
        and any(re.match(r"ok[ \t]+net/http/httputil[ \t]", line) for line in rest),
        "native_list_package_results",
    )
    return sorted(names)


def caddy_stdlib_test_argv(phase: str) -> list[str]:
    """Exact offline component selections, also used by the existing producer contract."""
    all_names = [
        *CADDY_STDLIB_UPSTREAM_TOPS,
        *CADDY_STDLIB_CUSTOM_TOPS,
        "TestReverseProxyStripHeadersPresentInConnection",
    ]
    selected = all_names
    if phase == "baseline-controls":
        selected = [
            *CADDY_STDLIB_UPSTREAM_TOPS,
            *sorted(CADDY_STDLIB_BASELINE_CUSTOM),
            "TestReverseProxyStripHeadersPresentInConnection",
        ]
    elif phase == "baseline-red":
        selected = ["TestPPHTTPConnectionBaseline"]
    elif phase not in {"baseline-list", "patched-list", "patched-tests"}:
        raise ValueError("Caddy stdlib: unknown phase")
    pattern = "^(" + "|".join(selected) + ")$"
    command = ["/usr/local/go/bin/go", "test", "-count=1", "-p=2"]
    if phase.endswith("-list"):
        command += ["-list", pattern]
    else:
        command += ["-parallel=2", "-timeout=90s", "-json", "-run", pattern]
    return command + (
        ["net/http"] if phase == "baseline-red" else ["net/http", "net/http/httputil"]
    )


def caddy_stdlib_inputs() -> bytes:
    paths = {
        "/opt/go1.26.10-http-connection-nominations.patch": CADDY_STDLIB_PATCH_SHA256,
        "/opt/go_http_connection_nominations_test.go": CADDY_STDLIB_FIXTURE_SHA256,
        "/usr/local/go/bin/go": CADDY_GO_BINARY_SHA256,
        "/usr/local/go/src/net/http/transfer.go": CADDY_STDLIB_BEFORE_SHA256,
        CADDY_STDLIB_ROOT + "/src/net/http/transfer.go": CADDY_STDLIB_AFTER_SHA256,
        **{"/usr/local/go/" + path: digest for path, digest in CADDY_STDLIB_HELPERS.items()},
    }
    return "".join(sorted(digest + "  " + path + "\n" for path, digest in paths.items())).encode()


def caddy_stdlib_commands() -> bytes:
    """Closed producer record; statuses come from actual shell execution."""
    rows = []
    for phase in (
        "baseline-list",
        "baseline-controls",
        "baseline-red",
        "patched-list",
        "patched-tests",
    ):
        stage = "baseline" if phase.startswith("baseline") else "patched"
        root = CADDY_STDLIB_BASELINE_ROOT if stage == "baseline" else CADDY_STDLIB_ROOT
        rows.append(
            "\t".join(
                (
                    phase,
                    "1" if phase == "baseline-red" else "0",
                    root,
                    "/opt/caddy-stdlib-" + stage + "-cache",
                    "off",
                    "off",
                    json.dumps(caddy_stdlib_test_argv(phase), separators=(",", ":")),
                )
            )
            + "\n"
        )
    return "".join(rows).encode()


def _validate_caddy_stdlib_evidence(data: dict[str, bytes], recipe: bytes) -> dict[str, Any]:
    require = _caddy_stdlib_require
    groups = (
        (
            ("stdlib-original-tree.sha256", "stdlib-original-post-build-tree.sha256"),
            CADDY_STDLIB_ORIGINAL_TREE,
            CADDY_STDLIB_ORIGINAL_COUNT,
        ),
        (
            ("stdlib-baseline-tree.sha256",),
            CADDY_STDLIB_BASELINE_TREE,
            CADDY_STDLIB_ORIGINAL_COUNT + 1,
        ),
        (
            (
                "stdlib-patched-tree.sha256",
                "stdlib-post-tests-tree.sha256",
                "stdlib-post-build-tree.sha256",
            ),
            CADDY_STDLIB_PATCHED_TREE,
            CADDY_STDLIB_ORIGINAL_COUNT + 1,
        ),
    )
    inventories = {}
    for names, digest, count in groups:
        for name in names:
            raw = data[name]
            require(
                hashlib.sha256(raw).hexdigest() == digest and raw.endswith(b"\n"),
                "complete tree identity",
            )
            lines = raw.decode("utf-8").splitlines()
            require(
                len(lines) == count and len(set(lines)) == count and lines == sorted(lines),
                "complete sorted tree records",
            )
            entries = {}
            for line in lines:
                match = re.fullmatch(r"([0-9a-f]{64})  \./([^\x00\r\n]+)", line)
                if match is None:
                    raise ValueError("Caddy stdlib: tree record syntax")
                path = match[2]
                require(
                    not PurePosixPath(path).is_absolute()
                    and ".." not in PurePosixPath(path).parts
                    and str(PurePosixPath(path)) == path
                    and "\\" not in path
                    and path not in entries,
                    "tree path identity",
                )
                entries[path] = match[1]
            inventories[name] = entries
    original = inventories["stdlib-original-tree.sha256"]
    baseline = inventories["stdlib-baseline-tree.sha256"]
    patched = inventories["stdlib-patched-tree.sha256"]
    fixture = "src/net/http/go_http_connection_nominations_test.go"
    transfer = "src/net/http/transfer.go"
    require(
        fixture not in original and baseline == {**original, fixture: CADDY_STDLIB_FIXTURE_SHA256},
        "baseline sole fixture addition",
    )
    require(
        baseline.get(transfer) == CADDY_STDLIB_BEFORE_SHA256
        and patched == {**baseline, transfer: CADDY_STDLIB_AFTER_SHA256},
        "patched sole transfer delta",
    )
    require(data["stdlib-inputs.sha256"] == caddy_stdlib_inputs(), "exact stdlib inputs")
    require(
        data["stdlib-test-commands.txt"] == caddy_stdlib_commands(),
        "actual source cache command exit binding",
    )
    inventory = data["stdlib-test-inventory.txt"]
    require(
        inventory.startswith(b"BASELINE_NATIVE_LIST\n")
        and inventory.count(b"PATCHED_NATIVE_LIST\n") == 1,
        "two native lists",
    )
    before, after = inventory.removeprefix(b"BASELINE_NATIVE_LIST\n").split(
        b"PATCHED_NATIVE_LIST\n"
    )
    require(_caddy_stdlib_list(before) == _caddy_stdlib_list(after), "native list equality")
    baseline_tests = validate_caddy_stdlib_tests(
        data["stdlib-baseline-controls.jsonl"], "baseline-controls"
    )
    red = validate_caddy_stdlib_tests(data["stdlib-baseline-red.jsonl"], "baseline-red")
    patched_tests = validate_caddy_stdlib_tests(data["stdlib-patched-tests.jsonl"], "patched-tests")
    require(
        baseline_tests["parity"] == patched_tests["parity"]
        and baseline_tests["reader_rejections"] == patched_tests["reader_rejections"],
        "finite malformed parity",
    )
    for witness in (
        ("ENV GOROOT=" + CADDY_STDLIB_ROOT).encode(),
        b"GOCACHE=/opt/caddy-stdlib-patched-cache",
        CADDY_STDLIB_PATCH_SHA256.encode(),
        CADDY_STDLIB_FIXTURE_SHA256.encode(),
        CADDY_STDLIB_BEFORE_SHA256.encode(),
        CADDY_STDLIB_AFTER_SHA256.encode(),
        b"apply --no-index --check --whitespace=error-all /opt/go1.26.10-http-connection-nominations.patch",
        b"apply --no-index --whitespace=error-all /opt/go1.26.10-http-connection-nominations.patch",
    ):
        require(witness in recipe, "stdlib producer recipe binding")
    require(
        recipe.index(b"go build -mod=readonly") < recipe.index(b"stdlib-post-build-tree.sha256"),
        "post-Caddy snapshot order",
    )
    return {
        "patched_goroot": CADDY_STDLIB_ROOT,
        "compiler_sha256": CADDY_GO_BINARY_SHA256,
        "custom_stdlib": True,
        "baseline_controls": baseline_tests,
        "baseline_red": red,
        "patched_tests": patched_tests,
    }


def validate_caddy_source_evidence(
    directory: Path,
    *,
    binary_metadata: bytes,
    binary_sha256: str,
    recipe: bytes,
) -> dict[str, object]:
    """Recognize the closed v3/stdlib source proof; execution belongs to its producer."""
    from scripts.ci.prometheus_source_image import decode_objects

    def require(condition: object, message: str) -> None:
        if not condition:
            raise ValueError("Caddy source: " + message)

    require(directory.is_dir() and not directory.is_symlink(), "evidence directory")
    require({path.name for path in directory.iterdir()} == CADDY_BUILD_MEMBERS, "closed 28 members")
    data = {}
    for name in sorted(CADDY_BUILD_MEMBERS):
        path = directory / name
        info = path.lstat()
        require(
            stat.S_ISREG(info.st_mode)
            and info.st_nlink == 1
            and 0 < info.st_size <= CADDY_STDLIB_MEMBER_LIMITS.get(name, 2097152),
            "regular bounded member",
        )
        data[name] = path.read_bytes()
        require(len(data[name]) == info.st_size, "member read drift")
    require(
        sum(len(data[name]) for name in CADDY_V3_BUILD_MEMBERS) <= CADDY_V3_TOTAL_BYTES,
        "original v3 aggregate bytes",
    )
    require(
        sum(len(data[name]) for name in CADDY_STDLIB_MEMBERS) <= CADDY_STDLIB_TOTAL_BYTES,
        "stdlib aggregate bytes",
    )
    require(sum(map(len, data.values())) <= CADDY_SOURCE_TOTAL_BYTES, "combined aggregate bytes")
    stdlib = _validate_caddy_stdlib_evidence(data, recipe)
    for names, digest, count in (
        (
            ("original-tree.sha256", "copied-tree.sha256", "original-post-build-tree.sha256"),
            CADDY_ORIGINAL_TREE,
            71,
        ),
        (
            ("patched-tree.sha256", "post-unit-tree.sha256", "post-build-tree.sha256"),
            CADDY_PATCHED_TREE,
            72,
        ),
    ):
        for name in names:
            require(hashlib.sha256(data[name]).hexdigest() == digest, "source tree identity")
            lines = data[name].decode("ascii").splitlines()
            require(
                len(lines) == count
                and len(set(lines)) == count
                and all(re.fullmatch(r"[0-9a-f]{64}  \./[A-Za-z0-9_./-]+", line) for line in lines),
                "source tree members",
            )
    require(
        data["inputs.sha256"]
        == (
            CADDY_PATCH_SHA256
            + "  /opt/go-jose-v3.patch\n"
            + CADDY_COMPAT_SHA256
            + "  /opt/caddy_v3_compat_test.go\n"
        ).encode(),
        "patch and consumer identities",
    )
    require(
        re.fullmatch(rb"git version [0-9.]+\n[0-9a-f]{64}  /usr/bin/git\n", data["patch-tool.txt"]),
        "patch tool",
    )
    require(
        re.fullmatch(rb"[0-9a-f]{64}  go.mod\n[0-9a-f]{64}  go.sum\n", data["build-module.sha256"]),
        "module file hashes",
    )
    recipe_digest = hashlib.sha256(recipe).hexdigest()
    require(
        recipe_digest in (CADDY_XNET064_RECIPE_SHA256, CADDY_OTEL_RECIPE_SHA256),
        "Go 1.26.12 source recipe",
    )
    otel = recipe_digest == CADDY_OTEL_RECIPE_SHA256
    if otel:
        require(
            data["build-module.sha256"]
            == (
                CADDY_OTEL_PATCHED_MOD_SHA256
                + "  go.mod\n"
                + CADDY_OTEL_LOCKS["otel-go.sum"]
                + "  go.sum\n"
            ).encode(),
            "OTel post-replacement locks",
        )
    require(re.fullmatch(r"[0-9a-f]{64}", binary_sha256), "binary digest")
    require(
        data["binary.sha256"] == (binary_sha256 + "  /go/bin/caddy\n").encode(),
        "binary source binding",
    )
    # These intended pre-replacement checks are joined to the authenticated fresh
    # successful build step by the workflow, never treated alone as execution.
    for witness in (
        b"4e7e6b60541ab03bd402e573fc2c1264297e661726c5f53529ca14ae58625a27",
        CADDY_SOURCE_MODULES["github.com/go-jose/go-jose/v3"][1].encode(),
        b"go mod verify",
        b"go mod edit -replace=github.com/go-jose/go-jose/v3@v3.0.5=/opt/go-jose-v3.0.5-patched",
    ):
        require(witness in recipe, "pre-replacement verification recipe")
    for name, count, packages in (
        (
            "jose-tests.jsonl",
            301,
            {
                "github.com/go-jose/go-jose/v3" + tail
                for tail in ("", "/cipher", "/cryptosigner", "/json", "/jwt")
            },
        ),
        ("compat-tests.jsonl", 19, {"pulseplate.local/caddy-build/compat"}),
    ):
        records = [json.loads(line) for line in data[name].splitlines()]
        require(
            all(
                isinstance(row, dict)
                and row.get("Action") in {"start", "run", "pause", "cont", "output", "pass"}
                for row in records
            ),
            "test failure or unsupported event",
        )
        running = [
            (row.get("Package"), row["Test"])
            for row in records
            if row.get("Action") == "run" and "Test" in row
        ]
        passed = [
            (row.get("Package"), row["Test"])
            for row in records
            if row.get("Action") == "pass" and "Test" in row
        ]
        terminal = [
            row.get("Package")
            for row in records
            if row.get("Action") == "pass" and "Test" not in row
        ]
        started = [row.get("Package") for row in records if row.get("Action") == "start"]
        require(
            len(passed) == count
            and len(set(passed)) == count
            and set(running) == set(passed)
            and len(running) == count
            and set(terminal) == packages
            and set(started) == packages
            and len(terminal) == len(started) == len(packages),
            "complete native test outcomes",
        )
    rows = decode_objects(data["modules.json"])
    require(
        all(isinstance(row, dict) and type(row.get("Path")) is str for row in rows),
        "module records",
    )
    modules = {row["Path"]: row for row in rows}
    caddy_module = modules.get(CADDY_MODULE, {})
    if (caddy_module.get("Version"), caddy_module.get("Sum")) != (
        "v2.11.9",
        "h1:bhZtcRKQOq0fuLvEgCdPYvUxXyGn9kzjG4lh2332DTE=",
    ) or "Replace" in caddy_module:
        raise ValueError("Caddy selected upstream source identity differs")

    require(len(modules) == len(rows), "duplicate module")
    original = "github.com/go-jose/go-jose/v3"
    require([row["Path"] for row in rows if "Replace" in row] == [original], "one replacement")
    require(
        modules.get(original)
        == {
            "Path": original,
            "Version": "v3.0.5",
            "Replace": {
                "Path": CADDY_PATCHED_ROOT,
                "Dir": CADDY_PATCHED_ROOT,
                "GoMod": CADDY_PATCHED_ROOT + "/go.mod",
                "GoVersion": "1.12",
            },
            "Indirect": True,
            "Dir": CADDY_PATCHED_ROOT,
            "GoMod": CADDY_PATCHED_ROOT + "/go.mod",
            "GoVersion": "1.12",
        },
        "version-qualified native replacement without fabricated Sum",
    )
    for module, row in modules.items():
        if module not in (original, "pulseplate.local/caddy-build"):
            require(
                type(row.get("Version")) is str
                and type(row.get("Sum")) is str
                and row["Sum"].startswith("h1:"),
                "ordinary module version and sum",
            )
    graph = {}
    for line in data["import-graph.txt"].decode().splitlines():
        fields = line.split("|")
        require(len(fields) == 3 and fields[0] and fields[0] not in graph, "import graph identity")
        package, location, imports = fields
        require(
            location.startswith((CADDY_STDLIB_ROOT + "/src/", "/go/pkg/mod/", CADDY_PATCHED_ROOT))
            and ".." not in Path(location).parts
            and not any(c.isspace() for c in package + location),
            "import graph directory",
        )
        if package == original or package.startswith(original + "/"):
            require(
                location == CADDY_PATCHED_ROOT + package[len(original) :],
                "patched package directory",
            )
        graph[package] = (location, imports.split())
    require(
        all(set(imports) <= set(graph) for _, imports in graph.values()), "complete target imports"
    )
    reached: set[str] = set()
    pending = [CADDY_IMPORT_CHAIN[0]]
    while pending:
        package = pending.pop()
        require(package in graph, "target package missing")
        if package not in reached:
            reached.add(package)
            pending.extend(graph[package][1])
    require(reached == set(graph), "disconnected target graph member")
    imported_modules: set[str] = set()
    for package, (location, _) in graph.items():
        require(str(Path(location)) == location, "import directory alias")
        if location.startswith(CADDY_STDLIB_ROOT + "/src/"):
            require(location == CADDY_STDLIB_ROOT + "/src/" + package, "standard library directory")
            continue
        owners = [
            (name, row["Dir"])
            for name, row in modules.items()
            if type(row.get("Dir")) is str
            and (location == row["Dir"] or location.startswith(row["Dir"] + "/"))
        ]
        require(bool(owners), "import module directory missing")
        owner, directory_root = max(owners, key=lambda pair: len(pair[1]))
        require(
            package == owner + location[len(directory_root) :], "import module path association"
        )
        imported_modules.add(owner)
    require(
        all(
            a in graph and b in graph[a][1]
            for a, b in zip(CADDY_IMPORT_CHAIN, CADDY_IMPORT_CHAIN[1:])
        ),
        "connected Caddy v3 imports",
    )
    if otel:
        _validate_caddy_otel_inventory(modules, imported_modules)
    module_edges = [line.split() for line in data["module-graph.txt"].decode().splitlines()]
    require(module_edges and all(len(edge) == 2 for edge in module_edges), "module graph rows")
    require(
        any(edge[1] == original + "@v3.0.5" for edge in module_edges),
        "module graph original version",
    )

    def selected_binary(raw: bytes) -> list[list[str]]:
        lines = [line.split() for line in raw.decode().splitlines() if line.strip()]
        require(
            any(
                line == ["go", "go1.26.12"] or line == ["/go/bin/caddy:", "go1.26.12"]
                for line in lines
            ),
            "Go compiler",
        )
        selected = [line for line in lines if line[0] in ("mod", "dep", "=>")]
        require(all(len(line) >= 2 for line in selected), "malformed binary module row")
        replacements = [i for i, line in enumerate(selected) if line[0] == "=>"]
        require(len(replacements) == 1 and replacements[0] > 0, "binary one replacement")
        at = replacements[0]
        require(
            selected[at - 1] == ["dep", original, "v3.0.5"]
            and selected[at] == ["=>", CADDY_PATCHED_ROOT, "(devel)"],
            "binary replacement association",
        )
        ordinary = [line for line in selected if line[0] != "=>" and line[1] != original]
        require(
            all(
                len(line) == 4
                and line[1] in modules
                and (line[2], line[3])
                == (modules[line[1]].get("Version"), modules[line[1]].get("Sum"))
                for line in ordinary
            ),
            "binary module sums",
        )
        require(len({line[1] for line in ordinary}) == len(ordinary), "binary duplicate module")
        if otel:
            require(
                [line[1] for line in selected if line[0] == "mod"] == [CADDY_MODULE]
                and sum(line[1] == original for line in selected) == 1,
                "OTel binary module roles",
            )
        require(
            {line[1] for line in ordinary} | {original} == imported_modules,
            "binary complete imported modules",
        )
        require(
            [line for line in ordinary if line[1] == "github.com/go-jose/go-jose/v4"]
            == [
                [
                    "dep",
                    "github.com/go-jose/go-jose/v4",
                    *CADDY_SOURCE_MODULES["github.com/go-jose/go-jose/v4"],
                ]
            ],
            "binary v4",
        )
        return selected

    require(
        selected_binary(binary_metadata) == selected_binary(data["build-info.txt"]),
        "retained versus actual binary metadata",
    )
    return {
        "members": {name: hashlib.sha256(raw).hexdigest() for name, raw in data.items()},
        "binary_sha256": binary_sha256,
        "compiled_module_versions": {
            name: modules[name]["Version"] for name in sorted(imported_modules)
        },
        "import_packages": len(graph),
        "stdlib_source": stdlib,
        "source_correction": "CVE-2026-116587",
        "v3_scanner_comparability": "UNKNOWN",
    }


def validate_caddy_ci_report(
    image: str,
    report_path: Path,
    *,
    binary_metadata: bytes,
    source_evidence: Path,
    binary_sha256: str,
    recipe: bytes,
    native_exit: int,
    expected_report_sha256: str,
) -> dict[str, object]:
    """Recognize the exact patched source and unsuppressed report, never a D waiver."""
    if type(native_exit) is not int or native_exit != 0:
        raise ValueError("Caddy native full scanner did not succeed")
    source = validate_caddy_source_evidence(
        source_evidence, binary_metadata=binary_metadata, binary_sha256=binary_sha256, recipe=recipe
    )
    if re.fullmatch(r"sha256:[0-9a-f]{64}", image) is None:
        raise ValueError("Caddy decision requires an immutable local image ID")
    report = _read_trivy_image_report(image, report_path)
    if hashlib.sha256(report_path.read_bytes()).hexdigest() != expected_report_sha256:
        raise ValueError("Caddy native report bytes differ")
    config = report["Metadata"].get("ImageConfig", {})
    if (config.get("architecture"), config.get("os")) != ("amd64", "linux"):
        raise ValueError("Caddy native report platform differs")
    caddy = [row for row in report["Results"] if row["Target"] == "usr/bin/caddy"]
    if len(caddy) != 1 or (caddy[0]["Class"], caddy[0]["Type"]) != ("lang-pkgs", "gobinary"):
        raise ValueError("Caddy result identity differs")
    otel_recipe = hashlib.sha256(recipe).hexdigest() == CADDY_OTEL_RECIPE_SHA256
    inventory = []
    for result in report["Results"]:
        if "Secrets" in result and (type(result["Secrets"]) is not list or result["Secrets"]):
            raise ValueError("Caddy secret results are not an empty native array")
        if result["Class"] not in ("os-pkgs", "lang-pkgs"):
            raise ValueError("Caddy unrecognized native result class")
        packages = result.get("Packages")
        if not isinstance(packages, list) or not packages:
            raise ValueError("Caddy complete package inventory missing")
        for package in packages:
            if not isinstance(package, dict) or not all(
                type(package.get(k)) is str and package[k] for k in ("Name", "ID")
            ):
                raise ValueError("Caddy package identity malformed")
            if package["Name"] == CADDY_PATCHED_ROOT:
                if (
                    result is not caddy[0]
                    or package["ID"] != CADDY_PATCHED_ROOT
                    or "Version" in package
                    or package.get("Identifier", {}).get("PURL")
                    != "pkg:golang/opt/go-jose-v3.0.5-patched"
                ):
                    raise ValueError("Caddy local replacement report identity differs")
            elif not isinstance(package.get("Version"), str) or not package["Version"]:
                raise ValueError("Caddy package version missing outside exact source replacement")
        for finding in result.get("Vulnerabilities", []):
            if not all(
                type(finding.get(k)) is str and finding[k]
                for k in (
                    "VulnerabilityID",
                    "PkgName",
                    "PkgID",
                    "InstalledVersion",
                    "Severity",
                    "Status",
                )
            ):
                raise ValueError("Caddy finding identity malformed")
            if otel_recipe and finding["VulnerabilityID"] == "CVE-2026-128085":
                raise ValueError("Caddy full report still contains CVE-2026-128085")
            if finding["Severity"] not in ("UNKNOWN", "LOW", "MEDIUM"):
                raise ValueError("Caddy unsuppressed HIGH/CRITICAL or unknown severity")
            matches = [
                p
                for p in packages
                if (p["ID"], p["Name"], p.get("Version"))
                == (finding["PkgID"], finding["PkgName"], finding["InstalledVersion"])
            ]
            if len(matches) != 1:
                raise ValueError("Caddy finding/package identity is not unique")
            identity = (
                result["Target"],
                result["Class"],
                result["Type"],
                finding["VulnerabilityID"],
                finding["PkgID"],
                finding["InstalledVersion"],
                finding["Severity"],
            )
            if identity in inventory:
                raise ValueError("Caddy duplicate finding")
            inventory.append(identity)
    if len([p for p in caddy[0]["Packages"] if p["Name"] == CADDY_PATCHED_ROOT]) != 1:
        raise ValueError("Caddy exact unversioned replacement package missing")
    if [
        (p["Name"], p.get("Version"))
        for p in caddy[0]["Packages"]
        if p["Name"] == "github.com/go-jose/go-jose/v4"
    ] != [("github.com/go-jose/go-jose/v4", "v4.1.6")]:
        raise ValueError("Caddy native v4 identity differs")
    compiled = source["compiled_module_versions"]
    if not isinstance(compiled, dict):
        raise ValueError("Caddy compiled module observation malformed")
    if compiled.get(CADDY_MODULE) != "v2.11.9":
        raise ValueError("Caddy candidate binary module version differs")
    expected_go = dict(compiled)
    expected_go.pop("github.com/go-jose/go-jose/v3")
    expected_go[CADDY_PATCHED_ROOT] = None
    expected_go["stdlib"] = "v1.26.12"
    observed_go = [(package["Name"], package.get("Version")) for package in caddy[0]["Packages"]]
    if len(observed_go) != len(set(observed_go)) or set(observed_go) != set(expected_go.items()):
        raise ValueError("Caddy complete binary and scanner Go package inventory differ")
    if any(
        package["ID"] != package["Name"] + "@" + package["Version"]
        for package in caddy[0]["Packages"]
        if package["Name"] != CADDY_PATCHED_ROOT
    ):
        raise ValueError("Caddy ordinary Go package identity differs")
    return {
        "decision": "source_CVE116587_correction_with_unsuppressed_scan",
        "image": image,
        "source": source,
        "finding_inventory": inventory,
        "v3_scanner_comparability": "UNKNOWN",
        "CD_release_accepted": False,
    }


def validate_caddy_policy_projection(image: str, raw_path: Path, projected_path: Path) -> None:
    """Native strict conversion must preserve every complete raw report field."""
    if _read_trivy_image_report(image, raw_path) != _read_trivy_image_report(image, projected_path):
        raise ValueError("Caddy strict native conversion changed a report member")


def _validate_caddy_local_control_layers(
    reports: dict[str, dict[str, Any]], controls: dict[str, Any]
) -> None:
    """Identify the local image transport before accepting a finding without a compressed digest."""
    parent_layers, child_layers = controls["parent_layers"], controls["child_layers"]
    if (
        not parent_layers
        or child_layers[-1] in parent_layers
        or not all(
            isinstance(value, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", value)
            for value in child_layers
        )
    ):
        raise ValueError("Caddy local child DiffIDs differ")
    child_tag = controls.get("child_tag")
    if (
        not isinstance(controls.get("owner"), str)
        or not controls["owner"]
        or child_tag != "pulseplate-caddy-control:" + controls["owner"]
    ):
        raise ValueError("Caddy owned local control tag required")
    for subject, tag, expected_layers in (
        ("candidate", "pulseplate-caddy:contract", parent_layers),
        ("secret", child_tag, child_layers),
    ):
        metadata = reports[subject + "-full"]["Metadata"]
        high_metadata = reports[subject + "-HC"]["Metadata"]
        expected_rootfs = {"type": "layers", "diff_ids": expected_layers}
        for observed in (metadata, high_metadata):
            config = observed.get("ImageConfig")
            if not isinstance(config, dict) or config.get("rootfs") != expected_rootfs:
                raise ValueError("Caddy local image config layers differ")
            descriptors = observed.get("Layers")
            if (
                observed.get("Reference") != tag
                or observed.get("RepoTags") != [tag]
                or observed.get("RepoDigests", []) != []
                or observed.get("DiffIDs") != expected_layers
                or not isinstance(descriptors, list)
                or len(descriptors) != len(expected_layers)
            ):
                raise ValueError("Caddy local control source or layer metadata differs")
            for descriptor, diff_id in zip(descriptors, expected_layers, strict=True):
                if (
                    not isinstance(descriptor, dict)
                    or set(descriptor) not in ({"Size", "DiffID"}, {"Size", "Digest", "DiffID"})
                    or not isinstance(descriptor["DiffID"], str)
                    or descriptor["DiffID"] != diff_id
                    or type(descriptor["Size"]) is not int
                    or descriptor["Size"] < 0
                    or (
                        "Digest" in descriptor
                        and not (
                            isinstance(descriptor["Digest"], str)
                            and re.fullmatch(r"sha256:[0-9a-f]{64}", descriptor["Digest"])
                        )
                    )
                ):
                    raise ValueError("Caddy native layer descriptor differs")
        if metadata["Layers"] != high_metadata["Layers"]:
            raise ValueError("Caddy local full and HC layer metadata differ")
    if "Digest" in reports["secret-full"]["Metadata"]["Layers"][-1]:
        raise ValueError("Caddy uncompressed finding contradicts native layer digest")


def validate_caddy_control_reports(
    candidate: dict[str, Any],
    controls: dict[str, Any],
    directory: Path,
    *,
    candidate_binary_sha256: str,
) -> dict[str, object]:
    """Consume the finite same-epoch candidate/official/secret native observations."""
    if (
        set(controls["subjects"]) != {"candidate", "official", "secret"}
        or len(set(controls["subjects"].values())) != 3
    ):
        raise ValueError("Caddy distinct control subjects required")
    reports: dict[str, dict[str, Any]] = {"candidate-full": candidate}
    expected_exits = {
        "candidate-full": 0,
        "candidate-HC": 0,
        "official-full": 0,
        "official-HC": 1,
        "secret-full": 0,
        "secret-HC": 1,
    }
    observations = controls["scans"]
    if set(observations) != set(expected_exits):
        raise ValueError("Caddy six native control observations required")
    for name, expected in expected_exits.items():
        observation = observations[name]
        if (
            type(observation.get("exit")) is not int
            or observation["exit"] != expected
            or observation.get("timeout") is not False
        ):
            raise ValueError("Caddy expected rejection requires successful native scanning")
        if observation.get("file") != name + ".raw.json":
            raise ValueError("Caddy native control report alias")
        path = directory / observation["file"]
        if (
            path.parent != directory
            or path.is_symlink()
            or not path.is_file()
            or not 0 < path.stat().st_size <= 134217728
        ):
            raise ValueError("Caddy native control report file")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != observation["sha256"]:
            raise ValueError("Caddy native control bytes changed")
        report = json.loads(raw)
        image = controls["subjects"][name.split("-")[0]]
        if type(image) is not str or re.fullmatch(r"sha256:[0-9a-f]{64}", image) is None:
            raise ValueError("Caddy immutable control image required")
        if (
            report.get("SchemaVersion") != 2
            or report.get("ArtifactType") != "container_image"
            or report.get("ArtifactName") != image
            or report.get("Metadata", {}).get("ImageID") != image
            or not isinstance(report.get("Results"), list)
            or not report["Results"]
        ):
            raise ValueError("Caddy native control subject or shape")
        if name == "candidate-full":
            if report != candidate:
                raise ValueError("Caddy candidate report changed before controls")
        else:
            native_id = _run_docker(
                ["image", "inspect", "--format", "{{.Id}}", image]
            ).stdout.strip()
            if native_id != image:
                raise ValueError("Caddy control native image changed")
        reports[name] = report
    for subject in ("candidate", "official", "secret"):
        full, high = reports[subject + "-full"], reports[subject + "-HC"]
        expected_results = copy.deepcopy(full["Results"])
        for row in expected_results:
            if "Vulnerabilities" in row:
                selected = [
                    v for v in row["Vulnerabilities"] if v.get("Severity") in ("HIGH", "CRITICAL")
                ]
                if selected:
                    row["Vulnerabilities"] = selected
                else:
                    del row["Vulnerabilities"]
        if high["Results"] != expected_results:
            raise ValueError("Caddy full and HC native inventory differ")
    static = controls["official_static"]
    official_file = directory / "official-caddy.binary"
    metadata_file = directory / "official-go-version-m.txt"
    for path, limit, expected in (
        (official_file, 256 * 1024 * 1024, static["binary_sha256"]),
        (metadata_file, 1024 * 1024, static["metadata_sha256"]),
    ):
        if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= limit:
            raise ValueError("Caddy official static input differs")
        with path.open("rb") as stream:
            observed = hashlib.file_digest(stream, "sha256").hexdigest()
        if observed != expected:
            raise ValueError("Caddy official static digest differs")
    if static["image"] != controls["subjects"]["official"]:
        raise ValueError("Caddy official static subject differs")
    lines = [line.split() for line in metadata_file.read_text().splitlines() if line.strip()]
    if not lines or lines[0] != ["go", "version", "go1.26.12", "linux/amd64"]:
        raise ValueError("Caddy static metadata reader version differs")
    for module, version in ((CADDY_MODULE, "v2.11.4"), ("github.com/go-jose/go-jose/v3", "v3.0.5")):
        rows = [i for i, line in enumerate(lines) if line[:2] in (["mod", module], ["dep", module])]
        if len(rows) != 1:
            raise ValueError("Caddy official static module inventory differs")
        i = rows[0]
        if (
            len(lines[i]) < 3
            or lines[i][2] != version
            or (i + 1 < len(lines) and lines[i + 1][0] == "=>")
            or (
                module != CADDY_MODULE
                and lines[i][3:] != ["h1:BLLJWbC4nMZOfuPVxoZIxeYsn6Nl2r1fITaJ78UQlVQ="]
            )
        ):
            raise ValueError("Caddy official static module identity differs")
    subjects = {}
    for subject, version, binary_hash in (
        ("candidate", "v2.11.9", candidate_binary_sha256),
        ("official", "v2.11.4", static["binary_sha256"]),
    ):
        binary_results = [
            row
            for row in reports[subject + "-full"]["Results"]
            if row.get("Target") == "usr/bin/caddy"
            and row.get("Class") == "lang-pkgs"
            and row.get("Type") == "gobinary"
        ]
        if len(binary_results) != 1 or not re.fullmatch(r"[0-9a-f]{64}", binary_hash):
            raise ValueError("Caddy static subject binary evidence differs")
        row = binary_results[0]
        pkgs = [pkg for pkg in row.get("Packages", []) if pkg.get("Name") == CADDY_MODULE]
        if len(pkgs) != 1 or (pkgs[0].get("Version"), pkgs[0].get("ID")) != (
            version,
            CADDY_MODULE + "@" + version,
        ):
            raise ValueError("Caddy static version and native scan package differ")
        findings = [
            v
            for result in reports[subject + "-full"]["Results"]
            for v in result.get("Vulnerabilities", [])
            if v.get("VulnerabilityID") == CADDY_UPGRADE_CVE
        ]
        if any(
            v.get("PkgName") != CADDY_MODULE
            or v.get("PkgID") != pkgs[0]["ID"]
            or v.get("InstalledVersion") != version
            or v not in row.get("Vulnerabilities", [])
            for v in findings
        ):
            raise ValueError("Caddy advisory and package identity differ")
        if subject == "candidate" and findings:
            raise ValueError("Caddy patched candidate reported affected")
        subjects[subject] = {
            "image": controls["subjects"][subject],
            "binary_sha256": binary_hash,
            "version": version,
            "advisory": CADDY_UPGRADE_CVE,
            "scanner_visibility": "observed" if findings else "not_reported",
            "reported_severities": [v["Severity"] for v in findings],
        }
    official = reports["official-HC"]
    witness = [
        finding
        for row in official["Results"]
        if row.get("Target") == "usr/bin/caddy"
        for finding in row.get("Vulnerabilities", [])
        if finding.get("VulnerabilityID") == "CVE-2026-116587"
        and finding.get("PkgName") == "github.com/go-jose/go-jose/v3"
        and finding.get("InstalledVersion") == "v3.0.5"
        and finding.get("Severity") == "HIGH"
        and finding.get("PkgID") == "github.com/go-jose/go-jose/v3@v3.0.5"
        and finding.get("PkgIdentifier", {}).get("PURL")
        == "pkg:golang/github.com/go-jose/go-jose/v3@v3.0.5"
        and finding.get("Status") == "affected"
    ]
    official_packages = [
        package
        for row in official["Results"]
        if row.get("Target") == "usr/bin/caddy"
        for package in row.get("Packages", [])
        if package.get("Name") == "github.com/go-jose/go-jose/v3"
        and package.get("Version") == "v3.0.5"
        and package.get("ID") == "github.com/go-jose/go-jose/v3@v3.0.5"
    ]
    if len(witness) != 1 or len(official_packages) != 1:
        raise ValueError("Caddy official vulnerable positive witness missing")
    for subject in ("candidate", "official"):
        if any(
            row.get("Secrets") or row.get("Class") == "secret"
            for row in reports[subject + "-full"]["Results"]
        ):
            raise ValueError("Caddy unexpected actual secret report")
    secret_rows = [row for row in reports["secret-full"]["Results"] if row.get("Class") == "secret"]
    if (
        len(secret_rows) != 1
        or set(secret_rows[0]) != {"Target", "Class", "Secrets"}
        or secret_rows[0]["Target"] != "/credentials.txt"
    ):
        raise ValueError("Caddy exact synthetic secret result required")
    findings = secret_rows[0]["Secrets"]
    if not isinstance(findings, list) or len(findings) != 1:
        raise ValueError("Caddy exact synthetic secret finding required")
    secret = findings[0]
    masked = "GITHUB_PAT=" + "*" * 40
    expected_secret = {
        "RuleID": "github-pat",
        "Category": "GitHub",
        "Severity": "CRITICAL",
        "Title": "GitHub Personal Access Token",
        "StartLine": 1,
        "EndLine": 1,
        "Code": {
            "Lines": [
                {
                    "Number": 1,
                    "Content": masked,
                    "IsCause": True,
                    "Annotation": "",
                    "Truncated": False,
                    "Highlighted": masked,
                    "FirstCause": True,
                    "LastCause": True,
                },
                {
                    "Number": 2,
                    "Content": "",
                    "IsCause": False,
                    "Annotation": "",
                    "Truncated": False,
                    "FirstCause": False,
                    "LastCause": False,
                },
            ]
        },
        "Match": masked,
        "Offset": 11,
        "Layer": secret.get("Layer"),
    }
    parent_layers, child_layers = controls["parent_layers"], controls["child_layers"]
    if (
        not isinstance(parent_layers, list)
        or not isinstance(child_layers, list)
        or len(child_layers) != len(parent_layers) + 1
        or child_layers[:-1] != parent_layers
    ):
        raise ValueError("Caddy secret child layer lineage")
    layer = secret.get("Layer")
    if (
        secret != expected_secret
        or not isinstance(layer, dict)
        or set(layer) not in ({"DiffID", "CreatedBy"}, {"Digest", "DiffID", "CreatedBy"})
        or layer["DiffID"] != child_layers[-1]
        or (
            "Digest" in layer
            and not (
                isinstance(layer["Digest"], str)
                and re.fullmatch(r"sha256:[0-9a-f]{64}", layer["Digest"])
            )
        )
        or layer["CreatedBy"] != "caddy run --config /etc/caddy/Caddyfile --adapter caddyfile"
    ):
        raise ValueError("Caddy synthetic secret contents or layer differ")
    if "Digest" not in layer:
        _validate_caddy_local_control_layers(reports, controls)
    else:
        for stage in ("secret-full", "secret-HC"):
            metadata = reports[stage]["Metadata"]
            if "Layers" in metadata:
                descriptors = metadata["Layers"]
                if (
                    not isinstance(descriptors, list)
                    or not descriptors
                    or not isinstance(descriptors[-1], dict)
                ):
                    raise ValueError("Caddy compressed layer metadata malformed")
                final = descriptors[-1]
                if "Digest" in final and (
                    final["Digest"] != layer["Digest"] or final.get("DiffID") != layer["DiffID"]
                ):
                    raise ValueError("Caddy compressed finding contradicts native layer digest")
    if (
        controls["filesystem_delta"] != ["A /credentials.txt"]
        or controls["child_was_started"] is not False
    ):
        raise ValueError("Caddy secret child execution or filesystem delta")
    expected_fixture = (
        "GITHUB_PAT=" + "ghp_" + "012345678901234567890123456789abcdef" + "\n"
    ).encode()
    if controls["fixture_sha256"] != hashlib.sha256(expected_fixture).hexdigest():
        raise ValueError("Caddy synthetic fixture bytes differ")
    for subject, context in (
        ("candidate", "pulseplate-caddy"),
        ("secret", "pulseplate-caddy-control"),
    ):
        report = reports[subject + "-full"]
        artifact = (
            "sha256:"
            + hashlib.sha256(
                (controls["subjects"][subject] + ":index.docker.io/library/" + context).encode()
            ).hexdigest()
        )
        if report.get("ArtifactID") != artifact:
            raise ValueError("Caddy exact native ArtifactID context differs")
        for row in report["Results"]:
            for finding in row.get("Vulnerabilities", []):
                expected_fingerprint = (
                    "sha256:"
                    + hashlib.sha256(
                        (
                            artifact
                            + ":"
                            + row["Target"]
                            + ":"
                            + finding["PkgID"]
                            + ":"
                            + finding["VulnerabilityID"]
                        ).encode()
                    ).hexdigest()
                )
                if finding.get("Fingerprint") != expected_fingerprint:
                    raise ValueError("Caddy native vulnerability fingerprint differs")
    original, child = reports["candidate-full"], reports["secret-full"]
    expected_rows = copy.deepcopy(original["Results"])
    for row in expected_rows:
        if row["Class"] == "os-pkgs":
            if not row["Target"].startswith(original["ArtifactName"] + " "):
                raise ValueError("Caddy OS target prefix differs")
            row["Target"] = child["ArtifactName"] + row["Target"][len(original["ArtifactName"]) :]
        for finding in row.get("Vulnerabilities", []):
            finding["Fingerprint"] = (
                "sha256:"
                + hashlib.sha256(
                    (
                        child["ArtifactID"]
                        + ":"
                        + row["Target"]
                        + ":"
                        + finding["PkgID"]
                        + ":"
                        + finding["VulnerabilityID"]
                    ).encode()
                ).hexdigest()
            )
    if expected_rows != [row for row in child["Results"] if row.get("Class") != "secret"]:
        raise ValueError("Caddy secret child changed complete nonsecret inventory")
    return {
        "native_controls": "observed_exact_current_epoch",
        "subjects": subjects,
        "v3_scanner_comparability": "UNKNOWN",
        "reports": {name: value["sha256"] for name, value in observations.items()},
    }


def _terminal_owner_stage(
    api: Any, run: dict[str, Any], names: tuple[str, ...], *, executor: str, after: datetime | None
) -> tuple[dict[str, Any], ...]:
    from scripts.ci import prometheus_source_image as prom

    released, started = prom._owner_release_window(run)
    prom.require(
        run.get("status") == "completed"
        and run.get("conclusion") == "success"
        and run.get("head_sha") == executor
        and released <= started
        and (after is None or after < released),
        "pre_send_terminal_original",
    )
    jobs = prom._owner_stage_jobs(api, run["id"])
    observed = []
    for name in names:
        matches = [j for j in jobs if j.get("name") == name]
        prom.require(len(matches) == 1, "pre_send_required_job")
        job = matches[0]
        prom.require(
            type(job.get("id")) is int
            and job["id"] > 0
            and job["run_id"] == run["id"]
            and type(job.get("run_attempt")) is int
            and job["run_attempt"] == 1
            and job.get("head_sha") == executor
            and job.get("status") == "completed"
            and job.get("conclusion") == "success"
            and started
            <= prom._owner_stage_time(job.get("started_at"))
            <= prom._owner_stage_time(job.get("completed_at")),
            "pre_send_required_job",
        )
        observed.append(
            {
                field: job[field]
                for field in ("id", "run_id", "name", "started_at", "completed_at", "head_sha")
            }
        )
    return tuple(observed)


def _pre_send_observation(api: Any, scope: dict[str, str], stage: str) -> dict[str, Any]:
    from scripts.ci import prometheus_source_image as prom

    n = {k: scope[k] for k in ("pr", "base", "control", "p0", "source", "source_digest")}
    prefix = "/repos/" + prom.GHCR_REPOSITORY
    pr = prom.authenticate_pr_source(api, int(n["pr"]), n["p0"], n["source"], scope["source_ref"])
    workflow = api.json(prefix + "/actions/workflows/build.yml")
    prom.exact_data([workflow["id"], workflow["path"]], [199904435, ".github/workflows/build.yml"])
    prior = "tool" if stage == "qualification" else "qualification"
    runs = prom._owner_original_stages(api, n, prior, scope["executor_ref"], pr["created_at"])
    material_paths = (*prom.PRODUCER_FILES, prom.MANIFEST_PATH)
    zero, one = (api.source_files(n[k], material_paths) for k in ("p0", "source"))

    def digest(blobs: dict[str, bytes]) -> str:
        return hashlib.sha256(
            prom.canonical_data(
                {p: {"bytes": len(v), "sha256": prom.sha(v)} for p, v in blobs.items()}
            )
        ).hexdigest()

    prom.exact_data(digest(one), n["source_digest"])
    otel147 = int(n["pr"]) == prom.OWNER_2507_PR
    xnet064 = int(n["pr"]) == prom.OWNER_2508_PR
    bootstrap = int(n["pr"]) == prom.OWNER_BOOTSTRAP_PR
    branch_executor = bootstrap or xnet064 or otel147
    if otel147:
        prom.verify_owner_2507_bootstrap(api, n["control"], n["p0"])
    elif xnet064:
        prom.verify_owner_2508_bootstrap(api, n["control"], n["p0"])
    elif bootstrap:
        prom.require(n["p0"] != prom.OWNER_FIRST_P0, "pre_send_corrected_preparation")
        prom.verify_owner_corrected_bootstrap(api, n["control"], n["p0"])
    hosted = api.source_files(scope["executor_head"], prom.PRODUCER_FILES)
    prom.exact_data(hosted, {p: one[p] for p in prom.PRODUCER_FILES})
    prom._owner_phase_edge(
        api, n["p0"], n["source"], {prom.MANIFEST_PATH}, allow_owner_ref=branch_executor
    )
    prom.exact_data({p: zero[p] for p in prom.PRODUCER_FILES}, hosted)
    manifest = prom.one_object(one[prom.MANIFEST_PATH])
    compress_fixed = bootstrap and prom._owner_compress_control(api, n["control"])
    prepared: dict[str, Any] = {
        "schema": prom.IMAGE_SCHEMA,
        "phase": "source_prepared",
        "inputs": prom.declared_inputs(
            compress_fixed=compress_fixed,
            xnet064=xnet064,
            otel147=otel147,
            compiler_artifact=prom.PREVIOUS_GO if bootstrap else prom.CURRENT_GO,
        ),
        "selection": None,
        "candidate": None,
    }
    prom.exact_data(prepared, prom.one_object(zero[prom.MANIFEST_PATH]))
    retained = manifest["inputs"]["oras"]["retained"]
    prom.validate_tool_coordinates(retained)
    prepared["inputs"]["oras"]["retained"] = retained
    prom.exact_data(prepared, manifest)
    tool = prom._owner_execution(retained, "tool")
    prom.require(tool is not None, "pre_send_tool_nomination")
    if tool is None:
        raise ValueError("pre_send_tool_nomination")
    prom.exact_data(tool["nomination"], {**n, "source": n["p0"], "source_digest": digest(zero)})
    prom.exact_data(retained["run_id"], runs["tool"]["id"])
    prom._verified_owner_original(runs["tool"], retained, "tool")
    tool_head = n["p0"] if branch_executor else n["control"]
    prom.exact_data(
        [tool["executor_head"], tool["executor_ref"]], [tool_head, scope["executor_ref"]]
    )
    meta = prom._read_artifact_metadata(
        api, retained["artifact_id"], expected_run=runs["tool"]["id"], expected_head=tool_head
    )
    url = f"https://api.github.com{prefix}/actions/artifacts/{retained['artifact_id']}"
    prom.exact_data(
        [
            meta["name"],
            meta["digest"],
            meta["url"],
            meta["archive_download_url"],
            meta["workflow_run"]["head_branch"],
        ],
        [
            retained["artifact_name"],
            retained["artifact_digest"],
            url,
            url + "/zip",
            scope["executor_ref"].removeprefix("refs/heads/"),
        ],
    )
    _, historical_end = prom._owner_historical_jobs(runs)
    jobs = _terminal_owner_stage(
        api,
        runs["tool"],
        (prom.OWNER_PRODUCER_STAGES["tool"][1],),
        executor=tool_head,
        after=historical_end,
    )
    if stage == "pair":
        jobs += _terminal_owner_stage(
            api,
            runs["qualification"],
            (prom.OWNER_PRODUCER_STAGES["qualification"][1], prom.P062_COMPANION),
            executor=scope["executor_head"],
            after=prom._owner_stage_time(jobs[0]["completed_at"]),
        )
    prom.require(
        all(
            prom._owner_stage_time(job["completed_at"])
            < datetime.now(timezone.utc).replace(microsecond=0)
            for job in jobs
        ),
        "pre_send_later_UTC_second",
    )
    historical = {item.stage for item in prom._owner_historical_tools()}
    if otel147:
        historical.update(f"spent_{rid}" for rid in prom._OWNER_2507_SPENT)
    return {
        "jobs": list(jobs),
        "retained_tool": {"id": meta["id"], "digest": meta["digest"]},
        "originals": {s: r["id"] for s, r in runs.items()},
        "release_clocks": {
            stage: [run["listed_created_at"], run["created_at"], run["run_started_at"]]
            for stage, run in runs.items()
            if "listed_created_at" in run
        },
        "historical_jobs": {
            name: row["historical_job"] for name, row in runs.items() if name in historical
        },
    }


def _pre_send_control_imports(root: Path, interpreter: Path) -> None:
    """Admit the verified operator checkout before importing any project module."""
    if (
        not sys.flags.isolated
        or not sys.flags.no_site
        or not root.is_absolute()
        or not interpreter.is_absolute()
        or Path(sys.executable) != interpreter
        or root != root.resolve(strict=True)
        or Path.cwd() != root
        or Path(__file__).resolve(strict=True)
        != root / "scripts/ci/check_docker_runtime_dependency_surface.py"
    ):
        raise ValueError("pre_send_verified_control_required")
    # -I -S keeps cwd, PYTHONPATH, site packages and startup customizations out.
    # Only this independently verified root is added after the interpreter's stdlib.
    sys.path.append(str(root))


def owner_pre_send(argv: list[str]) -> int:
    """Perform a bounded read-only prerequisite check before emitting public Q or B operands."""
    parser = argparse.ArgumentParser(prog="owner-pre-send", allow_abbrev=False)
    parser.add_argument("--stage", choices=("qualification", "pair"), required=True)
    parser.add_argument("--pr", required=True)
    parser.add_argument("--binding", required=True)
    parser.add_argument("--source-ref", required=True)
    parser.add_argument("--work-dir", required=True, type=Path)
    parser.add_argument("--control-root", required=True, type=Path)
    parser.add_argument("--control-python", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        _pre_send_control_imports(args.control_root, args.control_python)
    except (ValueError, OSError) as exc:
        print("Owner pre-send stopped: " + str(exc), file=sys.stderr)
        return 1
    from scripts.ci import prometheus_source_image as prom

    try:
        prom.fresh_directory(args.work_dir)

        def scope(label: str) -> dict[str, str]:
            result: dict[str, str] = prom.preflight_owner_nomination(
                args.work_dir / label,
                360,
                30,
                pr=args.pr,
                binding=args.binding,
                purpose=args.stage,
                source_ref=args.source_ref,
            )
            return result

        initial = scope("preflight")
        evidence = args.work_dir / "evidence"
        prom.fresh_directory(evidence)
        api = prom.GitHubRead(
            args.work_dir / "GitHub-private", evidence, time.monotonic() + 360, 30
        )
        try:
            read = prom._OwnerStageRead(api)
            first = _pre_send_observation(read, initial, args.stage)
            final = _pre_send_observation(read, initial, args.stage)
            prom.exact_data(first, final)
        finally:
            api.close()
        prom.exact_data(scope("final-preflight"), initial)
        inputs = {
            "mode": prom.OWNER_PRODUCER_STAGES[args.stage][0],
            "prometheus_pr": args.pr,
            "prometheus_control": initial["control"],
            "prometheus_source": initial["source"],
            "prometheus_binding": args.binding,
            "prometheus_module_action": (
                {
                    prom.OWNER_2507_PR: "otel147-replay",
                    prom.OWNER_2508_PR: "xnet064-replay",
                }.get(int(args.pr), "xnet062-replay")
                if args.stage == "qualification"
                else "unchanged"
            ),
        }
        print(
            json.dumps(
                {"ref": initial["executor_ref"], "inputs": inputs, "observed": final},
                sort_keys=True,
            )
        )
        return 0
    except (ValueError, RuntimeError, OSError, KeyError, TypeError) as exc:
        print(
            "Owner pre-send stopped: " + (prom.diagnostic_code(exc) or type(exc).__name__),
            file=sys.stderr,
        )
        return 1


# Exact CD bytes after the recovery job. Only the reviewed staging policy
# preparation differs. A different digest or a missing edit blocks admission.
_BACKEND_SCAN_SUFFIX = (
    "2241d7709f8ada2c686beb0043391306dd9240764defcaa5c5a5d384ec7af1f9",  # pragma: allowlist secret - public workflow digest
    "1fbc29d9f263f91b298bf336564ccb625f9a43bd030b5c8e2dafd8440e58d8ce",  # pragma: allowlist secret - public workflow digest
)


def _staging_policy_change(before: bytes, after: bytes) -> bool:
    return (
        hashlib.sha256(before).hexdigest(),
        hashlib.sha256(after).hexdigest(),
    ) == _BACKEND_SCAN_SUFFIX


# Trivy's Rego input is one finding. Only the backend scanner control can
# qualify its final image. No other job receives an enabled copy.
_BACKEND_REGISTRY = "ghcr.io/katsiarynakavaleuskaya/pulseplate"
_BACKEND_ID = re.compile(r"sha256:[0-9a-f]{64}")


def _backend_build_job() -> bool:
    return (
        os.environ.get("GITHUB_ACTIONS") == "true"
        and os.environ.get("GITHUB_JOB") in {"build", "publish"}
        and os.environ.get("GITHUB_WORKFLOW_REF", "").startswith(
            f"{CADDY_REPOSITORY}/.github/workflows/build.yml@"
        )
    )


def _backend_image_id(image: str, *, staging: bool) -> str:
    env = os.environ
    job = env.get("GITHUB_JOB")
    revision = env.get("GITHUB_SHA", "")
    workflow = "cd" if staging else "build"
    ref = env.get("GITHUB_REF", "")
    if (
        env.get("GITHUB_ACTIONS") != "true"
        or env.get("GITHUB_REPOSITORY_ID") != "1043311030"
        or env.get("GITHUB_REPOSITORY") != CADDY_REPOSITORY
        or not re.fullmatch(r"[0-9a-f]{40}", revision)
        or not ref.startswith("refs/")
        or env.get("GITHUB_WORKFLOW_REF")
        != f"{CADDY_REPOSITORY}/.github/workflows/{workflow}.yml@{ref}"
        or job not in ({"build"} if staging else {"build", "publish"})
    ):
        raise ValueError("Backend workflow identity differs")
    if staging:
        digest = env.get("BACKEND_DIGEST", "")
        if not _BACKEND_ID.fullmatch(digest) or image != env.get("BACKEND_REF"):
            raise ValueError("Backend image reference is not the selected staging digest")
        expected = f"{_BACKEND_REGISTRY}@{digest}"
    else:
        expected = "pulseplate:test" if job == "build" else f"{_BACKEND_REGISTRY}:sha-{revision}"
    if image != expected:
        raise ValueError("Backend image reference differs")
    rows = json.loads(_run_docker(["image", "inspect", image]).stdout)
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        raise ValueError("Backend image identity is ambiguous")
    row = rows[0]
    image_id = row.get("Id")
    if (
        not isinstance(image_id, str)
        or not _BACKEND_ID.fullmatch(image_id)
        or (row.get("Os"), row.get("Architecture")) != ("linux", "amd64")
    ):
        raise ValueError("Backend image identity or platform differs")
    if staging or job == "publish":
        config = row.get("Config")
        labels = config.get("Labels") if isinstance(config, dict) else None
        if (
            not isinstance(labels, dict)
            or labels.get("org.opencontainers.image.revision") != revision
        ):
            raise ValueError("Backend image identity has a different revision")
        if staging and (
            not isinstance(row.get("RepoDigests"), list) or image not in row["RepoDigests"]
        ):
            raise ValueError("Backend image identity lacks the selected registry digest")
    else:
        run, attempt = env.get("GITHUB_RUN_ID", ""), env.get("GITHUB_RUN_ATTEMPT", "")
        if not all(re.fullmatch(r"[1-9][0-9]{0,18}", v) for v in (run, attempt)):
            raise ValueError("Backend native export coordinates differ")
        path = Path(env["RUNNER_TEMP"]) / f"backend-native-images-{run}-{attempt}" / "origin.json"
        if path.is_symlink() or not path.is_file():
            raise ValueError("Backend native export missing")
        origin = json.loads(path.read_bytes())
        if (
            not isinstance(origin, dict)
            or origin.get("repository_id") != 1043311030
            or origin.get("repository") != CADDY_REPOSITORY
            or origin.get("job") != job
            or origin.get("source_head") != revision
            or origin.get("source_ref") != ref
            or str(origin.get("run_id")) != run
            or str(origin.get("run_attempt")) != attempt
            or origin.get("images", {}).get("production", {}).get("image_config_id") != image_id
        ):
            raise ValueError("Backend native export differs from the image")
    return image_id


def _check_backend_source_absence(image_id: str) -> bool:
    """Require source absence and independently qualify the exact glibc environment."""
    if not _BACKEND_ID.fullmatch(image_id):
        raise ValueError("Backend image identity required")
    probe = r"""
if command -v dpkg-source >/dev/null 2>&1; then exit 1; fi
for path in /usr/bin/dpkg-source /usr/local/bin/dpkg-source \
    /usr/share/perl5/Dpkg/Source /usr/share/perl5/Dpkg/Source/Package/V3/Quilt.pm; do
    if [ -e "$path" ] || [ -L "$path" ]; then exit 1; fi
done
export LC_ALL=C
/usr/bin/dpkg-query -W -f='${Package}\t${Version}\t${Architecture}\t${Status}\n'
printf '%s\n' '--locales--'
exec /usr/bin/locale -a
"""
    result = _run_docker(
        [
            "run",
            "--rm",
            "--pull=never",
            "--network=none",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--entrypoint=/bin/sh",
            image_id,
            "-ec",
            probe,
        ]
    )
    inventory, marker, locale_output = result.stdout.partition("\n--locales--\n")
    locales = locale_output.splitlines()
    if (
        not marker
        or not locales
        or len(set(locales)) != len(locales)
        or any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@-]*", value) for value in locales)
    ):
        raise ValueError("Backend locale inventory malformed")
    packages: dict[str, tuple[str, str, str]] = {}
    for line in inventory.splitlines():
        fields = line.split("\t")
        if len(fields) != 4:
            raise ValueError("Backend source packages inventory malformed")
        name, version, architecture, status = fields
        if (
            not re.fullmatch(r"[a-z0-9][a-z0-9+.-]+", name)
            or not re.fullmatch(r"[0-9][A-Za-z0-9.+:~-]*", version)
            or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", architecture)
            or not re.fullmatch(
                r"(unknown|install|hold|deinstall|purge) (ok|reinstreq) "
                r"(not-installed|config-files|half-installed|unpacked|half-configured|"
                r"triggers-awaited|triggers-pending|installed)",
                status,
            )
            or name in packages
        ):
            raise ValueError("Backend source packages inventory malformed")
        packages[name] = (version, architecture, status)
    if "dpkg" not in packages or packages.keys() & {"dpkg-dev", "libdpkg-perl"}:
        raise ValueError("Backend source packages present or inventory missing")
    return set(locales) == {"C", "C.utf8", "POSIX"} and all(
        packages.get(name) == ("2.36-9+deb12u15", "amd64", "install ok installed")
        for name in ("libc6", "libc-bin")
    )


def _backend_scan_record() -> Path:
    return Path(os.environ["RUNNER_TEMP"]) / "pulseplate-backend-trivy.config-id"


def _prepare_backend_policy(image: str, *, staging: bool = False) -> None:
    from scripts.ci import check_trivy_ignore_policy_native as policy

    shared = Path("trivy/ignore-policy.rego")
    scan = Path(".trivy-ignore-policy.rego")
    policy._verify_policy_copy(shared, scan)
    image_id = _backend_image_id(image, staging=staging)
    glibc = _check_backend_source_absence(image_id)
    if _backend_image_id(image, staging=staging) != image_id:
        raise ValueError("Backend image identity changed during inspection")
    source = policy._policy_bytes(shared)
    if source == policy.RETIRED_POLICY:
        policy.verify_retired_policy(source)
        active = source
    else:
        active = policy.backend_policy_bytes(source, image_id, glibc=glibc)
    if not staging:
        with _backend_scan_record().open("x", encoding="ascii") as record:
            record.write(image_id + "\n" + hashlib.sha256(active).hexdigest())
    if active == source:
        return
    # Do not follow a replaced symlink or mutate the tracked policy through an alias.
    with tempfile.TemporaryDirectory(dir=scan.parent) as directory:
        candidate = Path(directory) / "backend.rego"
        candidate.write_bytes(active)
        candidate.replace(scan)


def _finish_backend_policy(image: str, report: dict[str, Any]) -> None:
    from scripts.ci import check_trivy_ignore_policy_native as policy

    scan = Path(".trivy-ignore-policy.rego")
    active = policy._policy_bytes(scan)
    # setup-trivy can remove its checkout under trivy/ on a cache miss.
    record = _backend_scan_record()
    image_id, _, fingerprint = policy._policy_bytes(record).decode("ascii").partition("\n")
    if not _BACKEND_ID.fullmatch(image_id) or hashlib.sha256(active).hexdigest() != fingerprint:
        raise ValueError("Backend scan binding differs")
    if active == policy.RETIRED_POLICY:
        policy.verify_retired_policy(active)
        shared = active
    else:
        shared = policy.recover_shared_policy(active)
        if policy.backend_policy_image_id(shared, active) != image_id:
            raise ValueError("Backend scan binding differs")
    if (
        not isinstance(report, dict)
        or report.get("ArtifactName") != image
        or not isinstance(report.get("Metadata"), dict)
        or report["Metadata"].get("ImageID") != image_id
        or _backend_image_id(image, staging=False) != image_id
    ):
        raise ValueError("Backend scan binding differs")
    record.unlink()
    if active != shared:
        scan.unlink()
        with scan.open("xb") as restored:
            restored.write(shared)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True, help="Docker image reference to inspect.")
    parser.add_argument(
        "--trivy-report",
        type=Path,
        help="Optional native Trivy JSON image report to bind before reporting runtime inventory.",
    )
    parser.add_argument(
        "--blocked-prefix",
        action="append",
        dest="blocked_prefixes",
        default=None,
        help="Additional blocked package prefix. May be passed multiple times.",
    )
    parser.add_argument(
        "--blocked-debian-package",
        action="append",
        dest="blocked_debian_packages",
        default=None,
        help="Exact Debian package name that must not exist in the production image. May be passed multiple times.",
    )
    parser.add_argument(
        "--blocked-debian-prefix",
        action="append",
        dest="blocked_debian_prefixes",
        default=None,
        help="Debian package-name prefix that must not exist in the production image. May be passed multiple times.",
    )
    parser.add_argument(
        "--output-json",
        type=Path,
        help="Optional path for writing the JSON result payload.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint."""

    arguments = sys.argv[1:] if argv is None else argv
    if arguments[:1] == ["owner-pre-send"]:
        return owner_pre_send(arguments[1:])
    staging_scan = len(arguments) == 2 and arguments[0] == "--prepare-staging-policy"
    if not __package__ and (staging_scan or _backend_build_job()):
        # Only the backend CLI needs the sibling policy module. Keep stdlib first.
        sys.path.append(str(Path(__file__).resolve().parents[2]))
    if staging_scan:
        _prepare_backend_policy(arguments[1], staging=True)
        return 0
    args = parse_args(argv)
    if args.trivy_report is not None:
        if _backend_build_job():
            _finish_backend_policy(
                args.image, _read_trivy_image_report(args.image, args.trivy_report)
            )
        else:
            validate_trivy_image_report(args.image, args.trivy_report)
    extra_blocked_prefixes = tuple(args.blocked_prefixes or ())
    blocked_prefixes = DEFAULT_BLOCKED_PREFIXES + extra_blocked_prefixes
    blocked_debian_packages = tuple(args.blocked_debian_packages or ())
    blocked_debian_prefixes = tuple(args.blocked_debian_prefixes or ())
    result = build_result(
        args.image,
        blocked_prefixes,
        blocked_debian_packages,
        blocked_debian_prefixes,
    )
    if result.passed and args.trivy_report is None and _backend_build_job():
        _prepare_backend_policy(args.image)
    payload = json.dumps(asdict(result), indent=2)

    if args.output_json is not None:
        args.output_json.write_text(payload + "\n", encoding="utf-8")

    stream = sys.stdout if result.passed else sys.stderr
    print(payload, file=stream)
    return 0 if result.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
