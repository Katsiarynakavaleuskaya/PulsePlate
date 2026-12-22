"""Git evidence shared by the CI and CD Prometheus workflow tests."""

import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path


def pinned_prometheus_control_bytes(repo_root: Path, revision: str) -> bytes:
    """Read the actual fixed controller independently of current material P."""
    assert re.fullmatch(r"[0-9a-f]{40}", revision)
    binary = shutil.which("git", path=os.defpath)
    assert binary is not None and Path(binary).is_absolute()
    environment = {
        "PATH": os.defpath,
        "LC_ALL": "C",
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_NO_LAZY_FETCH": "1",
        "GIT_ALLOW_PROTOCOL": "",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_COUNT": "0",
    }

    def query(*arguments: str) -> bytes:
        result = subprocess.run(
            [
                binary,
                "--no-replace-objects",
                "-c",
                "core.fsmonitor=false",
                "-c",
                "core.hooksPath=" + os.devnull,
                *arguments,
            ],
            cwd=repo_root,
            env=environment,
            capture_output=True,
            timeout=15,
            check=False,
        )
        assert (
            result.returncode == 0 and not result.stderr
        ), "Pinned controller Git evidence unavailable or ambiguous"
        return result.stdout

    expected = revision.encode("ascii") + b"\n"
    assert (
        query("rev-parse", "--disambiguate=" + revision) == expected
    ), "Pinned controller commit identity is ambiguous"
    assert (
        query("rev-parse", "--verify", "--end-of-options", revision + "^{commit}") == expected
    ), "Pinned controller commit does not match requested identity"
    assert query("cat-file", "-t", revision) == b"commit\n"
    row = query("ls-tree", "-z", revision, "--", "scripts/ci/prometheus_source_image.py")
    match = re.fullmatch(
        rb"100644 blob ([0-9a-f]{40})\tscripts/ci/prometheus_source_image\.py\x00", row
    )
    assert match is not None, "Pinned controller must be one regular Git blob"
    raw = query("cat-file", "blob", match[1].decode("ascii"))
    assert 0 < len(raw) <= 1024**2
    assert (
        hashlib.sha1(b"blob " + str(len(raw)).encode("ascii") + b"\0" + raw, usedforsecurity=False)
        .hexdigest()
        .encode("ascii")
        == match[1]
    )
    return raw


# Expectations for the host's documented context grammar. No condition is loaded from candidate YAML.
OTEL_BOOTSTRAP_REF = (
    "refs/heads/codex/obs2a-rolling-staging-30d"  # pragma: allowlist secret - public Git ref
)
BOOTSTRAP_REF = (
    "refs/heads/codex/caddy-retained-ordinary-consumer"  # pragma: allowlist secret - public Git ref
)
HISTORICAL_BOOTSTRAP_REF = "refs/heads/codex/stabilize-main-docker-proxy-20261204"  # pragma: allowlist secret - public Git ref
OWNER_DISPATCH_HOST = " ".join(
    f"""github.event_name == 'workflow_dispatch' && github.repository_id == '1043311030' &&
    github.repository == 'Katsiarynakavaleuskaya/PulsePlate' && github.actor_id == '169792616' &&
    inputs.prometheus_pr != '' && inputs.prometheus_binding != '' &&
    inputs.prometheus_source != '' && inputs.prometheus_control != '' && inputs.tool_prefetch_predecessor == '' &&
    ((github.ref == 'refs/heads/main' && github.ref_protected && github.sha == inputs.prometheus_control &&
    github.sha != inputs.prometheus_source && inputs.prometheus_pr != '2513' && inputs.prometheus_pr != '2508' && inputs.prometheus_pr != '2507') ||
    (github.ref == '{OTEL_BOOTSTRAP_REF}' &&
    github.sha == inputs.prometheus_source && github.sha != inputs.prometheus_control && inputs.prometheus_pr == '2507')) &&
    ((inputs.mode == 'prometheus-source-qualify' &&
        ((inputs.prometheus_pr == '2507' && inputs.prometheus_module_action == 'otel147-replay') ||
         (inputs.prometheus_pr != '2507' && inputs.prometheus_module_action == 'xnet062-replay'))) ||
    ((inputs.mode == 'prometheus-oras-qualify' || inputs.mode == 'prometheus-source-pair') &&
    inputs.prometheus_module_action == 'unchanged'))""".split()
)
OWNER_OR_LEGACY = " ".join(
    f"""!cancelled() && (needs.prometheus-owner-admission.result == 'success' ||
    (needs.prometheus-owner-admission.result == 'skipped' && inputs.prometheus_pr == '' && inputs.prometheus_binding == '' &&
    inputs.prometheus_source == '' && inputs.prometheus_control == '' &&
    inputs.prometheus_module_action != 'xnet064-replay' && inputs.prometheus_module_action != 'otel147-replay' &&
    github.ref != '{HISTORICAL_BOOTSTRAP_REF}' &&
    github.ref != '{BOOTSTRAP_REF}' &&
    github.ref != '{OTEL_BOOTSTRAP_REF}')) &&""".split()
)
ORDINARY_BUILD_IF = (
    "github.event_name != 'workflow_dispatch' || "
    "(inputs.mode == 'normal' && !inputs.prometheus_pr && !inputs.prometheus_binding && "
    "!inputs.prometheus_source && !inputs.prometheus_control)"
)
