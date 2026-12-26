"""Guard tests for the Docker devcontainer foundation.

These tests verify that:
- Required devcontainer files exist
- No package-proxy secrets are baked into the devcontainer image
- Configuration values match project conventions
- Makefile exposes the required container-aware targets
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import struct
import sys
import zipfile

from datetime import date
from pathlib import Path

import pytest
import yaml
from scripts.ci import fetch_docker_source_artifacts as source_artifacts
from scripts.ci import install_locked_python_requirements as installer

REPO_ROOT = Path(__file__).resolve().parents[1]
DEVCONTAINER_DIR = REPO_ROOT / ".devcontainer"
SDK_SOURCE_NAMES = ("zlib", "ncurses", "openssl", "postgresql")


# ---------------------------------------------------------------------------
# File existence
# ---------------------------------------------------------------------------


def test_devcontainer_files_exist() -> None:
    """All three devcontainer foundation files must be present."""
    assert (DEVCONTAINER_DIR / "Dockerfile").is_file(), "Missing .devcontainer/Dockerfile"
    assert (
        DEVCONTAINER_DIR / "devcontainer.json"
    ).is_file(), "Missing .devcontainer/devcontainer.json"
    assert (
        DEVCONTAINER_DIR / "docker-compose.devcontainer.yml"
    ).is_file(), "Missing .devcontainer/docker-compose.devcontainer.yml"


# ---------------------------------------------------------------------------
# Security: no baked secrets in devcontainer Dockerfile
# ---------------------------------------------------------------------------


def test_devcontainer_dockerfile_does_not_bake_package_proxy_secrets() -> None:
    """Devcontainer Dockerfile must NOT contain proxy secrets or install deps
    in executable lines (ARG, ENV, RUN, COPY).  Comments are allowed."""
    text = (DEVCONTAINER_DIR / "Dockerfile").read_text(encoding="utf-8")

    forbidden_tokens = [
        "PULSEPLATE_PYTHON_INDEX_URL",
        "PULSEPLATE_PYTHON_TRUSTED_HOST",
        "pip install -r requirements",
        "pip-sync",
    ]

    executable_lines = [
        line for line in text.splitlines() if line.strip() and not line.strip().startswith("#")
    ]
    executable_text = "\n".join(executable_lines)

    for token in forbidden_tokens:
        assert token not in executable_text, (
            f"Devcontainer Dockerfile executable lines must not contain '{token}' — "
            "deps are installed at runtime via make devcontainer-bootstrap"
        )


def test_devcontainer_features_discover_only_the_real_dockerfile_stages() -> None:
    """Dev Containers CLI scans for FROM even inside RUN heredocs."""
    dockerfile = (DEVCONTAINER_DIR / "Dockerfile").read_text(encoding="utf-8")
    assert re.findall(r"^[\t ]*(FROM.*)", dockerfile, re.IGNORECASE | re.MULTILINE) == [
        "FROM ${DEVCONTAINER_NATIVE_SDK_IMAGE} AS native_sdk",
        "FROM mcr.microsoft.com/devcontainers/python:1-3.13-bookworm AS tooling",
        "FROM tooling AS devcontainer",
    ]


def test_devcontainer_dockerfile_has_no_build_args() -> None:
    """Devcontainer Dockerfile must not use ARG for secret-like values."""
    text = (DEVCONTAINER_DIR / "Dockerfile").read_text(encoding="utf-8")

    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("ARG ") and not stripped.startswith("ARG VARIANT"):
            # Allow ARG VARIANT for base image selection; block everything else
            assert (
                "INDEX_URL" not in stripped.upper()
            ), f"Devcontainer Dockerfile must not pass index URL as build arg: {stripped}"
            assert (
                "TRUSTED_HOST" not in stripped.upper()
            ), f"Devcontainer Dockerfile must not pass trusted host as build arg: {stripped}"


# ---------------------------------------------------------------------------
# devcontainer.json configuration
# ---------------------------------------------------------------------------


def test_devcontainer_json_configuration() -> None:
    """devcontainer.json must have correct workspace and user."""
    data = json.loads((DEVCONTAINER_DIR / "devcontainer.json").read_text(encoding="utf-8"))

    assert data["workspaceFolder"] == "/workspaces/PulsePlate"
    assert data["remoteUser"] == "vscode"


def test_devcontainer_json_does_not_auto_execute_workspace_bootstrap() -> None:
    """Host preparation and workspace bootstrap require an explicit user action."""
    data = json.loads((DEVCONTAINER_DIR / "devcontainer.json").read_text(encoding="utf-8"))

    assert "initializeCommand" not in data
    assert "postCreateCommand" not in data
    assert "onCreateCommand" not in data
    assert "updateContentCommand" not in data
    assert "postAttachCommand" not in data
    assert "overrideCommand" not in data
    assert data.get("postStartCommand") == (
        "git config --global --add safe.directory /workspaces/PulsePlate"
    )


def test_devcontainer_json_does_not_enable_host_docker_socket() -> None:
    """Default devcontainer must not expose the host Docker daemon."""
    data = json.loads((DEVCONTAINER_DIR / "devcontainer.json").read_text(encoding="utf-8"))

    features = data.get("features", {})
    assert "ghcr.io/devcontainers/features/docker-outside-of-docker:1" not in features
    assert "ghcr.io/devcontainers/features/docker-in-docker:2" not in features


def test_devcontainer_json_node_24_feature() -> None:
    """devcontainer.json must include Node 24 feature to match .nvmrc."""
    data = json.loads((DEVCONTAINER_DIR / "devcontainer.json").read_text(encoding="utf-8"))

    node_feature = data.get("features", {}).get("ghcr.io/devcontainers/features/node:1", {})
    assert (
        node_feature.get("version") == "24"
    ), "devcontainer.json must pin Node feature version to 24 (matching .nvmrc)"


def test_devcontainer_json_container_env_marker() -> None:
    """devcontainer.json must set PULSEPLATE_IN_CONTAINER=1."""
    data = json.loads((DEVCONTAINER_DIR / "devcontainer.json").read_text(encoding="utf-8"))

    env = data.get("containerEnv", {})
    assert (
        env.get("PULSEPLATE_IN_CONTAINER") == "1"
    ), "devcontainer.json must set PULSEPLATE_IN_CONTAINER=1 in containerEnv"


def test_devcontainer_json_container_env_forwards_only_safe_bootstrap_env() -> None:
    """Only safe bootstrap proxy env vars may use localEnv passthrough."""
    data = json.loads((DEVCONTAINER_DIR / "devcontainer.json").read_text(encoding="utf-8"))

    env = data.get("containerEnv", {})
    forbidden = {
        "SERVER_SALT",
        "APPLE_SHARED_SECRET",
        "EXPORT_TOKEN_SECRET",
        "PERPLEXITY_API_KEY",
        "DATABASE_URL",
        "POSTGRES_PASSWORD",
        "GITHUB_TOKEN",
        "GH_TOKEN",
    }
    assert forbidden.isdisjoint(env), "devcontainer.json must not forward app or CI secrets"
    assert env["PULSEPLATE_PYTHON_INDEX_URL"] == "${localEnv:PULSEPLATE_PYTHON_INDEX_URL}"
    assert env["PULSEPLATE_PYTHON_TRUSTED_HOST"] == ("${localEnv:PULSEPLATE_PYTHON_TRUSTED_HOST}")

    local_env_keys = {
        key
        for key, value in env.items()
        if isinstance(value, str) and value.startswith("${localEnv:")
    }
    assert local_env_keys == {
        "PULSEPLATE_PYTHON_INDEX_URL",
        "PULSEPLATE_PYTHON_TRUSTED_HOST",
    }


# ---------------------------------------------------------------------------
# Compose configuration
# ---------------------------------------------------------------------------


def test_devcontainer_compose_does_not_import_full_env_file() -> None:
    """Compose must not load the full application .env into the devcontainer."""
    data = yaml.safe_load(
        (DEVCONTAINER_DIR / "docker-compose.devcontainer.yml").read_text(encoding="utf-8")
    )
    service = data["services"]["devcontainer"]

    assert "env_file" not in service, "Devcontainer must not import ../.env wholesale"
    producer = data["services"]["native-sdk-artifacts"]
    checkout_sdk_image = (
        "pulseplate-sdk.invalid/native-checkout:"
        "local-${COMPOSE_PROJECT_NAME:?Compose project name required}"
    )
    assert (
        producer.get("image") == checkout_sdk_image
    ), "Checkout SDK producer must export its local image"
    assert service["build"].get("args") == {
        "DEVCONTAINER_NATIVE_SDK_IMAGE": checkout_sdk_image
    }, "Final devcontainer must consume the checkout SDK image"


def test_devcontainer_compose_forwards_only_bootstrap_proxy_env() -> None:
    """Only package-proxy env vars may be forwarded for manual bootstrap."""
    data = yaml.safe_load(
        (DEVCONTAINER_DIR / "docker-compose.devcontainer.yml").read_text(encoding="utf-8")
    )
    service = data["services"]["devcontainer"]

    env = service["environment"]
    forbidden = {
        "SERVER_SALT",
        "APPLE_SHARED_SECRET",
        "EXPORT_TOKEN_SECRET",
        "PERPLEXITY_API_KEY",
        "DATABASE_URL",
        "POSTGRES_PASSWORD",
    }
    assert forbidden.isdisjoint(env), "Devcontainer must not forward app secrets from .env"
    assert set(env) == {
        "PYTHONPATH",
        "PULSEPLATE_IN_CONTAINER",
        "PULSEPLATE_PYTHON_INDEX_URL",
        "PULSEPLATE_PYTHON_TRUSTED_HOST",
        "APP_ENV",
        "VIP_MODULE_ENABLED",
        "WATCHFILES_FORCE_POLLING",
    }
    assert env["PULSEPLATE_PYTHON_INDEX_URL"] == "${PULSEPLATE_PYTHON_INDEX_URL:-}"
    assert env["PULSEPLATE_PYTHON_TRUSTED_HOST"] == "${PULSEPLATE_PYTHON_TRUSTED_HOST:-}"


def test_devcontainer_compose_container_marker() -> None:
    """Compose must set PULSEPLATE_IN_CONTAINER=1 in environment."""
    data = yaml.safe_load(
        (DEVCONTAINER_DIR / "docker-compose.devcontainer.yml").read_text(encoding="utf-8")
    )
    service = data["services"]["devcontainer"]

    assert service["environment"]["PULSEPLATE_IN_CONTAINER"] == "1"


# ---------------------------------------------------------------------------
# Makefile targets
# ---------------------------------------------------------------------------


def test_makefile_exposes_devcontainer_targets_and_dev_python() -> None:
    """Makefile must define DEV_PYTHON and all devcontainer targets."""
    text = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")

    required = [
        "DEV_PYTHON ?=",
        "devcontainer-bootstrap:",
        "dc-up:",
        "dc-shell:",
        "dc-down:",
        "dc-smoke:",
    ]

    for token in required:
        assert token in text, f"Makefile must contain '{token}'"


def test_makefile_preserves_venv_target() -> None:
    """make venv must remain as fallback — never removed."""
    text = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")

    assert "venv:" in text, "Makefile must preserve 'venv:' target as fallback"
    assert "VENV_PYTHON ?=" in text, "Makefile must preserve VENV_PYTHON definition"


def test_devcontainer_sdk_artifacts_keep_source_build_and_auth_in_the_producer() -> None:
    config = yaml.safe_load((DEVCONTAINER_DIR / "docker-compose.devcontainer.yml").read_text())
    producer = config["services"]["native-sdk-artifacts"]
    consumer = config["services"]["devcontainer"]
    assert producer["platform"] == consumer["platform"] == "linux/amd64"
    assert producer["deploy"]["replicas"] == 0
    assert producer["build"]["target"] == "dev-bootstrap-sdk"
    assert producer["build"]["secrets"] == ["pp_py_index", "pp_netrc"]
    assert consumer["build"]["additional_contexts"] == {
        "native_sdk": "service:native-sdk-artifacts"
    }
    assert "secrets" not in consumer and "env_file" not in consumer
    assert "pulseplate-dev-venv:/workspaces/PulsePlate/.venv" in consumer["volumes"]
    assert all("docker.sock" not in mount for mount in consumer["volumes"])
    tooling = (DEVCONTAINER_DIR / "Dockerfile").read_text()
    assert "COPY --from=native_sdk /wheelhouse/ /opt/dev-wheelhouse/" in tooling
    assert "install -d -o vscode -g vscode /workspaces/PulsePlate/.venv" in tooling
    assert "chmod 755 /opt/dev-wheelhouse" in tooling
    assert "chmod 644 /opt/dev-wheelhouse/*.whl" in tooling
    dockerfile = (REPO_ROOT / "Dockerfile").read_text()
    acquisition = dockerfile.split(" AS dev-bootstrap-inputs\n", 1)[1].split("\nFROM ", 1)[0]
    assert (
        "COPY requirements.txt requirements-test.txt requirements-dev.txt constraints.txt /input/"
        in acquisition
    )
    assert "--test-requirements-file /input/requirements-test.txt" in acquisition
    assert "--install-test --install-dev" in acquisition
    assert 'index="${PULSEPLATE_PYTHON_INDEX_URL:-}"' in acquisition
    assert "--mount=type=secret,id=pp_py_index,required=false" in acquisition
    assert "--mount=type=secret,id=pp_netrc,required=false" in acquisition
    assert "--prefetch-only" in acquisition and "--psycopg-sdk /opt/psycopg-sdk" in acquisition
    assert "--build-psycopg-c" not in acquisition
    development = dockerfile.split("FROM runtime-base AS development", 1)[1]
    assert "COPY --from=dev-bootstrap-sdk /wheelhouse/ /opt/dev-wheelhouse/" in development
    assert "PULSEPLATE_BOOTSTRAP_WHEELHOUSE=" + "/opt/dev-wheelhouse" in development
    assert "chmod 755 /opt/dev-wheelhouse" in development
    assert "chmod 644 /opt/dev-wheelhouse/*.whl" in development
    makefile = (REPO_ROOT / "Makefile").read_text()
    assert "devcontainer-bootstrap: venv" in makefile
    assert "--consume-only" in makefile and "--require-virtualenv" in makefile
    assert "ln -sf" not in makefile.split("devcontainer-bootstrap:", 1)[1].split("dc-up:", 1)[0]
    for service in ("pulseplate", "pulseplate-dev"):
        root = yaml.safe_load((REPO_ROOT / "docker-compose.yaml").read_text())
        assert root["services"][service]["platform"] == "linux/amd64"


def test_direct_devcontainer_build_supplies_the_four_verified_sdk_archives() -> None:
    """A clean checkout provides the original SDK inputs before the native stage runs."""
    config = json.loads((DEVCONTAINER_DIR / "devcontainer.json").read_text())
    assert config["dockerComposeFile"] == ["docker-compose.source-inputs.yml"]
    source_config = yaml.safe_load((DEVCONTAINER_DIR / config["dockerComposeFile"][0]).read_text())
    base_config = yaml.safe_load((DEVCONTAINER_DIR / "docker-compose.devcontainer.yml").read_text())
    services = source_config["services"]
    assert set(services) == {
        "devcontainer",
        "sdk-source-downloads",
        "sdk-source-inputs",
        "native-sdk-artifacts",
    }
    project_suffix = "${COMPOSE_PROJECT_NAME:?Compose project name required}"
    images = {
        service: f"pulseplate-sdk.invalid/{name}:local-{project_suffix}"
        for service, name in (
            ("sdk-source-downloads", "downloads"),
            ("sdk-source-inputs", "verified"),
            ("native-sdk-artifacts", "native"),
        )
    }
    assert all(services[service]["image"] == image for service, image in images.items())
    assert services["devcontainer"] == {
        "extends": {"file": "docker-compose.devcontainer.yml", "service": "devcontainer"},
        "build": {"args": {"DEVCONTAINER_NATIVE_SDK_IMAGE": images["native-sdk-artifacts"]}},
    }
    assert base_config["services"]["devcontainer"]["build"]["additional_contexts"] == {
        "native_sdk": "service:native-sdk-artifacts"
    }
    assert source_config["secrets"] == {"pp_netrc": base_config["secrets"]["pp_netrc"]}
    assert source_config["volumes"] == base_config["volumes"]
    acquisition = services["sdk-source-downloads"]
    source = services["sdk-source-inputs"]
    for staged in (acquisition, source):
        assert set(staged) == {"image", "platform", "build", "deploy"}
        assert staged["platform"] == "linux/amd64" and staged["deploy"] == {"replicas": 0}
        assert staged["build"]["context"] == ".."
    assert set(acquisition["build"]) == {"context", "dockerfile_inline"}
    assert set(source["build"]) == {
        "context",
        "dockerfile_inline",
        "no_cache",
        "args",
        "additional_contexts",
    }
    assert source["build"]["args"] == {"SDK_SOURCE_DOWNLOADS_IMAGE": images["sdk-source-downloads"]}
    assert source["build"]["no_cache"] is True
    assert source["build"]["additional_contexts"] == {
        "sdk-downloads": "service:sdk-source-downloads"
    }
    assert not base_config["services"]["devcontainer"]["build"].get("no_cache")
    assert not services["native-sdk-artifacts"]["build"].get("no_cache")

    manifest = json.loads((REPO_ROOT / "scripts/ci/docker_source_artifacts.json").read_text())
    names = set(SDK_SOURCE_NAMES)
    filenames = {a["filename"] for a in manifest["artifacts"] if a["name"] in names}
    assert len(filenames) == len(names)
    dockerfile = (REPO_ROOT / "Dockerfile").read_text()
    sdk_base = re.search(r'^ARG PSYCOPG_SDK_PYTHON_IMAGE="([^"]+)"$', dockerfile, re.MULTILINE)
    assert sdk_base is not None
    download = acquisition["build"]["dockerfile_inline"].splitlines()
    tooling = (
        "COPY scripts/ci/docker_source_artifacts.json scripts/ci/fetch_docker_source_artifacts.py "
        "/tooling/scripts/ci/"
    )
    assert download[:3] == [
        f"FROM {sdk_base[1]} AS fetch",
        tooling,
        "RUN python -I - /tooling/scripts/ci/docker_source_artifacts.json /downloaded <<'PY'",
    ]
    assert download[-3:] == ["PY", "FROM scratch", "COPY --from=fetch /downloaded/ /input/native/"]
    offline = source["build"]["dockerfile_inline"].splitlines()
    assert offline[:6] == [
        "ARG SDK_SOURCE_DOWNLOADS_IMAGE=scratch",
        "FROM $${SDK_SOURCE_DOWNLOADS_IMAGE} AS sdk-downloads",
        f"FROM {sdk_base[1]} AS verify",
        tooling,
        "COPY --from=sdk-downloads /input/native/ /input/native/",
        "RUN --network=none python -I - /tooling/scripts/ci/docker_source_artifacts.json /input/native <<'PY'",
    ]
    assert offline[-3:] == [
        "PY",
        "FROM scratch",
        "COPY --from=verify /input/native/ /input/native/",
    ]

    assert "ARG SDK_SOURCE_ARCHIVES_IMAGE=sdk-checkout-source-archives" in dockerfile
    ordinary = dockerfile.split("FROM scratch AS sdk-checkout-source-archives\n", 1)[1].split(
        "\n\n", 1
    )[0]
    selector = "FROM ${SDK_SOURCE_ARCHIVES_IMAGE} AS sdk-source-archives"
    assert dockerfile.count(selector) == 1
    assert dockerfile.split(selector + "\n", 1)[1].startswith(
        "\nFROM ${PSYCOPG_SDK_PYTHON_IMAGE} AS native-builder"
    )
    tooling = (DEVCONTAINER_DIR / "Dockerfile").read_text()
    assert "ARG DEVCONTAINER_NATIVE_SDK_IMAGE=scratch" in tooling
    assert tooling.index("FROM ${DEVCONTAINER_NATIVE_SDK_IMAGE} AS native_sdk") < tooling.index(
        "FROM mcr.microsoft.com/devcontainers/python:1-3.13-bookworm AS tooling"
    )
    local_copy = shlex.split(ordinary.strip())
    assert local_copy[0] == "COPY" and local_copy[-1] == "/input/native/"
    assert sorted(local_copy[1:-1]) == sorted(f"build/docker-sources/{name}" for name in filenames)
    native = dockerfile.split(" AS native-builder\n", 1)[1].split("\nFROM ", 1)[0]
    assert (
        native.index("COPY --from=sdk-source-archives /input/native/ /input/native/")
        < native.index("validate_source_payload(record, payload)")
        < native.index("archive.extractall(")
    )

    # The credential-free proxy is already selected by the repository's dependency owner.
    proxy = yaml.safe_load((REPO_ROOT / ".github/dependabot.yml").read_text())["registries"][
        "python-index"
    ]["url"]
    base_sdk = base_config["services"]["native-sdk-artifacts"]
    assert services["native-sdk-artifacts"] == {
        **base_sdk,
        "image": images["native-sdk-artifacts"],
        "build": {
            **base_sdk["build"],
            "additional_contexts": {"sdk-source-archives": "service:sdk-source-inputs"},
            "args": {
                "SDK_SOURCE_ARCHIVES_IMAGE": images["sdk-source-inputs"],
                "PULSEPLATE_PYTHON_INDEX_URL": proxy,
            },
            "secrets": ["pp_netrc"],
        },
    }


def _write_sdk_admission_fixture(sdk: Path, wheelhouse: Path, native_root: Path) -> Path:
    """Synthetic data to exercise the genuine receipt and lock readers."""
    sdk.mkdir()
    wheelhouse.mkdir()
    target = installer._psycopg_sdk_target()
    filename = (
        f"psycopg_c-3.3.4-{target.python_tag}-{target.python_tag}-{target.wheel_platform}.whl"
    )
    wheel = sdk / filename
    elf = bytearray(64)
    elf[:7] = b"\x7fELF\x02\x01\x01"
    struct.pack_into("<HHI", elf, 16, 3, target.elf_machine, 1)
    struct.pack_into("<H", elf, 52, 64)
    elf.extend(b"libpq.so.5\x00")
    members = {f"psycopg_c/{name}.{target.soabi}.so": bytes(elf) for name in ("_psycopg", "pq")}
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("psycopg_c-3.3.4.dist-info/METADATA", "Name: psycopg-c\nVersion: 3.3.4\n")
        archive.writestr(
            "psycopg_c-3.3.4.dist-info/WHEEL",
            "Wheel-Version: 1.0\nRoot-Is-Purelib: false\n"
            f"Tag: {target.python_tag}-{target.python_tag}-{target.wheel_platform}\n",
        )
        for name, content in members.items():
            archive.writestr(name, content)
    libraries = native_root / "usr/local/lib"
    libraries.mkdir(parents=True)
    native = {}
    for name in ("libpq.so.5", "libssl.so.3", "libcrypto.so.3"):
        payload = f"test-library:{name}".encode()
        path = libraries / ("libpq.so.5.18" if name == "libpq.so.5" else name)
        path.write_bytes(payload)
        native[name] = hashlib.sha256(payload).hexdigest()
    (libraries / "libpq.so.5").symlink_to("libpq.so.5.18")
    parsed = installer.inspect_locked_wheel(
        wheel_path=wheel, expected_artifacts=frozenset({("psycopg-c", "3.3.4")})
    )
    (sdk / "psycopg-c-sdk.json").write_text(
        json.dumps(
            {
                "original_source_sha256": installer.PSYCOPG_C_SOURCE_SHA256,
                "original_members_sha256": installer.PSYCOPG_C_MEMBER_SHA256,
                "derived_members_sha256": installer.PSYCOPG_C_DERIVED_MEMBER_SHA256,
                "derived_pyproject_sha256": installer.PSYCOPG_C_DERIVED_PYPROJECT_SHA256,
                "python_tag": target.python_tag,
                "platform": target.wheel_platform,
                "filename": filename,
                "wheel_sha256": parsed.snapshot.digest,
                "metadata_sha256": parsed.metadata_digest,
                "extensions": {
                    name: hashlib.sha256(raw).hexdigest() for name, raw in members.items()
                },
                "build_wheels": {
                    name: artifact[1]
                    for name, artifact in installer.PSYCOPG_C_BUILD_ARTIFACTS.items()
                },
                "native_libraries": native,
            }
        )
    )
    shutil.copyfile(wheel, wheelhouse / filename)
    with zipfile.ZipFile(wheelhouse / "pgvector-1.0-py3-none-any.whl", "w") as archive:
        archive.writestr("pgvector-1.0.dist-info/METADATA", "Name: pgvector\nVersion: 1.0\n")
    with zipfile.ZipFile(wheelhouse / "example_lock-1.0-py3-none-any.whl", "w") as archive:
        archive.writestr(
            "example_lock-1.0.dist-info/METADATA", "Name: example-lock\nVersion: 1.0\n"
        )
    return wheel


@pytest.mark.parametrize(
    ("fault", "message"),
    [
        ("stale-receipt", "source, platform or interpreter binding mismatch"),
        ("wrong-sdk-wheel", "wheel/member/METADATA identity mismatch"),
        ("wrong-dso", "actual native library bytes differ from receipt"),
        ("missing-wheelhouse", "does not contain exactly the selected compiled artifacts"),
        ("missing-test-wheel", "does not contain exactly the selected compiled artifacts"),
        ("stale-wheelhouse", "unexpected wheel artifact"),
        ("different-wheelhouse-sdk", "Consumed Psycopg C differs from the admitted SDK wheel"),
    ],
)
def test_devcontainer_final_sdk_admission_rejects_stale_or_wrong_copied_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str, message: str
) -> None:
    target = next(
        target
        for target in installer.PSYCOPG_SDK_TARGETS
        if (target.machine, target.minor) == ("x86_64", 13)
    )
    # Use synthetic bytes, with only host ABI discovery replaced so this also runs on Mac.
    monkeypatch.setattr(installer, "_psycopg_sdk_target", lambda: target)
    root = tmp_path.resolve()
    sdk, wheelhouse, native = (root / name for name in ("sdk", "wheelhouse", "native"))
    wheel = _write_sdk_admission_fixture(sdk, wheelhouse, native)
    (root / "requirements.txt").write_text("psycopg-c==3.3.4\n")
    (root / "requirements-test.txt").write_text("pgvector==1.0\n")
    compiled_dev = root / "requirements-dev.txt"
    compiled_dev.write_text("example-lock==1.0\n")
    dockerfile = (DEVCONTAINER_DIR / "Dockerfile").read_text()
    marker = (
        "python3 -I - /tmp/pulseplate-sdk-admission /opt/psycopg-sdk /opt/dev-wheelhouse / <<'PY'\n"
    )
    assert dockerfile.count(marker) == 1
    phase = dockerfile[dockerfile.index("RUN --network=none") : dockerfile.index(marker)]
    assert all(
        f"source={name}," in phase
        for name in (
            "scripts/ci/install_locked_python_requirements.py",
            "requirements.txt",
            "requirements-test.txt",
            "requirements-dev.txt",
        )
    )
    assert dockerfile.index("COPY --from=native_sdk /wheelhouse/") < dockerfile.index(phase)
    program = compile(
        dockerfile.split(marker, 1)[1].split("\nPY\n", 1)[0], "<sdk-admission>", "exec"
    )
    monkeypatch.setattr(sys, "argv", ["-", str(root), str(sdk), str(wheelhouse), str(native)])
    monkeypatch.setattr(sys, "path", sys.path.copy())
    exec(program, {})  # Establish a passing complete baseline for each negative.

    if fault == "stale-receipt":
        receipt_path = sdk / "psycopg-c-sdk.json"
        receipt = json.loads(receipt_path.read_text())
        receipt["original_source_sha256"] = hashlib.sha256(b"older synthetic source").hexdigest()
        receipt_path.write_text(json.dumps(receipt))
    elif fault in ("wrong-sdk-wheel", "different-wheelhouse-sdk"):
        altered = wheel if fault == "wrong-sdk-wheel" else wheelhouse / wheel.name
        with zipfile.ZipFile(altered, "a") as archive:
            archive.writestr("psycopg_c/changed.txt", "different bytes at the same wheel filename")
    elif fault == "wrong-dso":
        (native / "usr/local/lib/libssl.so.3").write_bytes(b"not the receipt's DSO")
    elif fault == "missing-wheelhouse":
        (wheelhouse / "example_lock-1.0-py3-none-any.whl").unlink()
    elif fault == "missing-test-wheel":
        (wheelhouse / "pgvector-1.0-py3-none-any.whl").unlink()
    else:
        assert fault == "stale-wheelhouse"
        compiled_dev.write_text("example-lock==2.0\n")
    with pytest.raises(RuntimeError, match=message):
        exec(program, {})


def _sdk_source_program(service: str) -> str:
    config = yaml.safe_load((DEVCONTAINER_DIR / "docker-compose.source-inputs.yml").read_text())
    recipe = config["services"][service]["build"]["dockerfile_inline"]
    return recipe.split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0]


def _run_sdk_source_step(
    monkeypatch: pytest.MonkeyPatch, service: str, manifest: Path, directory: Path
) -> None:
    monkeypatch.setattr(sys, "argv", ["-", str(manifest), str(directory)])
    monkeypatch.setattr(sys, "path", sys.path.copy())
    exec(compile(_sdk_source_program(service), "<codespaces-sdk-source-step>", "exec"), {})


def test_devcontainer_source_step_admits_cold_and_warm_inputs_before_stale_rejection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise the staged selector with canonical date admission and synthetic writer bytes."""
    manifest = REPO_ROOT / "scripts/ci/docker_source_artifacts.json"
    review_by = date.fromisoformat(json.loads(manifest.read_text())["review_by"])
    observed_today = review_by
    cache = tmp_path / "downloads"
    events: list[tuple[str, str]] = []
    load = source_artifacts.load_manifest
    selected = {item.name: item for item in load(manifest, today=review_by)}
    expected = {selected[name].filename: name.encode() for name in SDK_SOURCE_NAMES}

    def load_manifest(path: Path) -> tuple[source_artifacts.DockerSourceArtifact, ...]:
        events.append(("admit", observed_today.isoformat()))
        return load(path, today=observed_today)

    def write_verified(artifact: source_artifacts.DockerSourceArtifact, directory: Path) -> Path:
        assert directory == cache
        directory.mkdir(exist_ok=True)
        path = directory / artifact.filename
        events.append(("fetch", artifact.name))
        path.write_bytes(expected[path.name])
        return path

    def validate(artifact: source_artifacts.DockerSourceArtifact, payload: bytes) -> None:
        events.append(("verify", artifact.name))
        assert payload == expected[artifact.filename]

    monkeypatch.setattr(source_artifacts, "load_manifest", load_manifest)
    monkeypatch.setattr(source_artifacts, "_write_verified_artifact", write_verified)
    monkeypatch.setattr(source_artifacts, "validate_source_payload", validate)
    _run_sdk_source_step(monkeypatch, "sdk-source-downloads", manifest, cache)
    assert events == [("admit", review_by.isoformat())] + [
        ("fetch", name) for name in SDK_SOURCE_NAMES
    ]
    for _ in range(2):
        events.clear()
        _run_sdk_source_step(monkeypatch, "sdk-source-inputs", manifest, cache)
        assert events == [("admit", review_by.isoformat())] + [
            ("verify", name) for name in SDK_SOURCE_NAMES
        ]
        assert {path.name: path.read_bytes() for path in cache.iterdir()} == expected
    observed_today = date.fromordinal(review_by.toordinal() + 1)
    events.clear()
    with pytest.raises(RuntimeError, match=f"review_by is stale: {review_by.isoformat()}"):
        _run_sdk_source_step(monkeypatch, "sdk-source-inputs", manifest, cache)
    assert events == [("admit", observed_today.isoformat())]
    assert {path.name: path.read_bytes() for path in cache.iterdir()} == expected


@pytest.mark.parametrize("fault", ("stale", "missing-sdk", "malformed-unselected"))
@pytest.mark.parametrize("service", ("sdk-source-downloads", "sdk-source-inputs"))
def test_devcontainer_source_step_rejects_incomplete_admission_before_the_writer(
    tmp_path: Path, fault: str, service: str
) -> None:
    canonical = REPO_ROOT / "scripts/ci"
    tooling = tmp_path / "tooling"
    staged = tooling / "scripts/ci"
    staged.mkdir(parents=True)
    shutil.copyfile(
        canonical / "fetch_docker_source_artifacts.py", staged / "fetch_docker_source_artifacts.py"
    )
    manifest = json.loads((canonical / "docker_source_artifacts.json").read_text())
    manifest["review_by"] = date.max.isoformat()
    cache = tmp_path / "sdk-source-cache"
    cache.mkdir()
    selected = next(row for row in manifest["artifacts"] if row["name"] == "zlib")
    warm_file = cache / selected["filename"]
    warm_file.write_bytes(b"sentinel: rejected admission must preserve this file")
    if fault == "stale":
        manifest["review_by"] = "2000-01-01"
        reason = "Docker source artifact manifest review_by is stale: 2000-01-01"
    elif fault == "missing-sdk":
        manifest["artifacts"] = [row for row in manifest["artifacts"] if row["name"] != "openssl"]
        reason = "Native SDK manifest is missing: openssl"
    else:
        unrelated = next(row for row in manifest["artifacts"] if row["name"] == "sqlite-autoconf")
        unrelated["url"] = None
        reason = "Docker source artifacts require non-empty name/version/filename/url fields."
    input_path = staged / "docker_source_artifacts.json"
    input_path.write_text(json.dumps(manifest))
    source = _sdk_source_program(service)
    assert source.count('"/tooling"') == 1
    source = source.replace('"/tooling"', repr(str(tooling)), 1)
    network_guard = (
        "import sys\n"
        "def deny_network(event, args):\n"
        "    if event in ('socket.connect', 'urllib.Request'):\n"
        "        raise RuntimeError('unexpected SDK download')\n"
        "sys.addaudithook(deny_network)\n"
    )
    rejected = subprocess.run(
        [sys.executable, "-I", "-", str(input_path), str(cache)],
        input=network_guard + source,
        cwd=tmp_path,
        env={"PATH": os.defpath, "HOME": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert rejected.returncode == 1
    assert rejected.stderr.splitlines()[-1] == f"RuntimeError: {reason}"
    assert not rejected.stdout and "unexpected SDK download" not in rejected.stderr
    assert list(cache.iterdir()) == [warm_file]
    assert warm_file.read_bytes() == b"sentinel: rejected admission must preserve this file"


@pytest.mark.parametrize(
    "fault,reason",
    (
        pytest.param("missing", "Native SDK download inventory differs", id="missing"),
        pytest.param("extra", "Native SDK download inventory differs", id="extra"),
        pytest.param("link", "Native SDK download must be a regular file: {filename}", id="link"),
        pytest.param("digest", "zlib SHA3 mismatch", id="digest"),
    ),
)
def test_devcontainer_source_step_rejects_invalid_downloads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str, reason: str
) -> None:
    manifest = REPO_ROOT / "scripts/ci/docker_source_artifacts.json"
    review_by = date.fromisoformat(json.loads(manifest.read_text())["review_by"])
    load = source_artifacts.load_manifest
    records = {item.name: item for item in load(manifest, today=review_by)}
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    payloads = {
        name: f"synthetic source archive for {name}\n".encode() for name in SDK_SOURCE_NAMES
    }
    for name, payload in payloads.items():
        (downloads / records[name].filename).write_bytes(payload)
    monkeypatch.setattr(source_artifacts, "load_manifest", lambda path: load(path, today=review_by))

    verified: list[str] = []

    def validate_synthetic(artifact: source_artifacts.DockerSourceArtifact, payload: bytes) -> None:
        assert artifact == records[artifact.name]
        assert payload == payloads[artifact.name]
        verified.append(artifact.name)

    if fault != "digest":
        monkeypatch.setattr(source_artifacts, "validate_source_payload", validate_synthetic)
        _run_sdk_source_step(monkeypatch, "sdk-source-inputs", manifest, downloads)
        assert verified == list(SDK_SOURCE_NAMES)
        verified.clear()

    first = downloads / records["zlib"].filename
    if fault == "missing":
        first.unlink()
    elif fault == "extra":
        (downloads / "extra.tar.gz").write_bytes(b"synthetic unrelated bytes")
    elif fault == "link":
        backing_file = tmp_path / first.name
        backing_file.write_bytes(payloads["zlib"])
        first.unlink()
        first.symlink_to(backing_file)
    elif fault == "digest":
        # The real validator rejects the deliberately corrupt first archive.
        first.write_bytes(b"intentionally corrupt zlib archive")
    with pytest.raises(RuntimeError) as rejected:
        _run_sdk_source_step(monkeypatch, "sdk-source-inputs", manifest, downloads)
    assert str(rejected.value) == reason.format(filename=first.name)
    assert verified == []


def test_root_development_consumes_prefetched_sdk_offline_and_provides_make() -> None:
    dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    development = dockerfile.split("FROM runtime-base AS development\n", 1)[1]
    install = development.split("RUN --network=none ", 1)[1].split("\n\n", 1)[0]
    assert shlex.split(install.replace("\\\n", "")) == [
        "/opt/venv/bin/python",
        "/tooling/scripts/ci/install_locked_python_requirements.py",
        "--python-executable",
        "/opt/venv/bin/python",
        "--requirements-file",
        "requirements.txt",
        "--test-requirements-file",
        "requirements-test.txt",
        "--dev-requirements-file",
        "requirements-dev.txt",
        "--guard-script",
        "/tooling/scripts/ci/check_python_startup_hooks.py",
        "--constraints-file",
        "constraints.txt",
        "--install-test",
        "--install-dev",
        "--psycopg-sdk",
        "/opt/psycopg-sdk",
        "--wheelhouse-dir",
        "/opt/dev-wheelhouse",
        "--consume-only",
        "--require-virtualenv",
    ]
    for forbidden in (
        "ARG ",
        "--mount=type=secret",
        "PULSEPLATE_PYTHON_INDEX_URL",
        "PULSEPLATE_PYTHON_TRUSTED_HOST",
        "/run/secrets",
        ".netrc",
        "--prefetch-only",
        "--build-psycopg-c",
    ):
        assert forbidden not in development
    tools = development.split("RUN apt-get update && apt-get install -y ", 1)[1].split(
        "&& rm -rf", 1
    )[0]
    assert shlex.split(tools.replace("\\\n", "")) == ["git", "make", "vim"]
    assert development.index("RUN --network=none") < development.index("USER pulseplate")
    assert development.index("apt-get install") < development.index("USER pulseplate")


@pytest.mark.parametrize("platform", ("Darwin", "Linux"))
def test_backend_shell_refusal_preserves_caller_and_has_no_venv_side_effect(
    tmp_path: Path, platform: str
) -> None:
    bash = shutil.which("bash")
    assert bash is not None
    uname = tmp_path / "uname"
    uname.write_text(f'#!/bin/sh\nif [ "$1" = -s ]; then echo {platform}; else echo x86_64; fi\n')
    uname.chmod(0o755)
    fixture = tmp_path / "repo"
    script = fixture / "scripts/dev_shell.sh"
    script.parent.mkdir(parents=True)
    script.write_text((REPO_ROOT / "scripts/dev_shell.sh").read_text(encoding="utf-8"))
    python = tmp_path / "python3"
    python.write_text("#!/bin/sh\necho unexpected-python > python-called\nexit 99\n")
    python.chmod(0o755)
    program = (
        "set +e +u; before=$(set +o); "
        f"source '{script}'; code=$?; after=$(set +o); "
        'if test $code -eq 1 && test "$before" = "$after" && '
        'test -z "${VIRTUAL_ENV:-}"; then echo caller-continues; else exit 2; fi'
    )
    result = subprocess.run(
        [bash, "-c", program],
        cwd=tmp_path,
        env={"PATH": str(tmp_path) + os.pathsep + os.defpath, "HOME": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0 and result.stdout.strip() == "caller-continues"
    assert not (fixture / ".venv").exists()
    assert not (tmp_path / "python-called").exists()


def _standalone_bootstrap_fixture(tmp_path: Path) -> tuple[Path, dict[str, str], Path]:
    """Exercise real shell/Make callers with isolated interpreter transport.

    Synthetic artifacts test caller handoff, not genuine SDK admission; the
    existing installer suite and native image proof own that separate check.
    """
    fixture = tmp_path / "repo"
    scripts = fixture / "scripts"
    (scripts / "ci").mkdir(parents=True)
    (fixture / ".venv").mkdir()  # A new named volume starts as an empty directory.
    (fixture / "Makefile").write_bytes((REPO_ROOT / "Makefile").read_bytes())
    (scripts / "dev_shell.sh").write_bytes((REPO_ROOT / "scripts/dev_shell.sh").read_bytes())
    (scripts / "setup_git_aliases.sh").write_text("#!/bin/sh\nexit 0\n")
    shutil.copyfile(
        REPO_ROOT / "scripts/ci/install_locked_python_requirements.py",
        scripts / "ci/install_locked_python_requirements.py",
    )
    (fixture / "requirements-test.txt").write_text("pgvector==1.0\n")
    (fixture / "constraints.txt").write_text("# synthetic caller input\n")
    control = tmp_path / "control"
    control.mkdir()
    uname = control / "uname"
    uname.write_text('#!/bin/sh\nif [ "$1" = -s ]; then echo Linux; else echo x86_64; fi\n')
    uname.chmod(0o755)
    python = control / "python3"
    python.write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, shlex, sys\n"
        "args = sys.argv[1:]\n"
        "with pathlib.Path(os.environ['CALLER_LOG']).open('a') as stream:\n"
        "    stream.write(json.dumps(args) + '\\n')\n"
        "if args[:2] == ['-m', 'venv']:\n"
        "    directory = pathlib.Path(args[2]); (directory / 'bin').mkdir(parents=True, exist_ok=True)\n"
        "    (directory / 'pyvenv.cfg').write_text('include-system-site-packages = false\\n')\n"
        "    executable = directory / 'bin/python'\n"
        "    executable.write_text(pathlib.Path(sys.argv[0]).read_text()); executable.chmod(0o755)\n"
        "    (directory / 'bin/activate').write_text('export VIRTUAL_ENV=' + shlex.quote(str(directory.resolve())) + '\\n'\n"
        "        'export PATH=\"$VIRTUAL_ENV/bin:$PATH\"\\n')\n"
        "elif args == ['scripts/ci/fetch_docker_source_artifacts.py']:\n"
        "    if not pathlib.Path(args[0]).is_file() or not pathlib.Path('scripts/ci/docker_source_artifacts.json').is_file(): raise SystemExit(6)\n"
        "elif args[:2] == ['-I', '-']:\n"
        "    sys.argv = args[1:]\n"
        "    exec(compile(sys.stdin.read(), '<dev-shell-probe>', 'exec'), {})\n"
        "elif args and args[0].endswith('install_locked_python_requirements.py'):\n"
        "    required = {'--install-test', '--install-dev', '--require-virtualenv', '--psycopg-sdk'}\n"
        "    offline = os.environ.get('CALLER_INSTALL_MODE', 'offline') == 'offline'\n"
        "    if offline: required.update({'--consume-only', '--wheelhouse-dir'})\n"
        "    if not required.issubset(args) or os.environ.get('PIP_REQUIRE_VIRTUALENV') != '1':\n"
        "        raise SystemExit(3)\n"
        "    if not offline and ({'--consume-only', '--wheelhouse-dir'} & set(args)): raise SystemExit(3)\n"
        "    if args[args.index('--psycopg-sdk') + 1] != os.environ['PULSEPLATE_PSYCOPG_C_SDK']: raise SystemExit(4)\n"
        "    if offline and args[args.index('--wheelhouse-dir') + 1] != os.environ['PULSEPLATE_BOOTSTRAP_WHEELHOUSE']: raise SystemExit(4)\n"
        "    if os.environ.get('CALLER_INSTALL_EXIT'): raise SystemExit(int(os.environ['CALLER_INSTALL_EXIT']))\n"
        "    if os.environ.get('CALLER_VECTOR_ALREADY_SATISFIED'):\n"
        "        from importlib.metadata import version\n"
        "        if version('pgvector') != os.environ['CALLER_VECTOR_VERSION']: raise SystemExit(7)\n"
        "        print('Requirement already satisfied: pgvector', file=sys.stderr)\n"
        "        raise SystemExit(0)\n"
        "    if os.environ.get('CALLER_VECTOR_VERSION'):\n"
        "        site = pathlib.Path(sys.argv[0]).parent\n"
        "        package = site / 'pgvector'\n"
        "        package.mkdir(exist_ok=True)\n"
        "        (package / '__init__.py').write_text('# synthetic package\\n')\n"
        "        (package / 'sqlalchemy.py').write_text('class VECTOR: pass\\n')\n"
        "        info = site / 'pgvector-1.0.dist-info'\n"
        "        info.mkdir(exist_ok=True)\n"
        "        (info / 'METADATA').write_text('Name: pgvector\\nVersion: ' + os.environ['CALLER_VECTOR_VERSION'] + '\\n')\n"
        "elif args[:2] != ['-m', 'pre_commit']:\n"
        "    raise SystemExit(5)\n"
    )
    python.chmod(0o755)
    sdk = tmp_path / "sdk"
    sdk.mkdir()
    (sdk / "psycopg-c-sdk.json").write_text("{}\n")
    wheelhouse = tmp_path / "wheelhouse"
    wheelhouse.mkdir()
    log = tmp_path / "caller-log.jsonl"
    environment = {
        "PATH": str(control) + os.pathsep + os.defpath,
        "HOME": str(tmp_path),
        "CALLER_LOG": str(log),
        "PULSEPLATE_PSYCOPG_C_SDK": str(sdk),
        "PULSEPLATE_BOOTSTRAP_WHEELHOUSE": str(wheelhouse),
    }
    return fixture, environment, log


@pytest.mark.parametrize("override_interpreter", (False, True))
def test_host_native_sources_prerequisite_hands_off_only_to_canonical_fetcher(
    tmp_path: Path, override_interpreter: bool
) -> None:
    """Exercise the explicit Make source transport used by dc-up on the host."""
    guide = (
        (REPO_ROOT / "CONTRIBUTING.md")
        .read_text()
        .split("### Dev Container (recommended)", 1)[1]
        .split("### Backend SDK bootstrap", 1)[0]
    )
    assert (
        guide.index("from a reviewed/trusted checkout")
        < guide.index("make docker-source-artifacts")
        < guide.index("make dc-up")
    )
    fixture, environment, log = _standalone_bootstrap_fixture(tmp_path)
    control = Path(environment["PATH"].split(os.pathsep)[0])
    (control / "uname").write_text(
        '#!/bin/sh\nif [ "$1" = -s ]; then echo Darwin; else echo arm64; fi\n'
    )
    for key in ("PULSEPLATE_PSYCOPG_C_SDK", "PULSEPLATE_BOOTSTRAP_WHEELHOUSE"):
        environment.pop(key)
    fetcher = "scripts/ci/fetch_docker_source_artifacts.py"
    manifest = "scripts/ci/docker_source_artifacts.json"
    for path in (fetcher, manifest):
        (fixture / path).write_bytes((REPO_ROOT / path).read_bytes())
    docker = control / "docker"
    docker.write_text("#!/bin/sh\necho unexpected-docker > docker-called\nexit 99\n")
    docker.chmod(0o755)
    assert not (fixture / "build").exists()
    assert not (fixture / ".venv/pyvenv.cfg").exists()
    make = shutil.which("make")
    assert make is not None
    argv = [make, "docker-source-artifacts"]
    if override_interpreter:
        argv.append("DEV_PYTHON=" + str(control / "python3"))
    result = subprocess.run(
        argv,
        cwd=fixture,
        env=environment,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert [json.loads(line) for line in log.read_text().splitlines()] == [[fetcher]]
    assert not (fixture / ".venv/pyvenv.cfg").exists()
    assert not (fixture / "docker-called").exists()
    # The synthetic interpreter records delegation only; it does not author source-verification truth.
    assert not (fixture / "build").exists()


@pytest.mark.parametrize("failure", (None, "missing-manifest", "fetch-error", "missing-python"))
def test_explicit_host_make_preparation_preserves_workspace_and_source_failure(
    tmp_path: Path, failure: str | None
) -> None:
    """Run the explicit host prerequisite with real Make and synthetic source transport."""
    fixture, environment, log = _standalone_bootstrap_fixture(tmp_path)
    workspace = tmp_path / "trusted checkout with spaces"
    fixture.rename(workspace)
    control = Path(environment["PATH"].split(os.pathsep)[0])
    # Keep only the actual Make parse-time host tools and the synthetic interpreter.
    # An explicit DEV_PYTHON=python3 must fail if that interpreter is missing.
    for name in ("cksum", "cut"):
        binary = shutil.which(name)
        assert binary is not None
        (control / name).symlink_to(binary)
    environment["PATH"] = str(control)
    for key in ("PULSEPLATE_PSYCOPG_C_SDK", "PULSEPLATE_BOOTSTRAP_WHEELHOUSE"):
        environment.pop(key)

    fetcher = "scripts/ci/fetch_docker_source_artifacts.py"
    manifest = "scripts/ci/docker_source_artifacts.json"
    (workspace / fetcher).write_bytes((REPO_ROOT / fetcher).read_bytes())
    if failure != "missing-manifest":
        (workspace / manifest).write_bytes((REPO_ROOT / manifest).read_bytes())
    venv_python = workspace / ".venv/bin/python"
    venv_python.parent.mkdir()
    venv_python.write_text("#!/bin/sh\necho unexpected-venv > venv-selected\nexit 88\n")
    venv_python.chmod(0o755)
    python = control / "python3"
    if failure == "missing-python":
        python.unlink()
    elif failure == "fetch-error":
        transport = python.read_text()
        branch = "elif args == ['scripts/ci/fetch_docker_source_artifacts.py']:\n"
        assert transport.count(branch) == 1
        python.write_text(transport.replace(branch, branch + "    raise SystemExit(7)\n", 1))

    make = shutil.which("make")
    assert make is not None
    argv = [make, "-C", str(workspace), "docker-source-artifacts", "DEV_PYTHON=python3"]
    for _ in range(2 if failure is None else 1):
        result = subprocess.run(
            argv,
            cwd=tmp_path,
            env=environment,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if failure is None:
            assert result.returncode == 0, result.stdout + result.stderr
        else:
            assert result.returncode != 0
            if failure == "missing-python":
                assert any(
                    line == "make: python3: No such file or directory"
                    or re.search(r"(?:^|: )python3: (?:[Cc]ommand )?not found$", line)
                    for line in result.stderr.splitlines()
                ), result.stderr
            else:
                expected_exit = 6 if failure == "missing-manifest" else 7
                assert f"docker-source-artifacts] Error {expected_exit}" in result.stderr
    calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    expected_calls = 0 if failure == "missing-python" else 2 if failure is None else 1
    assert calls == [[fetcher]] * expected_calls
    assert not (workspace / "venv-selected").exists()
    assert not (workspace / ".venv/pyvenv.cfg").exists()
    assert not (workspace / "build").exists()
    # This proves argv/delegation and failure propagation, not verified sources,
    # Codespaces host availability, repeated cache verification or a native build.


@pytest.mark.parametrize("target", ("venv", "devcontainer-bootstrap"))
def test_make_bootstrap_then_sync_selects_explicit_fresh_handoff(
    tmp_path: Path, target: str
) -> None:
    fixture, environment, log = _standalone_bootstrap_fixture(tmp_path)
    make = shutil.which("make")
    assert make is not None
    for command in (target, "venv-sync"):
        environment["CALLER_INSTALL_MODE"] = "fresh" if command == "venv-sync" else "offline"
        environment["PULSEPLATE_PYTHON_INDEX_URL"] = "https://packages.example/simple"
        result = subprocess.run(
            [make, command],
            cwd=fixture,
            env=environment,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr
    events = [json.loads(line) for line in log.read_text().splitlines()]
    assert sum(event[:2] == ["-m", "venv"] for event in events) == 1
    assert sum(event[0].endswith("install_locked_python_requirements.py") for event in events) == 2
    assert (fixture / ".venv/pyvenv.cfg").is_file()


@pytest.mark.parametrize("baked_wheelhouse", ("missing", "stale"))
def test_make_sync_selects_fresh_acquisition_without_mutating_baked_wheelhouse(
    tmp_path: Path, baked_wheelhouse: str
) -> None:
    """Real Make selects fresh canonical installer mode; this does not prove native SDK validity."""
    fixture, environment, log = _standalone_bootstrap_fixture(tmp_path)
    python = Path(environment["PATH"].split(os.pathsep)[0]) / "python3"
    venv = fixture / ".venv with spaces"
    subprocess.run([str(python), "-m", "venv", str(venv)], env=environment, check=True)
    log.unlink()
    wheelhouse = Path(environment["PULSEPLATE_BOOTSTRAP_WHEELHOUSE"])
    if baked_wheelhouse == "missing":
        wheelhouse.rmdir()
    else:
        (wheelhouse / "stale.whl").write_bytes(b"synthetic old baked wheel")
    environment.update(
        CALLER_INSTALL_MODE="fresh",
        PULSEPLATE_PYTHON_INDEX_URL="https://packages.example/simple",
    )
    make = shutil.which("make")
    assert make is not None
    result = subprocess.run(
        [make, "venv-sync", f"VENV_PYTHON={venv / 'bin/python'}"],
        cwd=fixture,
        env=environment,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    events = [json.loads(line) for line in log.read_text().splitlines()]
    assert len(events) == 1
    assert events[0][0] == "scripts/ci/install_locked_python_requirements.py"
    assert "--consume-only" not in events[0] and "--wheelhouse-dir" not in events[0]
    assert events[0][events[0].index("--python-executable") + 1] == str(venv / "bin/python")
    if baked_wheelhouse == "missing":
        assert not wheelhouse.exists()
    else:
        assert {p.name: p.read_bytes() for p in wheelhouse.iterdir()} == {
            "stale.whl": b"synthetic old baked wheel"
        }


@pytest.mark.parametrize("missing", ("SDK", "proxy", "existing-venv"))
def test_make_sync_prerequisites_fail_before_installer_effects(
    tmp_path: Path, missing: str
) -> None:
    fixture, environment, log = _standalone_bootstrap_fixture(tmp_path)
    python = Path(environment["PATH"].split(os.pathsep)[0]) / "python3"
    if missing != "existing-venv":
        subprocess.run(
            [str(python), "-m", "venv", str(fixture / ".venv")], env=environment, check=True
        )
        log.unlink()
    environment["CALLER_INSTALL_MODE"] = "fresh"
    environment["PULSEPLATE_PYTHON_INDEX_URL"] = "https://packages.example/simple"
    if missing == "SDK":
        environment.pop("PULSEPLATE_PSYCOPG_C_SDK")
    elif missing == "proxy":
        environment.pop("PULSEPLATE_PYTHON_INDEX_URL")
    venv_before = {
        p.relative_to(fixture / ".venv"): p.read_bytes()
        for p in (fixture / ".venv").rglob("*")
        if p.is_file()
    }
    make = shutil.which("make")
    assert make is not None
    result = subprocess.run(
        [make, "venv-sync"],
        cwd=fixture,
        env=environment,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode != 0
    assert not log.exists()
    assert {
        p.relative_to(fixture / ".venv"): p.read_bytes()
        for p in (fixture / ".venv").rglob("*")
        if p.is_file()
    } == venv_before
    assert ".venv refreshed" not in result.stdout


def test_make_sync_propagates_installer_error_without_success_message(tmp_path: Path) -> None:
    fixture, environment, log = _standalone_bootstrap_fixture(tmp_path)
    python = Path(environment["PATH"].split(os.pathsep)[0]) / "python3"
    subprocess.run([str(python), "-m", "venv", str(fixture / ".venv")], env=environment, check=True)
    log.unlink()
    environment.update(
        CALLER_INSTALL_MODE="fresh",
        CALLER_INSTALL_EXIT="7",
        PULSEPLATE_PYTHON_INDEX_URL="https://packages.example/simple",
    )
    make = shutil.which("make")
    assert make is not None
    result = subprocess.run(
        [make, "venv-sync"],
        cwd=fixture,
        env=environment,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode != 0
    assert len(log.read_text().splitlines()) == 1
    assert ".venv refreshed" not in result.stdout


@pytest.mark.parametrize(
    ("failure", "overrides"),
    [
        pytest.param(None, False, id="default"),
        pytest.param(None, True, id="explicit-project-compose-netrc"),
        pytest.param("sources", False, id="source-preparation-fails"),
        pytest.param("build", True, id="sdk-build-fails"),
        pytest.param("up", False, id="startup-fails"),
    ],
)
def test_dc_up_prepares_sdk_before_startup_with_scoped_compose_inputs(
    tmp_path: Path, failure: str | None, overrides: bool
) -> None:
    """Run the real Make recipes with synthetic source and Docker transports."""
    fixture, environment, log = _standalone_bootstrap_fixture(tmp_path)
    control = Path(environment["PATH"].split(os.pathsep)[0])
    fetcher = "scripts/ci/fetch_docker_source_artifacts.py"
    (fixture / fetcher).write_bytes((REPO_ROOT / fetcher).read_bytes())
    if failure != "sources":
        manifest = "scripts/ci/docker_source_artifacts.json"
        (fixture / manifest).write_bytes((REPO_ROOT / manifest).read_bytes())
    ambient = tmp_path / ".netrc"
    alternate = tmp_path / "_netrc"
    ambient_bytes = b"machine unrelated.example login fixture-user\n"
    ambient.write_bytes(ambient_bytes)
    alternate.write_bytes(ambient_bytes)
    explicit = tmp_path / "package-proxy.netrc"
    explicit.write_text("machine packages.example login fixture-user\n")
    explicit.chmod(0o400)
    docker = control / "docker"
    docker.write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, sys\n"
        "auth_keys = ('DOCKER_HOST', 'DOCKER_CONTEXT', 'DOCKER_CONFIG', 'COMPOSE_FILE', "
        "'COMPOSE_PROFILES', 'PIP_CONFIG_FILE', 'NETRC')\n"
        "record = {'argv': sys.argv[1:], "
        "'project': os.environ.get('COMPOSE_PROJECT_NAME'), "
        "'netrc_file': os.environ.get('PULSEPLATE_NATIVE_SDK_NETRC_FILE'), "
        "'auth_environment_keys': [key for key in auth_keys if key in os.environ]}\n"
        "with pathlib.Path(os.environ['CALLER_LOG']).open('a') as stream:\n"
        "    stream.write(json.dumps(record) + '\\n')\n"
        "if sys.argv[4] == os.environ['DOCKER_FAIL_STEP']: raise SystemExit(23)\n"
    )
    docker.chmod(0o755)
    compose_file = ".devcontainer/docker-compose.devcontainer.yml"
    environment.update(
        PULSEPLATE_PYTHON_INDEX_URL="https://packages.example/simple",
        DOCKER_FAIL_STEP=failure or "",
    )
    if overrides:
        compose_file = str(tmp_path / "selected compose.yml")
        environment.update(
            COMPOSE_PROJECT_NAME="selected-project",
            DEVCONTAINER_COMPOSE=compose_file,
            PULSEPLATE_NATIVE_SDK_NETRC_FILE=str(explicit),
        )
    make = shutil.which("make")
    assert make is not None
    result = subprocess.run(
        [make, "dc-up", "DEV_PYTHON=" + str(control / "python3")],
        cwd=fixture,
        env=environment,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    fetch_call, *docker_calls = (json.loads(line) for line in log.read_text().splitlines())
    assert fetch_call == [fetcher]
    commands = [
        ["compose", "-f", compose_file, "build", "native-sdk-artifacts"],
        ["compose", "-f", compose_file, "up", "-d", "--build", "devcontainer"],
    ]
    expected_argv = commands[: {"sources": 0, "build": 1}.get(failure, 2)]
    assert [call["argv"] for call in docker_calls] == expected_argv
    if failure is None:
        assert result.returncode == 0, result.stdout + result.stderr
    else:
        assert result.returncode != 0
        assert ("Error 6" if failure == "sources" else "Error 23") in result.stderr
    for call in docker_calls:
        assert call["netrc_file"] == (str(explicit) if overrides else "/dev/null")
        assert call["auth_environment_keys"] == []
    if docker_calls:
        project = docker_calls[0]["project"]
        assert all(call["project"] == project for call in docker_calls)
        if overrides:
            assert project == "selected-project"
        else:
            assert re.fullmatch(r"pulseplate-[0-9]+", project)
    assert ambient.read_bytes() == alternate.read_bytes() == ambient_bytes
    assert explicit.read_text() == "machine packages.example login fixture-user\n"
    assert not (fixture / "build").exists()


def test_source_backend_shell_initializes_existing_empty_volume_and_then_activates(
    tmp_path: Path,
) -> None:
    fixture, environment, log = _standalone_bootstrap_fixture(tmp_path)
    environment["CALLER_VECTOR_VERSION"] = "1.0"
    bash = shutil.which("bash")
    assert bash is not None
    program = (
        f"source {shlex.quote(str(fixture / 'scripts/dev_shell.sh'))}; "
        f"test \"$VIRTUAL_ENV\" = {shlex.quote(str(fixture / '.venv'))}; "
        "echo activated-from-empty-volume"
    )
    result = subprocess.run(
        [bash, "-c", program],
        cwd=fixture,
        env=environment,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "activated-from-empty-volume" in result.stdout
    events = [json.loads(line) for line in log.read_text().splitlines()]
    assert events[0] == ["-m", "venv", str(fixture / ".venv")]
    assert len(events) == 3 and events[1][0].endswith("install_locked_python_requirements.py")
    assert events[2][:2] == ["-I", "-"]


@pytest.mark.parametrize(
    "redirect", (".venv", ".venv/bin", ".venv/pyvenv.cfg", ".venv/bin/activate")
)
def test_backend_shell_refuses_redirected_paths_before_touching_external_environment(
    tmp_path: Path, redirect: str
) -> None:
    fixture, environment, log = _standalone_bootstrap_fixture(tmp_path)
    bash = shutil.which("bash")
    assert bash is not None
    venv = fixture / ".venv"
    (venv / "bin").mkdir()
    (venv / "pyvenv.cfg").write_text("include-system-site-packages = false\n")
    (venv / "bin/python").symlink_to(tmp_path / "control/python3")
    (venv / "bin/activate").write_text('echo activated > "$HOME/sentinel"\n')
    sentinel = tmp_path / "sentinel"
    sentinel.write_text("untouched\n")
    path = fixture / redirect
    external = tmp_path / "external"
    path.rename(external)
    path.symlink_to(external, target_is_directory=external.is_dir())

    result = subprocess.run(
        [bash, "-c", "source scripts/dev_shell.sh"],
        cwd=fixture,
        env=environment,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 1 and "Refusing redirected" in result.stderr
    assert not log.exists()
    assert sentinel.read_text() == "untouched\n"


@pytest.mark.parametrize("relocated", (False, True))
def test_backend_shell_checks_stale_activation_with_symlinked_interpreter(
    tmp_path: Path, relocated: bool
) -> None:
    fixture, environment, log = _standalone_bootstrap_fixture(tmp_path)
    bash = shutil.which("bash")
    assert bash is not None
    environment["CALLER_VECTOR_VERSION"] = "1.0"
    subprocess.run(
        [bash, "-c", "source scripts/dev_shell.sh"],
        cwd=fixture,
        env=environment,
        capture_output=True,
        timeout=15,
        check=True,
    )
    log.unlink()
    binary = fixture / ".venv/bin/python"
    binary.rename(binary.with_name("python3"))
    binary.symlink_to("python3")
    environment["VIRTUAL_ENV"] = str(fixture / ".venv")
    if relocated:
        binary.with_name("activate").write_text(
            'export VIRTUAL_ENV="$HOME/old"\nexport PATH="$VIRTUAL_ENV/bin:$PATH"\n'
        )
    program = (
        'before="$PATH"; if source scripts/dev_shell.sh; then '
        'test "$(command -v python)" = "$PWD/.venv/bin/python"; '
        'else test "$PATH" = "$before" && test -z "${VIRTUAL_ENV:-}" && exit 1; exit 2; fi'
    )
    result = subprocess.run(
        [bash, "-c", program],
        cwd=fixture,
        env=environment,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == int(relocated), result.stdout + result.stderr
    assert ("relocated environment" in result.stderr) is relocated
    assert json.loads(log.read_text())[:2] == ["-I", "-"]


@pytest.mark.parametrize(
    "state",
    (
        "current",
        "stale",
        "unimportable",
        "failed-repair",
        "already-satisfied",
        "missing-adapter",
        "missing-vector",
        "noncallable-vector",
    ),
)
def test_source_backend_shell_checks_warm_test_lock_before_activation(
    tmp_path: Path, state: str
) -> None:
    fixture, environment, log = _standalone_bootstrap_fixture(tmp_path)
    bash = shutil.which("bash")
    assert bash is not None
    environment["CALLER_VECTOR_VERSION"] = "1.0"
    command = [bash, "-c", "source scripts/dev_shell.sh"]

    def source_shell() -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            command, cwd=fixture, env=environment, capture_output=True, text=True, timeout=15
        )

    initial = source_shell()
    assert initial.returncode == 0, initial.stdout + initial.stderr
    log.unlink()
    site = fixture / ".venv/bin"
    package = site / "pgvector/__init__.py"
    adapter = site / "pgvector/sqlalchemy.py"
    already_satisfied = state in {
        "already-satisfied",
        "missing-adapter",
        "missing-vector",
        "noncallable-vector",
    }
    if state in ("stale", "failed-repair"):
        (fixture / "requirements-test.txt").write_text("pgvector==2.0\n")
        if state == "stale":
            environment["CALLER_VECTOR_VERSION"] = "2.0"
    elif state in ("unimportable", "already-satisfied"):
        package.write_text("raise ImportError('broken module')\n")
    elif state == "missing-adapter":
        adapter.unlink()
    elif state == "missing-vector":
        adapter.write_text("# adapter without VECTOR\n")
    elif state == "noncallable-vector":
        adapter.write_text("VECTOR = None\n")
    before = {path: path.read_bytes() for path in (package, adapter) if path.exists()}
    if already_satisfied:
        environment["CALLER_VECTOR_ALREADY_SATISFIED"] = "1"
        with (fixture / ".venv/bin/activate").open("a") as activation:
            activation.write('echo unexpected > "$HOME/activated"\n')

    result = source_shell()
    events = [json.loads(line) for line in log.read_text().splitlines()]
    assert events[0][:2] == ["-I", "-"]
    if state == "current":
        assert len(events) == 1
    else:
        assert len(events) == 3 and events[1][0].endswith("install_locked_python_requirements.py")
        assert events[2] == events[0]
    if state == "failed-repair" or already_satisfied:
        assert result.returncode == 1 and "importable pgvector" in result.stderr
        assert "VIRTUAL_ENV" not in result.stdout
        if already_satisfied:
            assert result.stderr.count("Requirement already satisfied: pgvector") == 1
            assert "callable pgvector.sqlalchemy.VECTOR" in result.stderr
            assert "recreate only that environment" in result.stderr
            assert "verified SDK and wheelhouse" in result.stderr
            assert not (tmp_path / "activated").exists()
            after = {path: path.read_bytes() for path in (package, adapter) if path.exists()}
            assert after == before
            assert (site / "pgvector-1.0.dist-info/METADATA").read_text() == (
                "Name: pgvector\nVersion: 1.0\n"
            )
    else:
        assert result.returncode == 0, result.stdout + result.stderr
        assert "VIRTUAL_ENV" in result.stdout


@pytest.mark.parametrize("missing", ("SDK", "wheelhouse"))
def test_make_bootstrap_rejects_missing_artifacts_before_venv_creation(
    tmp_path: Path, missing: str
) -> None:
    fixture, environment, log = _standalone_bootstrap_fixture(tmp_path)
    key = "PULSEPLATE_PSYCOPG_C_SDK" if missing == "SDK" else "PULSEPLATE_BOOTSTRAP_WHEELHOUSE"
    environment.pop(key)
    make = shutil.which("make")
    assert make is not None
    result = subprocess.run(
        [make, "venv"],
        cwd=fixture,
        env=environment,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode != 0
    expected = "genuine SDK" if missing == "SDK" else "verified wheelhouse"
    assert expected in result.stdout + result.stderr
    assert not log.exists() and not (fixture / ".venv/pyvenv.cfg").exists()


@pytest.mark.parametrize("system, machine", (("Darwin", "arm64"), ("Linux", "aarch64")))
@pytest.mark.parametrize("target", ("venv", "venv-sync", "devcontainer-bootstrap"))
def test_make_bootstrap_rejects_unsupported_host_before_interpreter_effects(
    tmp_path: Path, system: str, machine: str, target: str
) -> None:
    fixture, environment, log = _standalone_bootstrap_fixture(tmp_path)
    uname = Path(environment["PATH"].split(os.pathsep)[0]) / "uname"
    uname.write_text(f'#!/bin/sh\nif [ "$1" = -s ]; then echo {system}; else echo {machine}; fi\n')
    make = shutil.which("make")
    assert make is not None
    result = subprocess.run(
        [make, target],
        cwd=fixture,
        env=environment,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode != 0
    assert "Backend bootstrap requires Linux amd64" in result.stdout + result.stderr
    assert not log.exists() and not (fixture / ".venv/pyvenv.cfg").exists()


@pytest.mark.parametrize("target", ("docker-run", "docker-run-dev"))
@pytest.mark.parametrize("source_ready", (False, True))
def test_compose_launchers_prepare_sources_first_and_stop_on_failure(
    tmp_path: Path, target: str, source_ready: bool
) -> None:
    """Real Make ordering with synthetic fetch/Docker transport, no native acquisition."""
    fixture, environment, log = _standalone_bootstrap_fixture(tmp_path)
    control = Path(environment["PATH"].split(os.pathsep)[0])
    fetcher = "scripts/ci/fetch_docker_source_artifacts.py"
    (fixture / fetcher).write_bytes((REPO_ROOT / fetcher).read_bytes())
    if source_ready:
        manifest = "scripts/ci/docker_source_artifacts.json"
        (fixture / manifest).write_bytes((REPO_ROOT / manifest).read_bytes())
    docker = control / "docker"
    docker.write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, sys\n"
        "with pathlib.Path(os.environ['CALLER_LOG']).open('a') as stream:\n"
        "    stream.write(json.dumps(['docker', *sys.argv[1:]]) + '\\n')\n"
    )
    docker.chmod(0o755)
    environment["PULSEPLATE_PYTHON_INDEX_URL"] = "https://packages.example/simple"
    make = shutil.which("make")
    assert make is not None
    result = subprocess.run(
        [make, target, "DEV_PYTHON=" + str(control / "python3")],
        cwd=fixture,
        env=environment,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    assert calls[0] == [fetcher]
    if source_ready:
        assert result.returncode == 0, result.stdout + result.stderr
        expected = (
            ["docker", "compose"]
            + (["--profile", "dev"] if target == "docker-run-dev" else [])
            + ["up", "-d"]
        )
        assert calls == [[fetcher], expected]
    else:
        assert result.returncode != 0 and "docker-source-artifacts] Error 6" in result.stderr
        assert calls == [[fetcher]]
    assert not (fixture / ".venv/pyvenv.cfg").exists()
    assert not (fixture / "build").exists()
