"""Regression tests for production deploy gating in the CD workflow."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import runpy
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

import pytest
import yaml

from scripts import verify_premium_alias_telemetry as verifier
from tests.helpers.prometheus_control import (
    BOOTSTRAP_REF,
    HISTORICAL_BOOTSTRAP_REF,
    ORDINARY_BUILD_IF,
    OTEL_BOOTSTRAP_REF,
    OWNER_DISPATCH_HOST,
    OWNER_OR_LEGACY,
    pinned_prometheus_control_bytes,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
CD_WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "cd.yml"
PROD_DEPLOY_MODE_ENV_FETCH = (
    'get_actions_variable "environments/production/variables" "PROD_DEPLOY_MODE"'
)
WEB_IOS_RELEASE_READY_ENV_FETCH = (
    'get_actions_variable "environments/production/variables" "WEB_IOS_RELEASE_READY"'
)


def test_build_workflow_keeps_only_ordinary_fail_closed_topology() -> None:
    workflow = yaml.safe_load((REPO_ROOT / ".github/workflows/build.yml").read_text())
    jobs = workflow["jobs"]
    assert set(jobs) == {
        "build",
        "security-scan",
        "publish",
        "prometheus-owner-admission",
        "prometheus-source-qualification",
        "prometheus-ghcr-package-qualification",
        "backend-arm-sdk-qualification",
        "prometheus-oras-qualification",
        "prometheus-source-build-pair",
        "prometheus-publish",
    }
    inputs = workflow.get("on", workflow.get(True))["workflow_dispatch"]["inputs"]
    assert inputs == {
        "mode": {
            "description": "Explicit manual execution mode; disabled never publishes",
            "type": "choice",
            "required": True,
            "default": "disabled",
            "options": [
                "disabled",
                "normal",
                "prometheus-source-qualify",
                "backend-sdk-qualify",
                "prometheus-oras-qualify",
                "prometheus-source-pair",
            ],
        },
        "prometheus_module_action": {
            "description": "Explicit Prometheus metadata module action; unchanged retains original locks",
            "type": "choice",
            "required": True,
            "default": "unchanged",
            "options": [
                "unchanged",
                "xnet060-replay",
                "xnet062-replay",
                "xnet064-replay",
                "otel147-replay",
            ],
        },
        **{
            key: {"description": desc, "type": "string", "required": False, "default": ""}
            for key, desc in {
                "prometheus_pr": "Open same-repository PR approved by the repository owner for this producer stage",
                "prometheus_binding": "Owner-reviewed v1 base, controller, P0, stage source and raw inventory SHA-256",
                "prometheus_source": "Exact independently reviewed P0 or P1 commit for this stage",
                "prometheus_control": "Independently reviewed bootstrap controller or exact protected main executor",
            }.items()
        },
        "tool_prefetch_predecessor": {
            "description": "Exact failed precompile run:artifact evidence selector; no dispatch authorization",
            "type": "string",
            "required": False,
            "default": "",
        },
    }
    admission = jobs["prometheus-owner-admission"]
    assert " ".join(admission["if"].split()) == OWNER_DISPATCH_HOST
    assert admission["permissions"] == {"actions": "read", "contents": "read"}
    assert (
        admission["steps"][0]["name"] == "Require the literal reviewed native ref before checkout"
    )
    assert "secrets." not in str(admission["steps"][0])
    assert admission["steps"][1]["with"] == {
        "ref": "${{ github.sha }}",
        "persist-credentials": False,
    }
    assert admission["outputs"] == {"qualified_pr": "${{ steps.release.outputs.qualified_pr }}"}
    assert " ".join(workflow["concurrency"]["group"].split()) == (
        "${{ "
        + OWNER_DISPATCH_HOST
        + " && format('prometheus-owner-admission-{0}', github.run_id) || format('ghcr-build-push-{0}', github.sha) }}"
    )
    assert " ".join(workflow["run-name"].split()) == (
        "${{ "
        + OWNER_DISPATCH_HOST
        + " && format('PP/{0}/{1}/{2}', inputs.prometheus_pr, "
        + "(inputs.mode == 'prometheus-oras-qualify' && 'T' || inputs.mode == 'prometheus-source-qualify' && 'Q' || 'B'), "
        + "inputs.prometheus_binding) || (github.event_name == 'workflow_dispatch' && 'Docker Build and Push (manual)' || '') }}"
    )
    assert workflow["concurrency"]["cancel-in-progress"] is False
    assert jobs["security-scan"]["needs"] == "build"
    assert jobs["publish"]["needs"] == ["build", "security-scan"]
    assert jobs["build"]["permissions"] == {"actions": "read", "contents": "read"}
    for retired in (
        "prometheus-candidate",
        "candidate_head_sha",
        "candidate_spec_digest",
        "prometheus_derivative_candidate.py",
        "PROMETHEUS_CANDIDATE_",
    ):
        assert retired not in str(workflow)
    for retired_path in (
        "scripts/ci/prometheus_derivative_candidate.py",
        "scripts/ci/_prometheus_derivative_transport.py",
    ):
        assert not (REPO_ROOT / retired_path).exists()
    assert (
        (REPO_ROOT / "deploy/prometheus/Containerfile")
        .read_text()
        .startswith("# Finite payload declaration;")
    )
    # These two manual, same-repository qualification sidecars cannot enter
    # the retained ordinary build/security/publish dependency chain.
    qualification_condition = (
        "github.event_name == 'workflow_dispatch' && "
        "inputs.mode == 'prometheus-source-qualify' && "
        "github.repository == 'Katsiarynakavaleuskaya/PulsePlate'"
    )
    for name, permissions in (
        ("prometheus-source-qualification", {"contents": "read", "actions": "read"}),
        ("prometheus-ghcr-package-qualification", {"contents": "read", "packages": "read"}),
    ):
        job = jobs[name]
        assert " ".join(job["if"].split()) == OWNER_OR_LEGACY + " " + qualification_condition
        assert job["permissions"] == permissions
        assert job["needs"] == "prometheus-owner-admission"
        assert "environment" not in job
        assert "continue-on-error" not in job
        steps = job["steps"]
        assert all("continue-on-error" not in step for step in steps)
        checkout = [
            step for step in steps if str(step.get("uses", "")).startswith("actions/checkout@")
        ]
        assert len(checkout) == 1
        assert checkout[0]["with"] == {"persist-credentials": False, "ref": "${{ github.sha }}"}
        assert "if [[ \"$GITHUB_RUN_ATTEMPT\" != '1' ]]; then" in steps[0]["run"]
        assert "scripts.ci.prometheus_source_image" in str(steps)
        for forbidden in (
            "docker/login-action",
            "docker/build-push-action",
            "packages: write",
            "--push",
        ):
            assert forbidden not in str(job)
    source_steps = jobs["prometheus-source-qualification"]["steps"]
    metadata_step = next(
        step for step in source_steps if step["name"] == "Qualify Prometheus package metadata only"
    )
    assert metadata_step["env"] == {
        "GH_TOKEN": (
            "${{ (inputs.prometheus_module_action == 'xnet062-replay' || "
            "inputs.prometheus_module_action == 'xnet064-replay' || "
            "inputs.prometheus_module_action == 'otel147-replay') && secrets.GITHUB_TOKEN || '' }}"
        ),
        "PROMETHEUS_MODULE_ACTION": "${{ inputs.prometheus_module_action }}",
    }
    owner_step = next(
        step
        for step in source_steps
        if step["name"] == "Bind the nominated producer data without executing it"
    )
    assert owner_step["if"] == "inputs.prometheus_pr != ''"
    assert owner_step["env"] == {
        "GH_TOKEN": "${{ secrets.GITHUB_TOKEN }}",
        "GITHUB_TOKEN": "${{ secrets.GITHUB_TOKEN }}",
    }
    assert source_steps.index(owner_step) < source_steps.index(metadata_step)
    assert all(
        str(step).count("secrets.")
        == (2 if step is owner_step else 1 if step is metadata_step else 0)
        for step in source_steps
    )
    package_steps = jobs["prometheus-ghcr-package-qualification"]["steps"]
    package = next(step for step in package_steps if step.get("id") == "package")
    assert package["env"] == {"GH_TOKEN": "${{ secrets.GITHUB_TOKEN }}"}
    assert "--qualify-existing-ghcr-package" in package["run"]
    upload = package_steps[-1]
    assert upload["if"] == "${{ success() && steps.package.outputs.qualified == 'true' }}"
    assert upload["with"]["path"] == (
        "${{ runner.temp }}/ghcr-public-${{ github.run_id }}-${{ github.run_attempt }}/qualification.json"
    )
    listener = (REPO_ROOT / ".github/workflows/cd-test.yml").read_text()
    assert "github.event.workflow_run.event == 'push'" in listener


@pytest.mark.parametrize(
    "event,mode,ordinary,publish",
    (
        ("push", None, True, True),
        ("pull_request", None, True, False),
        ("pull_request", "normal", True, False),
        ("workflow_dispatch", None, False, False),
        ("workflow_dispatch", "", False, False),
        ("workflow_dispatch", "disabled", False, False),
        ("workflow_dispatch", "prometheus-candidate", False, False),
        ("workflow_dispatch", "invented", False, False),
        ("workflow_dispatch", "normal-extra", False, False),
        ("workflow_dispatch", "normal", True, True),
        ("workflow_dispatch", "NORMAL", True, True),
        ("workflow_dispatch", "Normal", True, True),
        ("workflow_dispatch", "nOrMaL", True, True),
    ),
)
def test_build_manual_mode_cannot_fall_through_to_ordinary_publication(
    event: str, mode: str | None, ordinary: bool, publish: bool
) -> None:
    jobs = yaml.safe_load((REPO_ROOT / ".github/workflows/build.yml").read_text())["jobs"]
    ordinary_expression = ORDINARY_BUILD_IF
    assert " ".join(jobs["build"]["if"].split()) == ordinary_expression
    assert " ".join(jobs["security-scan"]["if"].split()) == ordinary_expression
    assert " ".join(jobs["publish"]["if"].split()) == (
        "github.event_name != 'pull_request' && (" + ordinary_expression + ")"
    )
    # Bounded choice-string projection, not a GitHub Actions expression interpreter.
    # GitHub compares strings case-insensitively; missing inputs project to "".
    ordinary_result = event != "workflow_dispatch" or (mode or "").casefold() == "normal"
    assert ordinary_result is ordinary
    assert (event != "pull_request" and ordinary_result) is publish


PRODUCTION_ENV_READY_ENV_FETCH = (
    'get_actions_variable "environments/production/variables" "PRODUCTION_ENV_READY"'
)


def test_caddy_compiler_recovery_shares_build_lock_without_deploying() -> None:
    workflow = yaml.safe_load(CD_WORKFLOW_PATH.read_text())
    inputs = workflow.get("on", workflow.get(True))["workflow_dispatch"]["inputs"]
    assert inputs["caddy_compiler_recovery"]["type"] == "string"
    assert inputs["caddy_compiler_recovery"]["required"] is False
    assert "PP/CADDY-COMPILER-RECOVERY/{0}" in workflow["run-name"]

    jobs = workflow["jobs"]
    ordinary = jobs["build"]
    recovery = jobs["caddy-compiler-recovery"]
    assert (
        recovery["concurrency"]
        == ordinary["concurrency"]
        == {
            "group": "cd-build-${{ github.ref_name }}",
            "cancel-in-progress": False,
        }
    )
    assert " ".join(recovery["if"].split()) == (
        "github.event_name == 'workflow_dispatch' "
        "&& github.repository == 'Katsiarynakavaleuskaya/PulsePlate' "
        "&& github.repository_id == '1043311030' "
        "&& github.ref == 'refs/heads/main' && github.run_attempt == 1 "
        "&& inputs.caddy_compiler_recovery != '' "
        "&& inputs.alertmanager_mode == 'disabled' && inputs.postgres_mode == 'disabled'"
    )
    assert "github.event_name == 'push'" in ordinary["if"]
    assert recovery["permissions"] == {
        "actions": "read",
        "contents": "read",
        "pull-requests": "read",
        "packages": "write",
    }
    source, checkout, bootstrap, *compiler_steps = recovery["steps"]
    assert source["id"] == "compiler-source"
    assert source["env"]["CADDY_RECOVERY_BINDING"] == "${{ inputs.caddy_compiler_recovery }}"
    assert "repos/Katsiarynakavaleuskaya/PulsePlate/pulls/2513" in source["run"]
    assert 'test "$expected" = "$source"' in source["run"]
    assert recovery["timeout-minutes"] == (
        "${{ fromJSON(vars.CADDY_COMPILER_RECOVERY_JOB_TIMEOUT_MINUTES || '75') }}"
    )
    assert recovery["env"]["CADDY_COMPILER_PUBLICATION_SECONDS"] == "3600"
    assert recovery["env"]["CADDY_COMPILER_CLEANUP_SECONDS"] == "60"
    assert ordinary["env"]["CADDY_COMPILER_PUBLICATION_SECONDS"] == "900"
    assert 517 + 383 == int(ordinary["env"]["CADDY_COMPILER_PUBLICATION_SECONDS"])
    assert [s["timeout-minutes"] for s in compiler_steps] == [63, 63, 63, 1]
    assert 3600 + 60 < 63 * 60
    setup = sum(step["timeout-minutes"] for step in (source, checkout, bootstrap))
    assert setup + 63 + compiler_steps[-1]["timeout-minutes"] < 75
    assert source["run"].count("read_recovery_record ") == 9
    call = int(source["env"]["RECOVERY_API_SECONDS"])
    kill = int(source["env"]["RECOVERY_KILL_SECONDS"])
    assert 9 * (call + kill) < source["timeout-minutes"] * 60
    assert checkout["uses"].startswith("actions/checkout@")
    assert checkout["with"] == {
        "ref": "${{ steps.compiler-source.outputs.source }}",
        "persist-credentials": False,
    }
    assert (
        bootstrap["env"]["CADDY_RECOVERY_SOURCE"] == "${{ steps.compiler-source.outputs.source }}"
    )
    _, start, heredoc = bootstrap["run"].partition("<<'PYTHON'\n")
    python_source, end, remainder = heredoc.partition("\nPYTHON")
    assert start and end and not remainder.strip()
    authorization, cleanliness, path_setup, launch = [], [], [], []
    for statement in ast.parse(python_source).body:
        match statement:
            case ast.If(
                test=ast.Call(func=ast.Name(id="check_output"), args=[command], keywords=options),
                body=[
                    ast.Raise(
                        exc=ast.Call(
                            func=ast.Name(id="SystemExit"),
                            args=[ast.Constant(value="Dirty compiler checkout")],
                        )
                    )
                ],
                orelse=[],
            ):
                assert ast.literal_eval(command) == [
                    "/usr/bin/git",
                    "--no-replace-objects",
                    "-c",
                    "core.fsmonitor=false",
                    "status",
                    "--porcelain",
                    "--untracked-files=all",
                    "--ignored",
                ]
                assert any(
                    kw.arg == "cwd" and isinstance(kw.value, ast.Name) and kw.value.id == "root"
                    for kw in options
                )
                cleanliness.append(statement.lineno)
            case ast.If(test=check, body=[ast.Raise()]):
                if any(
                    isinstance(node, ast.Constant) and node.value == "rev-parse"
                    for node in ast.walk(check)
                ):
                    authorization.append(statement.lineno)
            case ast.Expr(
                value=ast.Call(
                    func=ast.Attribute(
                        value=ast.Attribute(value=ast.Name(id="sys"), attr="path"), attr="insert"
                    )
                )
            ):
                path_setup.append(statement.lineno)
            case ast.Expr(
                value=ast.Call(func=ast.Attribute(value=ast.Name(id="runpy"), attr="run_module"))
            ):
                launch.append(statement.lineno)
    assert len(authorization) == len(cleanliness) == len(path_setup) == len(launch) == 1
    assert authorization[0] < cleanliness[0] < path_setup[0] < launch[0]

    prep_index = next(
        i for i, step in enumerate(ordinary["steps"]) if step.get("id") == "compiler-prepare"
    )
    ordinary_steps = ordinary["steps"][prep_index : prep_index + 4]
    for recover, push, phase in zip(
        compiler_steps, ordinary_steps, ("prepare", "check", "publish", "cleanup"), strict=True
    ):
        distinct = {"run", "env", "timeout-minutes"}
        assert push["timeout-minutes"] == (1 if phase == "cleanup" else 18)
        assert {key: value for key, value in recover.items() if key not in distinct} == {
            key: value for key, value in push.items() if key not in distinct
        }
        assert recover["env"] == {
            **push["env"],
            "CADDY_RECOVERY_SOURCE": "${{ steps.compiler-source.outputs.source }}",
        }
        assert recover["run"] == (
            'python3 -I -S -B "$RUNNER_TEMP/caddy-compiler-recovery.py" '
            f'"$CADDY_RECOVERY_SOURCE" {phase}'
        )
    assert [step.get("id") for step in compiler_steps] == [
        "compiler-prepare",
        "compiler-check",
        "compiler-publisher",
        None,
    ]
    assert all("caddy-compiler-recovery" not in str(job.get("needs", [])) for job in jobs.values())


def test_production_deploy_jobs_use_bridge_job_outputs() -> None:
    """Guard against build-only production tags caused by env var visibility."""

    workflow_text = CD_WORKFLOW_PATH.read_text(encoding="utf-8")
    assert "production-deploy-config:" in workflow_text
    assert "deploy-production:" in workflow_text
    bridge_section = workflow_text.split("production-deploy-config:", maxsplit=1)[1].split(
        "deploy-production:", maxsplit=1
    )[0]

    assert "Resolve production deploy configuration" in workflow_text
    assert PROD_DEPLOY_MODE_ENV_FETCH in workflow_text
    assert WEB_IOS_RELEASE_READY_ENV_FETCH in workflow_text
    assert PRODUCTION_ENV_READY_ENV_FETCH in workflow_text
    assert "GH_TOKEN: ${{ github.token }}" in workflow_text
    assert "PRODUCTION_ENV_READ_TOKEN: ${{ secrets.PRODUCTION_ENV_READ_TOKEN }}" in workflow_text
    assert 'DEFAULT_GH_TOKEN="${GH_TOKEN}"' in workflow_text
    assert 'FALLBACK_GH_TOKEN="${PRODUCTION_ENV_READ_TOKEN:-}"' in workflow_text
    assert (
        'if response="$(gh_api_value "$DEFAULT_GH_TOKEN" "$scope_path" "$variable_name" 2>&1)"; then'
        in workflow_text
    )
    assert "Resource not accessible by integration" in workflow_text
    assert (
        'if response="$(gh_api_value "$FALLBACK_GH_TOKEN" "$scope_path" "$variable_name" 2>&1)"; then'
        in workflow_text
    )
    assert "gh auth status >/dev/null" in workflow_text
    assert "needs.production-deploy-config.outputs.should_deploy == 'true'" in workflow_text
    assert "needs.production-deploy-config.outputs.deploy_mode == 'ssh'" in workflow_text
    assert "needs.production-deploy-config.outputs.deploy_mode == 'self-hosted'" in workflow_text
    assert 'env_ready="${env_ready:-false}"' in workflow_text
    assert 'if [ "$env_ready" = "true" ]; then' in workflow_text
    assert (
        "Production deploy remains build-only: PRODUCTION_ENV_READY=true is required after host bootstrap confirms"
        in workflow_text
    )
    assert 'echo "env_ready=$env_ready"' in workflow_text
    assert "environment:" not in bridge_section
    assert "vars.PROD_DEPLOY_MODE == 'ssh'" not in workflow_text
    assert "vars.PROD_DEPLOY_MODE == 'self-hosted'" not in workflow_text


def test_production_deploy_syncs_shell_bundle_for_caddy_rebuild() -> None:
    """Guard against shipping only the app image while leaving the web shell stale."""

    workflow_text = CD_WORKFLOW_PATH.read_text(encoding="utf-8")
    tar_bundle_pattern = re.compile(
        r'tar -czf "\$archive_path" \\\n'
        r"\s+frontend \\\n"
        r"\s+deploy/Caddyfile\.production \\\n"
        r"\s+deploy/docker-compose\.production\.yaml \\\n"
        r"\s+deploy/docker-compose\.production\.selfhosted\.yaml \\\n"
        r"\s+deploy/prometheus/prometheus\.yml \\\n"
        r"\s+deploy/prometheus/image-manifest\.json \\\n"
        r"\s+scripts/ci/prometheus_source_image\.py \\\n"
        r"\s+scripts/ci/fetch_docker_source_artifacts\.py \\\n"
        r"\s+scripts/diagnose_web\.sh \\\n"
        r"\s+scripts/redeploy_caddy\.sh \\\n"
        r"\s+scripts/ops/postgres_backup\.sh \\\n"
        r"\s+deploy/postgres-pgvector/image-manifest\.json",
        re.MULTILINE,
    )

    assert "Stage production shell bundle for SSH deploy" in workflow_text
    assert tar_bundle_pattern.search(workflow_text)
    assert (
        'bundle_name="pulseplate-shell-bundle-${{ github.run_id }}-${{ github.run_attempt }}"'
        in workflow_text
    )
    assert "SSH_HOST_PRODUCTION_FINGERPRINT" in workflow_text
    assert 'ssh-keyscan -H -t ed25519 "$SSH_HOST_PRODUCTION" > "$scan_path"' in workflow_text
    assert "SSH host fingerprint mismatch" in workflow_text
    assert 'ssh-keygen -lf "$scan_path"' in workflow_text
    assert 'tar -xzf "/tmp/${bundle_name}.tgz"' not in workflow_text
    assert 'export SHELL_BUNDLE_ARCHIVE="/tmp/${bundle_name}.tgz"' in workflow_text
    assert 'export SHELL_BUNDLE_DIR="${GITHUB_WORKSPACE}"' in workflow_text
    assert "DEPLOY_DIR is required for production shell sync" not in workflow_text
    assert "StrictHostKeyChecking=no" not in workflow_text
    assert "group: cd-deploy-production" in workflow_text


def test_production_deploy_jobs_delegate_registry_login_to_deploy_script() -> None:
    """Keep GHCR auth inside deploy_production.sh so SSH shells stay PATH-agnostic."""

    workflow_text = CD_WORKFLOW_PATH.read_text(encoding="utf-8")
    ssh_section = workflow_text.split("deploy-production:", maxsplit=1)[1].split(
        "deploy-production-self-hosted:", maxsplit=1
    )[0]
    self_hosted_section = workflow_text.split("deploy-production-self-hosted:", maxsplit=1)[1]

    assert (
        "envs: DEPLOY_SCRIPT_SHA256,PROMETHEUS_HELPER_SHA256,ALERTMANAGER_HELPER_SHA256,IMAGE_REF,TAG,PRODUCTION_DOMAIN,DEPLOY_DIR,GHCR_USER,GHCR_TOKEN"
        in ssh_section
    )
    assert (
        'echo "$GHCR_TOKEN" | docker login ghcr.io -u "$GHCR_USER" --password-stdin'
        not in ssh_section
    )
    assert "GHCR_USER: ${{ github.repository_owner }}" in ssh_section
    assert "GHCR_TOKEN: ${{ secrets.GHCR_READ_TOKEN }}" in ssh_section
    assert "export GHCR_USER='${{ github.repository_owner }}'" in self_hosted_section
    assert "export GHCR_TOKEN='${{ secrets.GHCR_READ_TOKEN }}'" in self_hosted_section
    assert "continue-on-error: true" in self_hosted_section
    assert "for candidate in /usr/bin/docker /usr/local/bin/docker /snap/bin/docker; do" in (
        self_hosted_section
    )
    assert 'if [[ -n "$PRUNE_DOCKER_BIN" ]]; then' in self_hosted_section
    assert '"$PRUNE_DOCKER_BIN" image prune -f' in self_hosted_section
    assert '"$PRUNE_DOCKER_BIN" image prune -f || true' not in self_hosted_section
    assert (
        "Skipping Docker image prune: trusted docker binary not found on self-hosted runner"
        in self_hosted_section
    )
    assert (
        'echo "$GHCR_TOKEN" | docker login ghcr.io -u "$GHCR_USER" --password-stdin'
        not in self_hosted_section
    )


def test_production_deploy_jobs_run_preflight_before_live_deploy() -> None:
    """Fail fast on missing remote env files before bundle extraction or deploy."""

    workflow_text = CD_WORKFLOW_PATH.read_text(encoding="utf-8")
    ssh_section = workflow_text.split("deploy-production:", maxsplit=1)[1].split(
        "deploy-production-self-hosted:", maxsplit=1
    )[0]
    self_hosted_section = workflow_text.split("deploy-production-self-hosted:", maxsplit=1)[1]
    ssh_lines = ssh_section.splitlines()
    self_hosted_lines = self_hosted_section.splitlines()

    assert '"$tmp_script" --preflight-only' in ssh_section
    archive_export = '            export SHELL_BUNDLE_ARCHIVE="/tmp/${bundle_name}.tgz"'
    assert archive_export in ssh_lines
    assert ssh_lines.index(archive_export) < ssh_lines.index(
        '            /bin/bash "$tmp_script" --preflight-only'
    )
    assert ssh_lines.index(
        '            /bin/bash "$tmp_script" --preflight-only'
    ) < ssh_lines.index('            /bin/bash "$tmp_script"')

    assert "Preflight production deploy on self-hosted runner" in self_hosted_section
    assert 'export SHELL_BUNDLE_DIR="${GITHUB_WORKSPACE}"' in self_hosted_section
    assert "bash scripts/deploy_production.sh --preflight-only" in self_hosted_section
    assert self_hosted_lines.index('          export SHELL_BUNDLE_DIR="${GITHUB_WORKSPACE}"') < (
        self_hosted_lines.index("          bash scripts/deploy_production.sh --preflight-only")
    )
    assert self_hosted_lines.index(
        "          bash scripts/deploy_production.sh --preflight-only"
    ) < self_hosted_lines.index("          bash scripts/deploy_production.sh")


def test_prometheus_security_job_owns_only_pr_and_schedule_execution() -> None:
    workflow = yaml.safe_load(CD_WORKFLOW_PATH.read_text(encoding="utf-8"))
    assert isinstance(workflow, dict)
    triggers = workflow.get("on", workflow.get(True))
    assert isinstance(triggers, dict)
    assert triggers["pull_request"] == {}
    assert triggers["schedule"] == [{"cron": "17 4 * * 1"}]

    jobs = workflow.get("jobs")
    assert isinstance(jobs, dict)
    security_job = jobs.get("prometheus-image-security-pr")
    assert isinstance(security_job, dict)
    assert security_job["permissions"] == {
        "contents": "read",
        "actions": "read",
        "pull-requests": "read",
        "packages": "read",
    }
    assert "environment" not in security_job
    assert jobs["prometheus-image-security-trusted"]["environment"] == "staging"
    security_text = str(security_job)
    assert "secrets.GHCR_READ_TOKEN" in security_text
    assert "scripts.ci.prometheus_source_image --operation consume" in security_text
    assert "persist-credentials': False" in security_text
    assert ".trivyignore" not in security_text
    assert "ignore-policy" not in security_text

    steps = security_job.get("steps")
    assert isinstance(steps, list)
    create_index = next(
        index
        for index, step in enumerate(steps)
        if isinstance(step, dict)
        and step.get("name") == "Create empty Prometheus Trivy ignore file"
    )
    scan_index = next(
        index
        for index, step in enumerate(steps)
        if isinstance(step, dict)
        and step.get("name") == "Scan exact Prometheus image without suppressions"
    )
    install_index = next(
        index
        for index, step in enumerate(steps)
        if isinstance(step, dict) and step.get("name") == "Install exact Trivy CLI"
    )
    assert create_index < install_index < scan_index

    create_step = steps[create_index]
    assert create_step["id"] == "prometheus_trivy_ignore"
    create_script = create_step["run"]
    assert "mktemp" in create_script
    assert "${RUNNER_TEMP}/pulseplate-prometheus-empty-trivyignore.XXXXXX" in create_script
    assert "umask 077" in create_script
    assert '[ ! -f "$empty_ignore" ]' in create_script
    assert '[ -L "$empty_ignore" ]' in create_script
    assert '[ -s "$empty_ignore" ]' in create_script
    assert "path=%s" in create_script

    install_step = steps[install_index]
    assert install_step["id"] == "prometheus_trivy"
    install_env = install_step.get("env")
    assert install_env == {
        "TRIVY_VERSION": "0.74.0",
        "TRIVY_ARCHIVE_SHA256": (
            "2ae6fe3ee734b7fdf11335663e18c75ea12dccc76062f09f164a3b0f8be4371a"  # pragma: allowlist secret
        ),
    }
    install_script = install_step["run"]
    assert "https://github.com/aquasecurity/trivy/releases/download/" in install_script
    assert "trivy_${TRIVY_VERSION}_Linux-64bit.tar.gz" in install_script
    assert "sha256sum --check -" in install_script
    assert 'tar -xzf "$archive_path"' in install_script
    assert '"$trivy_path" --version' in install_script
    assert "sudo" not in install_script

    scan_step = steps[scan_index]
    assert "uses" not in scan_step
    scan_env = scan_step.get("env")
    assert scan_env == {
        "TRIVY_DB_REPOSITORY": "ghcr.io/aquasecurity/trivy-db",
        "PROMETHEUS_RUNTIME_REF": "${{ steps.prometheus-image.outputs.runtime_ref }}",
        "PROMETHEUS_NATIVE_IMAGE_ID": "${{ steps.prometheus-image.outputs.native_image_id }}",
        "PROMETHEUS_SCAN_CONTROL_SHA256": "${{ steps.prometheus-image.outputs.scan_control_sha256 }}",
        "TRIVY_BIN": "${{ steps.prometheus_trivy.outputs.path }}",
        "TRIVY_IGNORE_FILE": "${{ steps.prometheus_trivy_ignore.outputs.path }}",
    }
    scan_script = scan_step["run"]
    assert "/dev/null" not in scan_script
    assert '"$TRIVY_BIN" image' in scan_script
    assert scan_script.count('"$TRIVY_BIN" image') == 1
    full, decision = scan_script.split('"$TRIVY_BIN" convert')
    assert "--exit-code" not in full
    assert "--severity UNKNOWN,LOW,MEDIUM,HIGH,CRITICAL" in full
    assert "--format json" in full and '--output "$scan_dir/full.json"' in full
    assert "--list-all-pkgs" in full and "--image-src docker" in full
    assert "--ignore-unfixed=false" in full
    assert '"$PROMETHEUS_NATIVE_IMAGE_ID"' in full
    assert "--severity CRITICAL,HIGH --exit-code 1" in decision
    assert '"$scan_dir/full.json" > "$scan_dir/decision"' in decision
    assert '["validate_runtime_scan"](raw, os.environ["PROMETHEUS_NATIVE_IMAGE_ID"])' in decision
    assert scan_script.count('--ignorefile "$TRIVY_IGNORE_FILE"') == 2
    for argument in (
        "--scanners vuln,secret",
        "--format table",
        "--pkg-types os,library",
        "--severity CRITICAL,HIGH",
        "--exit-code 1",
        "--timeout 15m",
        '--ignorefile "$TRIVY_IGNORE_FILE"',
        "--cache-dir /tmp/trivy-cache-prometheus-image-security",
        '"$PROMETHEUS_RUNTIME_REF"',
    ):
        assert argument in scan_script

    # Both jobs are intentionally push-only. Pull requests and schedules may run the
    # isolated Prometheus image check, but must not fan out into release fixture work.
    push_only_main_jobs = {
        "main-push-admission",
        "release-control-plane-fixture-gate",
    }
    tag_jobs = {
        "production-gates",
        "build-production",
        "production-deploy-config",
        "release-control-plane-production-evidence",
        "deploy-production",
        "deploy-production-self-hosted",
    }
    for name in push_only_main_jobs:
        job = jobs.get(name)
        assert isinstance(job, dict)
        condition = job.get("if")
        assert isinstance(condition, str)
        assert "github.event_name == 'push'" in condition
        assert "refs/heads/main" in condition
    for name in tag_jobs:
        job = jobs.get(name)
        assert isinstance(job, dict)
        condition = job.get("if")
        assert isinstance(condition, str)
        assert "refs/tags/v" in condition

    assert " ".join(jobs["build"]["if"].split()) == (
        "!cancelled() && github.event_name == 'push' && github.ref == 'refs/heads/main' "
        "&& needs.prometheus-image-security.result == 'success' "
        "&& needs.obs2a-checkpoint-native.result == 'success' "
        "&& needs.main-push-admission.result == 'success' "
        "&& needs.staging-postgres-native-integration.result == 'success'"
    )
    assert set(jobs["build"]["needs"]) == {
        "prometheus-image-security",
        "obs2a-checkpoint-native",
        "main-push-admission",
        "staging-postgres-native-integration",
    }
    admission = jobs["main-push-admission"]
    assert admission["permissions"] == {}
    assert "actions/checkout" not in str(admission)
    assert "GITHUB_EVENT_NAME" in str(admission)
    assert "GITHUB_REF" in str(admission)
    assert jobs["production-gates"]["needs"] == "prometheus-image-security"


@pytest.mark.parametrize(
    ("fault", "status", "reason"),
    [
        ("none", 0, ""),
        ("inspect-error", 22, "Prometheus_scan_inspect_HOLD"),
        ("wrong-subject", 1, "Prometheus_scan_subject_HOLD"),
        ("scan-error", 23, "Prometheus_trivy_image_HOLD"),
        ("missing", 1, "Prometheus_full_report_HOLD"),
        ("empty", 1, "Prometheus_full_report_HOLD"),
        ("symlink", 1, "Prometheus_full_report_HOLD"),
        ("decision-reject", 1, "Prometheus_trivy_convert_HOLD"),
        ("decision-error", 24, "Prometheus_trivy_convert_HOLD"),
        ("wrong-control", 1, "Prometheus_scan_control_HOLD"),
        ("advisory", 1, "Prometheus_scan_advisory_HOLD"),
        ("schema", 1, "Prometheus_scan_schema_HOLD"),
        ("severity", 1, "Prometheus_scan_policy_HOLD"),
        ("secret", 1, "Prometheus_scan_policy_HOLD"),
        ("unknown", 1, "Prometheus_full_scan_HOLD"),
        ("parser-error", 1, "Prometheus_full_scan_HOLD"),
    ],
)
def test_prometheus_scan_requires_same_native_subject_report_and_control(
    tmp_path: Path, fault: str, status: int, reason: str
) -> None:
    """Execute the actual secret-free step, including failure propagation and cleanup."""
    workflow = yaml.safe_load(CD_WORKFLOW_PATH.read_text(encoding="utf-8"))
    steps = workflow["jobs"]["prometheus-image-security-pr"]["steps"]
    script = next(
        step["run"]
        for step in steps
        if step["name"] == "Scan exact Prometheus image without suppressions"
    )
    bash = shutil.which("bash")
    assert bash is not None
    work = tmp_path / "prometheus-consumer-91-1"
    work.mkdir()
    scan_control = work / "scan-control.py"
    scan_control.write_text(
        "import os, pathlib, sys\n"
        "class QualificationError(RuntimeError): pass\n"
        "def validate_runtime_scan(raw, image_id):\n"
        "    assert raw == b'full raw report'\n"
        "    assert image_id == os.environ['OBSERVED_ID']\n"
        "    pathlib.Path('parsed').touch()\n"
        "    print('private validator output')\n"
        "    print('private validator detail', file=sys.stderr)\n"
        "    codes = {'advisory': 'prometheus_runtime_scan_otel_advisory',\n"
        "             'schema': 'prometheus_runtime_scan_subject',\n"
        "             'unknown': 'prometheus_runtime_scan_otel_advisory_private',\n"
        "             'severity': 'prometheus_runtime_scan_severity',\n"
        "             'secret': 'prometheus_runtime_scan_secret'}\n"
        "    if os.environ['FAULT'] in codes:\n"
        "        raise QualificationError(codes[os.environ['FAULT']])\n"
        "    if os.environ['FAULT'] == 'parser-error':\n"
        "        raise ValueError('synthetic private detail')\n",
        encoding="utf-8",
    )
    digest = hashlib.sha256(scan_control.read_bytes()).hexdigest()
    if fault == "wrong-control":
        scan_control.write_text(
            "from pathlib import Path\n"
            "Path('untrusted-loaded').touch()\n"
            "raise ValueError('untrusted scanner ran')\n",
            encoding="utf-8",
        )
    empty_ignore = tmp_path / "empty-ignore"
    empty_ignore.touch()
    for name in ("docker", "trivy"):
        command = tmp_path / name
        command.write_text(
            f"#!{sys.executable}\n" + r"""
import os, sys
from pathlib import Path
args = sys.argv[1:]
fault = os.environ["FAULT"]
if Path(sys.argv[0]).name == "docker":
    assert args == ["image", "inspect", "--format", "{{.Id}}", os.environ["PROMETHEUS_RUNTIME_REF"]]
    print("private inspect detail", file=sys.stderr)
    if fault == "inspect-error":
        raise SystemExit(22)
    print(os.environ["OBSERVED_ID"])
elif args[0] == "image":
    assert args[-1] == os.environ["OBSERVED_ID"]
    print("private scan output")
    print("private scan detail", file=sys.stderr)
    report = Path(args[args.index("--output") + 1])
    assert not report.exists()
    if fault == "symlink":
        report.symlink_to(Path.cwd() / "scan-control.py")
    elif fault != "missing":
        report.write_bytes(b"" if fault == "empty" else b"full raw report")
    if fault == "scan-error":
        raise SystemExit(23)
else:
    assert args[0] == "convert" and Path(args[-1]).read_bytes() == b"full raw report"
    Path("converted").touch()
    print("private decision table")
    print("private decision detail", file=sys.stderr)
    if fault == "decision-reject":
        raise SystemExit(1)
    if fault == "decision-error":
        raise SystemExit(24)
""",
            encoding="utf-8",
        )
        command.chmod(0o700)
    image_id = "sha256:" + "1" * 64
    result = subprocess.run(
        [bash, "-c", script],
        cwd=tmp_path,
        env={
            "PATH": str(tmp_path) + os.pathsep + os.environ["PATH"],
            "TRIVY_BIN": str(tmp_path / "trivy"),
            "TRIVY_IGNORE_FILE": str(empty_ignore),
            "PROMETHEUS_RUNTIME_REF": "ghcr.io/example/prometheus@sha256:" + "2" * 64,
            "PROMETHEUS_NATIVE_IMAGE_ID": image_id,
            "PROMETHEUS_SCAN_CONTROL_SHA256": digest,
            "OBSERVED_ID": "sha256:" + "3" * 64 if fault == "wrong-subject" else image_id,
            "RUNNER_TEMP": str(tmp_path),
            "GITHUB_RUN_ID": "91",
            "GITHUB_RUN_ATTEMPT": "1",
            "FAULT": fault,
        },
        capture_output=True,
        check=False,
        timeout=30,
    )
    assert not (work / "untrusted-loaded").exists()
    assert result.returncode == status, result.stderr
    assert result.stderr == (f"{reason}\n".encode() if reason else b"")
    report_digest = hashlib.sha256(b"full raw report").hexdigest()
    accepted = f"Prometheus full scan accepted {image_id} {report_digest}\n".encode()
    assert result.stdout == (accepted if fault == "none" else b"")
    parsed = fault in (
        "none",
        "advisory",
        "schema",
        "severity",
        "secret",
        "unknown",
        "parser-error",
    )
    assert (work / "converted").exists() == (
        parsed or fault in ("decision-reject", "decision-error", "wrong-control")
    )
    assert (work / "parsed").exists() == parsed
    assert not list(work.glob("full-scan.*"))
    assert not scan_control.exists()
    assert b"synthetic private detail" not in result.stderr
    assert b"untrusted scanner ran" not in result.stderr


def test_cd_has_no_prometheus_candidate_publication_carrier() -> None:
    workflow_text = CD_WORKFLOW_PATH.read_text(encoding="utf-8")
    workflow = yaml.safe_load(workflow_text)
    assert isinstance(workflow, dict)
    triggers = workflow.get("on", workflow.get(True))
    jobs = workflow.get("jobs")
    assert isinstance(triggers, dict)
    assert isinstance(jobs, dict)

    dispatch = triggers["workflow_dispatch"]
    assert set(dispatch) == {"inputs"}
    assert set(dispatch["inputs"]) == {
        "caddy_compiler_recovery",
        "postgres_mode",
        "source_sha",
        "alertmanager_mode",
        "alertmanager_qualification_run",
        "alertmanager_qualification_artifact",
        "alertmanager_qualification_source",
        "alertmanager_support_run",
        "alertmanager_support_artifact",
        "alertmanager_support_source",
        "alertmanager_candidate_run",
        "alertmanager_candidate_artifact",
        "alertmanager_candidate_source",
        "alertmanager_pr",
    }
    assert dispatch["inputs"]["postgres_mode"]["options"] == [
        "disabled",
        "synthetic-probe",
        "reuse",
    ]
    assert dispatch["inputs"]["postgres_mode"]["default"] == "disabled"
    assert dispatch["inputs"]["alertmanager_mode"]["default"] == "disabled"
    assert dispatch["inputs"]["alertmanager_mode"]["options"] == [
        "disabled",
        "module-qualify",
        "support-inspect",
        "build",
        "publish",
    ]
    alert = jobs["alertmanager-module-qualification"]
    assert "github.event_name == 'workflow_dispatch'" in alert["if"]
    assert "github.run_attempt == 1" in alert["if"]
    assert "github.repository == 'Katsiarynakavaleuskaya/PulsePlate'" in alert["if"]
    assert alert["permissions"] == {"contents": "read", "actions": "read", "pull-requests": "read"}
    assert 'test "$ALERTMANAGER_MODE" = module-qualify' in alert["steps"][0]["run"]
    assert "prometheus-grpc-candidate-publish" not in jobs
    assert workflow["permissions"] == {
        "actions": "read",
        "contents": "read",
        "id-token": "write",
        "packages": "write",
    }
    for rejected_carrier in (
        "expected_head_sha",
        "publish-prometheus-grpc-v1.83.1-ae54350536bd",
        "PULSEPLATE_PROMETHEUS_GHCR_TOKEN",
        "scripts/ci/prometheus_derivative_candidate.py",
    ):
        assert rejected_carrier not in workflow_text


def test_prometheus_cd_registry_credential_route_preserves_base_execution_boundary() -> None:
    """Historical node name; fixed reviewed control now replaces executable base capability."""
    workflow = yaml.safe_load(CD_WORKFLOW_PATH.read_text(encoding="utf-8"))
    job = workflow["jobs"]["prometheus-image-security-pr"]
    ordered = job["steps"]
    steps = {step["name"]: step for step in ordered}
    names = [step["name"] for step in ordered]
    initial_pr = steps["Checkout immutable PR head Prometheus contracts"]
    assert initial_pr["if"] == "${{ github.event_name == 'pull_request' }}"
    assert initial_pr["with"] == {
        "persist-credentials": False,
        "fetch-depth": 0,
        "ref": "${{ github.event.pull_request.head.sha }}",
    }
    initial_published = steps["Checkout immutable published Prometheus contracts"]
    assert (
        initial_published["if"]
        == "${{ github.event_name == 'push' || github.event_name == 'schedule' }}"
    )
    assert initial_published["with"] == {
        "persist-credentials": False,
        "fetch-depth": 0,
        "ref": "${{ github.sha }}",
    }
    assert [
        step["name"]
        for step in ordered
        if str(step.get("uses", "")).startswith("actions/checkout@")
    ] == [
        initial_pr["name"],
        initial_published["name"],
        "Checkout fixed trusted Prometheus control",
        "Checkout separately designated AM controller",
    ]
    event = steps["Validate exact Prometheus checkout revisions"]
    assert "secrets." not in str(event)
    assert 'head, base = sha(pr["head"].get("sha")), sha(pr["base"].get("sha"))' in event["run"]
    assert 'output.write("head=" + head + "\\nbase=" + base + "\\n")' in event["run"]
    assert "checkout_ref" not in str(job)
    route = steps["Classify the fixed regular Prometheus source blobs"]
    assert route["id"] == "prometheus-route" and "secrets." not in str(route)
    assert set(route["env"]) == {"PROMETHEUS_EVENT_HEAD", "PROMETHEUS_EVENT_BASE"}
    for invariant in (
        '"--no-replace-objects"',
        '"GIT_CONFIG_NOSYSTEM": "1"',
        '"GIT_CONFIG_GLOBAL": "/dev/null"',
        'fields[:2] == [b"100644", b"blob"]',
        'paths = (*trusted["PRODUCER_FILES"], trusted["MANIFEST_PATH"])',
        "source_blob(base, path)",
        "source_blob(head, path)",
        '"Prometheus_source_object_HOLD"',
        '"Prometheus_manifest_object_HOLD"',
        'elif os.environ["GITHUB_EVENT_NAME"] in ("push", "schedule"):',
    ):
        assert invariant in route["run"]
    assert route["run"].count('trusted["classify_source_change"](previous, current)') == 1
    assert 'require(git("rev-parse", "HEAD").strip().decode() == head' in route["run"]
    assert '"historical_helper_change": "historical_pr_candidate"' in route["run"]
    consumer = steps["Admit retained PR candidate or published immutable subject"]
    assert consumer["id"] == "prometheus-image"
    assert consumer["env"]["GHCR_READ_TOKEN"] == (
        "${{ github.event_name == 'pull_request' && steps.prometheus-evidence.outcome == 'success' && steps.prometheus-evidence.outputs.mode == 'unchanged_pr_published' && secrets.GITHUB_TOKEN || github.event_name != 'pull_request' && steps.prometheus-route.outputs.mode == 'trusted_published' && secrets.GHCR_READ_TOKEN || '' }}"
    )
    assert "changed_pr_candidate | historical_pr_candidate)" in consumer["run"]
    assert "Prometheus_candidate_registry_HOLD" in consumer["run"]
    assert '*) echo "Prometheus credential route HOLD" >&2; exit 1' in consumer["run"]
    assert 'if [ "$GITHUB_EVENT_NAME" = pull_request ]; then' in consumer["run"]
    assert 'test "$PROMETHEUS_CREDENTIAL_ROUTE" = trusted_published' in consumer["run"]
    assert "scripts.ci.prometheus_source_image --operation consume" in consumer["run"]
    control = steps["Checkout fixed trusted Prometheus control"]
    cleanup = steps["Remove fixed trusted Prometheus control checkout"]
    assert re.fullmatch(r"[0-9a-f]{40}", control["with"]["ref"])
    assert control["with"]["persist-credentials"] is False
    assert control["with"]["sparse-checkout"] == "scripts/ci/prometheus_source_image.py"
    assert control["if"] == "${{ success() && github.event_name == 'pull_request' }}"
    assert cleanup["if"] == (
        "${{ always() && github.event_name == 'pull_request' && "
        "(steps.prometheus-control-checkout.outcome == 'success' || "
        "steps.prometheus-control-checkout.outcome == 'failure') }}"
    )
    control_bytes = pinned_prometheus_control_bytes(REPO_ROOT, control["with"]["ref"])
    for script in (
        route["run"],
        steps["Select authenticated Prometheus PR evidence"]["run"],
        consumer["run"],
    ):
        assert "Prometheus_control_interface_HOLD" in script
        _assert_prometheus_control_tuple(script, control["with"]["ref"], control_bytes)
    assert 'trusted["consume_image"](work, material' in consumer["run"]
    assert "scan_control = raw" in consumer["run"]
    assert "scanner.write(scan_control)" in consumer["run"]
    assert '"native_image_id": result["native_image"]["Id"]' in consumer["run"]
    assert (
        'install -m 0600 scripts/ci/prometheus_source_image.py "$scan_control"' in consumer["run"]
    )
    assert 'trusted["one_object"](raw).get("admission")' in consumer["run"]
    assert 'admission != result["admission"]' in consumer["run"]
    assert "Prometheus_unchanged_result_HOLD" in consumer["run"]
    assert "Prometheus_unchanged_admission_HOLD" in consumer["run"]
    assert "Require the trusted base published consumer capability" not in names
    assert "Bind the unchanged PR admission after trusted cleanup" not in names
    expected_order = [
        event["name"],
        initial_pr["name"],
        initial_published["name"],
        control["name"],
        route["name"],
        "Select authenticated Prometheus PR evidence",
        "Wait for the exact trusted Prometheus publisher",
        consumer["name"],
        cleanup["name"],
        "Require separately designated AM controller",
        "Checkout separately designated AM controller",
        "Prepare exact AM subject before material execution",
        "Check canonical Prometheus config with exact-image promtool",
        "Scan exact Prometheus image without suppressions",
        "Scan accepted AM and execute all four current controls",
        "Remove designated AM controller after credential cleanup",
        "Select AM Python without dependency or SDK installation",
    ]
    assert [names.index(name) for name in expected_order] == sorted(
        names.index(name) for name in expected_order
    )


def test_prometheus_security_smoke_reuses_canonical_native_parser() -> None:
    workflow = yaml.safe_load(CD_WORKFLOW_PATH.read_text(encoding="utf-8"))
    jobs = workflow.get("jobs")
    assert isinstance(jobs, dict)
    security_job = jobs.get("prometheus-image-security-pr")
    assert isinstance(security_job, dict)
    steps = security_job.get("steps")
    assert isinstance(steps, list)
    smoke = next(
        step
        for step in steps
        if isinstance(step, dict)
        and step.get("name") == "Prove synthetic non-root header and named-volume runtime"
    )
    script = smoke.get("run")
    assert isinstance(script, str)

    assert 'scalar(up{job="pulseplate-obs1b-synthetic-self"})' in script
    assert (
        "from scripts.verify_premium_alias_telemetry import VerificationError, "
        "_parse_promtool_sample" in script
    )
    assert "_parse_promtool_sample(Path(sys.argv[1]).read_bytes())" in script
    assert "except VerificationError:" in script
    assert "value != 1.0" in script
    assert 'payload.get("data")' not in script
    assert 'payload.get("status")' not in script
    assert "resultType" not in script

    native_scalar = b'[1787504507.565,"1"]'
    native_vector = b'[{"metric":{},"value":[1787504507.821,"1"]}]'
    assert verifier._parse_promtool_sample(native_scalar) == (1787504507.565, 1.0)
    assert verifier._parse_promtool_sample(native_vector) == (1787504507.821, 1.0)


def test_self_hosted_preflight_and_deploy_bind_same_exact_image_ref() -> None:
    workflow = yaml.safe_load(CD_WORKFLOW_PATH.read_text(encoding="utf-8"))
    jobs = workflow.get("jobs")
    assert isinstance(jobs, dict)
    job = jobs.get("deploy-production-self-hosted")
    assert isinstance(job, dict)
    steps = job.get("steps")
    assert isinstance(steps, list)
    named_steps = {
        step.get("name"): step
        for step in steps
        if isinstance(step, dict) and isinstance(step.get("name"), str)
    }
    preflight = named_steps["Preflight production deploy on self-hosted runner"].get("run")
    deploy = named_steps["Deploy on self-hosted runner (pinned digest)"].get("run")
    assert isinstance(preflight, str)
    assert isinstance(deploy, str)

    exact_export = (
        'export IMAGE_REF="ghcr.io/${{ needs.build-production.outputs.image_name }}@'
        '${{ needs.build-production.outputs.digest }}"'
    )
    assert preflight.count(exact_export) == 1
    assert deploy.count(exact_export) == 1
    assert preflight.index(exact_export) < preflight.index(
        "bash scripts/deploy_production.sh --preflight-only"
    )
    assert "${IMAGE_REF:-" not in preflight
    assert "PROD_DEPLOY_MODE" not in preflight


@pytest.mark.parametrize(
    "filename,job,credential",
    [
        ("ci.yml", "lint", "${{ secrets.GITHUB_TOKEN }}"),
        ("cd.yml", "obs2a-checkpoint-native", "${{ secrets.GHCR_READ_TOKEN }}"),
    ],
)
def test_checkpoint_native_consumer_precedes_secret_free_child(
    filename: str, job: str, credential: str
) -> None:
    workflow = yaml.safe_load((REPO_ROOT / ".github/workflows" / filename).read_text())
    selected = workflow["jobs"][job]
    assert selected["permissions"] == {
        "contents": "read",
        "actions": "read",
        "pull-requests": "read",
        "packages": "read",
    }
    if filename == "ci.yml":
        assert "environment" not in selected
    else:
        assert selected.get("environment") == "staging"
    step = next(
        s
        for s in selected["steps"]
        if s.get("name", "").startswith("Native ") and "OBS2A" in s["name"]
    )
    script = step["run"]
    if filename == "ci.yml":
        assert not {"GH_TOKEN", "GITHUB_TOKEN", "GHCR_READ_TOKEN"} & step["env"].keys()
        consumer = next(s for s in selected["steps"] if s.get("id") == "checkpoint-image")
        assert consumer["env"]["GH_TOKEN"] == consumer["env"]["GITHUB_TOKEN"] == credential
        assert consumer["env"]["GHCR_READ_TOKEN"] == (
            "${{ steps.checkpoint-evidence.outcome == 'success' && steps.checkpoint-evidence.outputs.mode == 'unchanged_pr_published' && secrets.GITHUB_TOKEN || '' }}"
        )
        assert 'trusted["consume_image"](work, material' in consumer["run"]
        setup = next(
            s for s in selected["steps"] if s.get("uses") == "./.github/actions/python-setup"
        )
        cleanup = next(
            s
            for s in selected["steps"]
            if s.get("name") == "Remove fixed trusted Prometheus control checkout"
        )
        assert (
            selected["steps"].index(consumer)
            < selected["steps"].index(cleanup)
            < selected["steps"].index(setup)
            < selected["steps"].index(step)
        )
    else:
        consumer = next(
            s
            for s in selected["steps"]
            if s.get("name") == "Consume exact Prometheus before main native fixtures"
        )
        assert consumer["env"]["GHCR_READ_TOKEN"] == credential
        assert (
            consumer["env"]["GH_TOKEN"]
            == consumer["env"]["GITHUB_TOKEN"]
            == "${{ secrets.GITHUB_TOKEN }}"
        )
        assert selected["steps"].index(consumer) < selected["steps"].index(step)
        assert "--operation consume" in consumer["run"] and "--operation consume" not in script
        assert not {"GH_TOKEN", "GITHUB_TOKEN", "GHCR_READ_TOKEN"} & step["env"].keys()
        assert consumer["timeout-minutes"] == 18
        assert step["timeout-minutes"] == "${{ fromJSON(env.ALERTMANAGER_GENERIC_NATIVE_MINUTES) }}"
    child = next(
        line.strip()
        for line in script.splitlines()
        if line.strip().startswith("sudo /usr/bin/env -i ")
    )
    assert not any(
        value in child for value in ("GH_TOKEN", "GITHUB_TOKEN", "GHCR_READ_TOKEN", "DOCKER_CONFIG")
    )
    assert (
        'native_python="$(command -v python)"'
        if filename == "ci.yml"
        else 'native_python="$AM_HOST_PYTHON"'
    ) in script
    assert 'exit "$native_status"' in script and 'exit "$capture_status"' in script
    assert not any("login-action" in str(s.get("uses", "")) for s in selected["steps"])


@pytest.mark.parametrize("symlink_position", [None, 0, 1, 2])
@pytest.mark.parametrize("old_and_list_oracle", [False, True])
def test_trusted_ssh_file_loop_rejects_matching_symlink_before_file_effects(
    tmp_path: Path,
    symlink_position: int | None,
    old_and_list_oracle: bool,
) -> None:
    """Execute only the extracted local boundary with synthetic files, never SSH/deployment."""
    workflow = yaml.safe_load(CD_WORKFLOW_PATH.read_text())
    step = next(
        item
        for item in workflow["jobs"]["deploy-production"]["steps"]
        if item.get("name") == "Deploy to production over SSH (pinned digest)"
    )
    actual = step["with"]["script"]
    start = actual.index('for trusted in "$tmp_script"')
    end = actual.index("\nbundle_name=", start)
    snippet = actual[start:end]
    fixed = '[ ! -L "$trusted" ]\n  [ -f "$trusted" ]'
    assert fixed in snippet
    if old_and_list_oracle:
        snippet = snippet.replace(fixed, '[ ! -L "$trusted" ] && [ -f "$trusted" ]')
    assert '/bin/bash "$tmp_script" --preflight-only' in actual
    snippet = "set -euo pipefail\n" + snippet + '\n/bin/bash "$tmp_script" --preflight-only\n'
    tools = tmp_path / "trusted-tools"
    tools.mkdir(mode=0o700)
    trace = tmp_path / "effects"
    contents = [
        b'#!/bin/sh\nprintf "launch\\n" >> "$CONTROL_TRACE"\n',
        b"# synthetic Prometheus helper\n",
        b"# synthetic AM helper\n",
    ]
    files = [tools / name for name in ("deploy.sh", "prometheus.py", "alertmanager.py")]
    for path, content in zip(files, contents):
        path.write_bytes(content)
        path.chmod(0o640)
    target = tmp_path / "owned-target-outside-tool-directory"
    if symlink_position is not None:
        target.write_bytes(contents[symlink_position])
        target.chmod(0o640)
        files[symlink_position].unlink()
        files[symlink_position].symlink_to(target)
        assert files[symlink_position].read_bytes() == contents[symlink_position]
        assert files[symlink_position].lstat().st_uid == os.geteuid()
        assert files[symlink_position].lstat().st_nlink == 1
    commands = tmp_path / "commands"
    commands.mkdir()
    native_observer = f"#!{sys.executable}\n" + r"""
import hashlib
import os
from pathlib import Path
import sys
name = Path(sys.argv[0]).name
args = sys.argv[1:]
trace = Path(os.environ["CONTROL_TRACE"])
def record(value):
    with trace.open("a") as stream:
        stream.write(value + "\n")
if name == "stat":
    assert args[:2] == ["-c", "%u:%h"] and len(args) == 3
    path = Path(args[2])
    record("stat|" + str(path))
    value = path.lstat()
    print(str(value.st_uid) + ":" + str(value.st_nlink))
elif name == "sha256sum":
    assert len(args) == 1
    path = Path(args[0])
    record("hash|" + str(path))
    print(hashlib.sha256(path.read_bytes()).hexdigest() + "  " + str(path))
elif name == "chmod":
    assert args[:2] == ["600", "--"] and len(args) == 5
    record("chmod")
    for raw in args[2:]:
        path = Path(raw)
        assert path.resolve().is_relative_to(Path(os.environ["CONTROL_ROOT"]))
        path.chmod(0o600)
else:
    raise AssertionError(name)
"""
    for name in ("stat", "sha256sum", "chmod"):
        command = commands / name
        command.write_text(native_observer)
        command.chmod(0o700)
    environment = {
        "PATH": str(commands) + os.pathsep + os.defpath,
        "HOME": str(tmp_path),
        "LANG": "C",
        "tmp_script": str(files[0]),
        "PROMETHEUS_CONTRACT_HELPER": str(files[1]),
        "ALERTMANAGER_CONTRACT_HELPER": str(files[2]),
        "DEPLOY_SCRIPT_SHA256": hashlib.sha256(contents[0]).hexdigest(),
        "PROMETHEUS_HELPER_SHA256": hashlib.sha256(contents[1]).hexdigest(),
        "ALERTMANAGER_HELPER_SHA256": hashlib.sha256(contents[2]).hexdigest(),
        "CONTROL_TRACE": str(trace),
        "CONTROL_ROOT": str(tmp_path),
    }
    bash = shutil.which("bash")
    assert bash is not None
    result = subprocess.run(
        [bash, "-c", snippet],
        env=environment,
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    events = trace.read_text().splitlines() if trace.exists() else []
    if symlink_position is None:
        assert result.returncode == 0, result.stdout + result.stderr
        assert events == [
            *("stat|" + str(path) for path in files),
            *("hash|" + str(path) for path in files),
            "chmod",
            "launch",
        ]
        assert all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in files)
    elif old_and_list_oracle:
        # Counterfactual reproduces the original bug despite matching hash/owner/link count.
        assert result.returncode == 0, result.stdout + result.stderr
        assert "stat|" + str(files[symlink_position]) in events
        assert events[-2:] == ["chmod", "launch"]
        assert stat.S_IMODE(target.stat().st_mode) == 0o600
    else:
        assert result.returncode != 0
        assert events == ["stat|" + str(path) for path in files[:symlink_position]]
        assert stat.S_IMODE(target.stat().st_mode) == 0o640
        assert all(stat.S_IMODE(path.stat().st_mode) == 0o640 for path in files)
        assert target.read_bytes() == contents[symlink_position]


def test_am_current_Q_S_producer_have_closed_sources_and_complete_owned_budgets() -> None:
    """This is producer qualification; the separate publisher retains its own admission."""
    workflow = yaml.safe_load(CD_WORKFLOW_PATH.read_text(encoding="utf-8"))
    jobs = workflow["jobs"]
    for name, mode in (
        ("alertmanager-module-qualification", "module-qualify"),
        ("alertmanager-input-inspection", "support-inspect"),
        ("alertmanager-candidate-build", "build"),
    ):
        job = jobs[name]
        assert job["if"] == (
            f"github.event_name == 'workflow_dispatch' && inputs.alertmanager_mode == '{mode}' "
            "&& github.repository == 'Katsiarynakavaleuskaya/PulsePlate' && github.repository_id == '1043311030' "
            "&& github.actor == 'Katsiarynakavaleuskaya' && github.actor_id == '169792616' "
            "&& github.triggering_actor == github.actor && github.run_attempt == 1 "
            "&& ((github.ref == 'refs/heads/main' && github.ref_protected == true) "
            "|| github.ref == 'refs/heads/codex/obs2a-rolling-staging-30d') "
            "&& inputs.source_sha == github.sha && inputs.postgres_mode == 'disabled' "
            "&& inputs.caddy_compiler_recovery == ''"
        )
        assert job["env"]["ALERTMANAGER_PRODUCER_PR"] == (
            "${{ github.ref == 'refs/heads/main' && '2508' || '2507' }}"
        )
        assert set(job["permissions"].values()) == {"read"}
        assert "needs" not in job and "environment" not in job
        checkout, clean = job["steps"][1:3] if mode == "module-qualify" else job["steps"][:2]
        assert checkout["uses"] == "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1"
        assert checkout["with"] == {
            "ref": "${{ github.sha }}",
            "fetch-depth": 0,
            "persist-credentials": False,
        }
        assert clean["name"] == "Require clean AM source before executable imports"
        assert clean["env"] == {"GH_TOKEN": "${{ secrets.GITHUB_TOKEN }}"}
        assert clean["run"] == jobs["alertmanager-module-qualification"]["steps"][2]["run"]
        assert "--others --ignored --exclude-standard" in clean["run"]
        assert "--others --exclude-standard" in clean["run"]
        assert "git clean" not in clean["run"]
    qualification = jobs["alertmanager-module-qualification"]
    assert qualification["timeout-minutes"] == 25
    assert sum(step["timeout-minutes"] for step in qualification["steps"]) == 24
    assert (
        int(qualification["env"]["ALERTMANAGER_QUALIFY_SECONDS"])
        + int(workflow["env"]["ALERTMANAGER_CLEANUP_SECONDS"])
        <= 16 * 60
    )
    qualifier = next(
        step for step in qualification["steps"] if "metadata-only clock" in step["name"]
    )
    assert '--output-dir "$RUNNER_TEMP/alertmanager-module-' in qualifier["run"]
    assert "build/docker-sources" not in qualifier["run"]
    support = jobs["alertmanager-input-inspection"]
    assert support["timeout-minutes"] == 61
    assert (
        sum(step["timeout-minutes"] for step in support["steps"]) == support["timeout-minutes"] - 1
    )
    producer = jobs["alertmanager-candidate-build"]
    assert (
        producer["timeout-minutes"]
        == "${{ fromJSON(vars.ALERTMANAGER_PRODUCER_JOB_MINUTES || '180') }}"
    )
    assert producer["env"]["ALERTMANAGER_PRODUCER_JOB_MINUTES"] == producer["timeout-minutes"]
    limits = {**workflow["env"], **producer["env"]}
    phases = sum(
        int(limits["ALERTMANAGER_" + part])
        for part in (
            "PREP_SECONDS",
            "PAIR_SECONDS",
            "SECURITY_SECONDS",
            "NATIVE_SECONDS",
            "NATIVE_CLEANUP_SECONDS",
        )
    )
    helper = (
        phases
        + int(limits["ALERTMANAGER_PRODUCER_MATERIAL_SECONDS"])
        + int(limits["ALERTMANAGER_PRODUCER_OTHER_CLEANUP_SECONDS"])
    )
    assert helper == int(limits["ALERTMANAGER_PRODUCER_SECONDS"]) == 136 * 60
    assert helper + 120 == int(limits["ALERTMANAGER_PRODUCER_STEP_MINUTES"]) * 60
    assert 4 * int(limits["ALERTMANAGER_CLEANUP_SECONDS"]) + int(
        limits["ALERTMANAGER_PRODUCER_FAILURE_SECONDS"]
    ) + int(limits["ALERTMANAGER_PRODUCER_RETENTION_SECONDS"]) + 75 == int(
        limits["ALERTMANAGER_PRODUCER_OTHER_CLEANUP_SECONDS"]
    )
    assert helper // 60 + 1 + 10 + 5 + 12 + 16 == 180
    checkout = producer["steps"][0]
    assert checkout["with"]["ref"] == "${{ github.sha }}"
    assert checkout["with"]["fetch-depth"] == 0
    assert checkout["with"]["persist-credentials"] is False
    install = next(
        step
        for step in producer["steps"]
        if step["name"] == "Select AM Python without dependency or SDK installation"
    )
    assert install["with"]["skip-base-install"] == "true"
    candidate = producer["steps"][-2]
    assert candidate["env"]["SOURCE_SHA"] == "${{ inputs.source_sha }}"
    assert candidate["env"]["AM_HOST_PYTHON"] == "${{ steps.am-python.outputs.python }}"
    assert 'test "$checkout_sha" = "$SOURCE_SHA"' in candidate["run"]
    for kind in ("qualification", "support"):
        for field in ("run", "artifact", "source"):
            operand = f"{kind}_{field}"
            expected = "${{ inputs.alertmanager_" + operand + " }}"
            assert candidate["env"][operand.upper()] == expected
            assert f'--alertmanager-{kind}-{field} "${operand.upper()}"' in candidate["run"]
    assert producer["steps"][-1]["with"]["include-hidden-files"] is True
    assert producer["permissions"] == {
        "contents": "read",
        "actions": "read",
        "pull-requests": "read",
        "packages": "read",
    }


@pytest.mark.parametrize(
    ("job", "mode"),
    [
        ("alertmanager-module-qualification", "module-qualify"),
        ("alertmanager-input-inspection", "support-inspect"),
        ("alertmanager-candidate-build", "build"),
        ("alertmanager-main-publication", "publish"),
    ],
)
def test_alertmanager_producer_authenticates_the_native_dispatch(
    tmp_path: Path, job: str, mode: str
) -> None:
    """Run the shared admission with native jq, synthetic API replies and a fixed Git graph."""
    bash = shutil.which("bash", path=os.defpath)
    assert bash and shutil.which("jq", path=os.defpath)
    workflow = yaml.safe_load(CD_WORKFLOW_PATH.read_bytes())
    guard = workflow["jobs"][job]["steps"][2 if mode == "module-qualify" else 1]
    base = "81500b693bc4e7b7186829182e49712a0dc6a33a"  # pragma: allowlist secret - reviewed main
    candidate = (
        "54dc9d25d821a70a9e667bc5f420336d9ee9b47e"  # pragma: allowlist secret - public Git SHA
    )
    historical_base = "828b282673a6ecb12c64c7bbc02881f38c8d7453"  # pragma: allowlist secret - #2513
    owner = "Katsiarynakavaleuskaya"
    repo = {"id": 1043311030, "full_name": owner + "/PulsePlate"}
    branch = "codex/caddy-retained-ordinary-consumer"
    proposal_branch = "codex/obs2a-rolling-staging-30d"
    proposal_base = (
        "8573a3f022db1b3599721a2cf26e9d6002ec76e3"  # pragma: allowlist secret - public main
    )
    event = tmp_path / "dispatch.json"
    selectors = {"alertmanager_mode": mode, "postgres_mode": "disabled"}
    if mode != "module-qualify":
        selectors.update(
            alertmanager_qualification_run="101",
            alertmanager_qualification_artifact="102",
        )
    if mode in ("build", "publish"):
        selectors.update(
            alertmanager_support_run="201",
            alertmanager_support_artifact="202",
        )
    if mode == "publish":
        selectors.update(
            alertmanager_candidate_run="301",
            alertmanager_candidate_artifact="302",
            alertmanager_pr="2508",
        )
    stubs = r"""
    # Capture the failing command in the dispatch shell, including failed API assignments.
    trap 'printf "failed-command=%s\n" "$BASH_COMMAND" >&2' ERR
    gh() {
      test "$GH_TOKEN" = synthetic
      case "$*" in
        "api repos/$GITHUB_REPOSITORY/pulls/2508") printf '%s\n' "$PR_JSON" ;;
        "api repos/$GITHUB_REPOSITORY/pulls/2507") printf '%s\n' "$PR_JSON" ;;
        "api repos/$GITHUB_REPOSITORY/git/commits/$EXPECTED_HEAD") printf '%s\n' "$HEAD_JSON" ;;
        "api repos/$GITHUB_REPOSITORY/compare/$EXPECTED_C...$EXPECTED_HEAD?per_page=1") printf '%s\n' "$ANCESTRY_JSON" ;;
        "api repos/$GITHUB_REPOSITORY/git/ref/heads/main") printf '%s\n' "$REF_JSON" ;;
        "api repos/$GITHUB_REPOSITORY/git/ref/heads/codex/obs2a-rolling-staging-30d") printf '%s\n' "$REF_JSON" ;;
        *) return 64 ;;
      esac
      return "$API_EXIT"
    }
    git() {
      test -z "${GH_TOKEN+x}" || return 65
      case "$*" in
        "rev-parse HEAD") printf '%s\n' "$GITHUB_SHA" ;;
        "merge-base --is-ancestor $PROPOSAL_BASE HEAD")
          if [[ "$LOCAL_ANCESTRY_EXIT" != 0 ]]; then
            printf 'git %s\n' "$*" >&2
            return "$LOCAL_ANCESTRY_EXIT"
          fi
          ;;
        "show -s --format=%P HEAD") printf '%s\n' "$PARENTS" ;;
        "rev-parse HEAD^{tree}") printf '%s\n' "$TREE" ;;
        "-c core.fsmonitor=false ls-files --others --ignored --exclude-standard -z") printf %s "$IGNORED" ;;
        "-c core.fsmonitor=false ls-files --others --exclude-standard -z") return 0 ;;
        "-c core.fsmonitor=false diff --quiet")
          if [[ "$DIRTY_EXIT" != 0 ]]; then
            printf 'git %s\n' "$*" >&2
            return "$DIRTY_EXIT"
          fi
          ;;
        "-c core.fsmonitor=false diff --cached --quiet") return 0 ;;
        *) return 64 ;;
      esac
    }
    """
    event_check = ".repository.id == 1043311030"
    pr_check = "jq -e --arg branch"
    parent_check = 'test "$parents" = "$base"'
    ancestry_check = "jq -e --arg candidate"
    tree_check = "jq -e --arg head"
    failures = {
        "actor": 'test "$GITHUB_TRIGGERING_ACTOR" = "$GITHUB_ACTOR"',
        "mixed": event_check,
        "other-pr": pr_check,
        "historic-pr": pr_check,
        "historic-env": 'test "$ALERTMANAGER_PRODUCER_PR" = 2508',
        "historic-branch": pr_check,
        "historic-base": parent_check,
        "branch": 'test "$GITHUB_REF" = refs/heads/main',
        "old-branch": pr_check,
        "wrong-ref": "jq -e '.ref == env.GITHUB_REF",
        "api-failure": "pr=",
        "ancestry": ancestry_check,
        "wrong-candidate": ancestry_check,
        "candidate-as-head": ancestry_check,
        "head-as-main": 'test "$head" != "$GITHUB_SHA"',
        "head-missing": "head=",
        "head-commit": tree_check,
        "tree-mismatch": tree_check,
        "foreign-head": pr_check,
        "ignored": 'test "$ignored_bytes" -eq 0',
        "dirty": "git -c core.fsmonitor=false diff --quiet",
        "source": event_check,
        "publication": event_check,
        "wrong-mode": event_check,
        "main-parent": parent_check,
        "multiple-parents": parent_check,
        "main-later": pr_check,
        "main-open": pr_check,
        "main-unmerged": pr_check,
        "main-unprotected": 'test "$GITHUB_REF_PROTECTED" = true',
        "retry": 'test "$GITHUB_RUN_ATTEMPT" = 1',
    }
    if mode != "module-qualify":
        failures.update(dict.fromkeys(("wrong-q", "missing-q"), event_check))
    if mode in ("build", "publish"):
        failures.update(dict.fromkeys(("empty-s", "same-run", "invalid-s"), event_check))
    if mode == "publish":
        failures.update(
            dict.fromkeys(("same-artifact", "wrong-h", "missing-h", "same-h-run"), event_check)
        )
    branch_failures = {
        "proposal-publish": 'test "$GITHUB_JOB" != alertmanager-main-publication',
    }
    if mode != "publish":
        branch_failures = {
            "proposal-crossed-base": pr_check,
            "proposal-stale": pr_check,
            "proposal-other-ref": pr_check,
            "proposal-other-repo": pr_check,
            "proposal-draft": pr_check,
            "proposal-closed": pr_check,
            "proposal-merged": pr_check,
            "proposal-wrong-number": pr_check,
            "proposal-drift": "jq -e '.ref == env.GITHUB_REF",
            "proposal-local-ancestry": f"git merge-base --is-ancestor {proposal_base} HEAD",
            "proposal-ancestry": ancestry_check,
            "proposal-wrong-owner": 'test "$ALERTMANAGER_PRODUCER_PR" = 2507',
        }
    failures.update(branch_failures)
    good = ("main",) if mode == "publish" else ("main", "proposal")
    for fault in (*good, *failures):
        proposal = fault == "proposal" or fault in branch_failures
        source = "a" * 40
        tree = "c" * 40
        head = source if proposal else "d" * 40
        current_inputs = {**selectors, "source_sha": source}
        if mode != "module-qualify":
            current_inputs["alertmanager_qualification_source"] = source
        if mode in ("build", "publish"):
            current_inputs["alertmanager_support_source"] = source
        if mode == "publish":
            current_inputs["alertmanager_candidate_source"] = source
        topic = {
            "old-branch": "codex/dependency-alertmanager-remediation",
            "historic-branch": "codex/stabilize-main-docker-proxy-20261204",
        }.get(fault, branch)
        ref = "refs/heads/" + (branch if fault == "branch" else "main")
        if proposal:
            ref = "refs/heads/" + proposal_branch
        pr = {
            "number": {"other-pr": 2494, "historic-pr": 2513}.get(fault, 2508),
            "state": "open" if fault == "main-open" else "closed",
            "merged": fault != "main-unmerged",
            "merge_commit_sha": "b" * 40 if fault == "main-later" else source,
            "base": {
                "ref": "main",
                "sha": base,
                "repo": repo,
            },
            "head": {
                "ref": topic,
                "sha": {"head-missing": None, "head-as-main": source}.get(fault, head),
                "repo": {**repo, "id": 123} if fault == "foreign-head" else repo,
            },
        }
        if proposal:
            pr = {
                "number": 2508 if fault == "proposal-wrong-number" else 2507,
                "draft": fault == "proposal-draft",
                "state": "closed" if fault == "proposal-closed" else "open",
                "merged": fault == "proposal-merged",
                "base": {
                    "ref": "main",
                    "sha": base if fault == "proposal-crossed-base" else proposal_base,
                    "repo": repo,
                },
                "head": {
                    "ref": branch if fault == "proposal-other-ref" else proposal_branch,
                    "sha": "b" * 40 if fault == "proposal-stale" else source,
                    "repo": {**repo, "id": 123} if fault == "proposal-other-repo" else repo,
                },
            }
        live_ref = {
            "ref": ref,
            "object": {
                "type": "commit",
                "sha": "b" * 40 if fault in ("wrong-ref", "proposal-drift") else source,
            },
        }
        overrides = {
            "mixed": {"caddy_compiler_recovery": "unexpected"},
            "publication": {"alertmanager_pr": "2513" if mode == "publish" else "2508"},
            "wrong-mode": {"alertmanager_mode": "disabled"},
            "wrong-h": {"alertmanager_candidate_source": candidate},
            "missing-h": {"alertmanager_candidate_artifact": ""},
            "same-artifact": {"alertmanager_candidate_artifact": "102"},
            "same-h-run": {"alertmanager_candidate_run": "201"},
            "wrong-q": {"alertmanager_qualification_source": "b" * 40},
            "missing-q": {"alertmanager_qualification_run": ""},
            "empty-s": {"alertmanager_support_artifact": ""},
            "same-run": {"alertmanager_support_run": "101"},
            "invalid-s": {"alertmanager_support_run": "202\n"},
            "source": {"source_sha": "b" * 40},
        }
        event.write_text(
            json.dumps(
                {
                    "repository": repo,
                    "ref": ref,
                    "sender": {"type": "User", "login": owner, "id": 169792616},
                    "inputs": {
                        "caddy_compiler_recovery": "",
                        **current_inputs,
                        **overrides.get(fault, {}),
                    },
                }
            )
        )
        predecessor = proposal_base if proposal else candidate
        owner_pr = "2507" if proposal else "2508"
        run = subprocess.run(
            [bash, "-c", stubs + guard["run"]],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
            env={
                "PATH": os.defpath,
                "GH_TOKEN": "synthetic",
                "ALERTMANAGER_PRODUCER_PR": (
                    "2513" if fault in ("historic-env", "proposal-wrong-owner") else owner_pr
                ),
                "PROPOSAL_BASE": proposal_base,
                "LOCAL_ANCESTRY_EXIT": "1" if fault == "proposal-local-ancestry" else "0",
                "EXPECTED_C": predecessor,
                "EXPECTED_HEAD": head,
                "TREE": tree,
                "HEAD_JSON": json.dumps(
                    {
                        "sha": source if fault == "head-commit" else head,
                        "tree": {"sha": "e" * 40 if fault == "tree-mismatch" else tree},
                    }
                ),
                "ANCESTRY_JSON": json.dumps(
                    {
                        "base_commit": {"sha": base if fault == "wrong-candidate" else predecessor},
                        "merge_base_commit": {
                            "sha": (
                                base if fault in ("ancestry", "proposal-ancestry") else predecessor
                            )
                        },
                        "status": "identical" if fault == "candidate-as-head" else "ahead",
                    }
                ),
                "GITHUB_EVENT_NAME": "workflow_dispatch",
                "GITHUB_EVENT_PATH": str(event),
                "GITHUB_SHA": source,
                "GITHUB_WORKFLOW_SHA": source,
                "GITHUB_WORKFLOW_REF": f"{owner}/PulsePlate/.github/workflows/cd.yml@{ref}",
                "GITHUB_REPOSITORY": owner + "/PulsePlate",
                "GITHUB_REPOSITORY_ID": "1043311030",
                "GITHUB_REF": ref,
                "GITHUB_REF_PROTECTED": "false" if fault == "main-unprotected" else "true",
                "GITHUB_JOB": job,
                "GITHUB_ACTOR": owner,
                "GITHUB_ACTOR_ID": "169792616",
                "GITHUB_TRIGGERING_ACTOR": "other" if fault == "actor" else owner,
                "GITHUB_RUN_ATTEMPT": "2" if fault == "retry" else "1",
                "PR_JSON": json.dumps(pr),
                "REF_JSON": json.dumps(live_ref),
                "PARENTS": {
                    "main-parent": "b" * 40,
                    "historic-base": historical_base,
                    "multiple-parents": base + " " + head,
                }.get(fault, base),
                "API_EXIT": "1" if fault == "api-failure" else "0",
                "IGNORED": "ignored" if fault == "ignored" else "",
                "DIRTY_EXIT": "1" if fault == "dirty" else "0",
            },
        )
        if fault in good:
            assert run.returncode == 0 and not run.stderr, (mode, run.stderr)
        else:
            assert run.returncode == 1, (mode, fault, run.stderr)
            assert "failed-command=" in run.stderr, (mode, fault, run.stderr)
            assert failures[fault] in run.stderr, (mode, fault, run.stderr)


def test_alertmanager_publication_owns_complete_budget_without_other_job_changes() -> None:
    workflow = yaml.safe_load(CD_WORKFLOW_PATH.read_text())
    job = workflow["jobs"]["alertmanager-main-publication"]
    env = {**workflow["env"], **job["env"]}
    assert (
        job["timeout-minutes"]
        == "${{ fromJSON(vars.ALERTMANAGER_PUBLISHER_JOB_MINUTES || '340') }}"
    )
    assert env["ALERTMANAGER_PUBLISHER_JOB_MINUTES"] == job["timeout-minutes"]
    assert job["env"]["ALERTMANAGER_PRODUCER_PR"] == "2508"
    assert job["steps"][1] == workflow["jobs"]["alertmanager-module-qualification"]["steps"][2]
    native = int(env["ALERTMANAGER_NATIVE_SECONDS"]) + int(
        env["ALERTMANAGER_NATIVE_CLEANUP_SECONDS"]
    )
    input_seconds = int(env["ALERTMANAGER_PUBLISHER_INPUT_SECONDS"])
    assert "ALERTMANAGER_PUBLISHER_INPUT_SECONDS" not in workflow["env"]
    assert input_seconds > int(env["ALERTMANAGER_PREP_SECONDS"])
    # Preparation, rebind, publication entry and the immediate pre-copy read.
    helper = (
        4 * input_seconds
        + int(env["ALERTMANAGER_SECURITY_SECONDS"])
        + 2 * native
        + int(env["ALERTMANAGER_PUBLICATION_SECONDS"])
        + int(env["ALERTMANAGER_PUBLISHER_OTHER_CLEANUP_SECONDS"])
    )
    assert helper == int(env["ALERTMANAGER_PUBLISHER_SECONDS"])
    other = (
        3 * int(env["ALERTMANAGER_CLEANUP_SECONDS"])
        + int(env["ALERTMANAGER_PUBLISHER_API_CLEANUP_SECONDS"])
        + int(env["ALERTMANAGER_PUBLISHER_FAILURE_SECONDS"])
        + int(env["ALERTMANAGER_PUBLISHER_RETENTION_SECONDS"])
    )
    assert other == int(env["ALERTMANAGER_PUBLISHER_OTHER_CLEANUP_SECONDS"])
    steps = {step["name"]: step for step in job["steps"]}
    assert (
        steps[
            "Publish the accepted AM bytes after canonical merged-main package and tag admission"
        ]["timeout-minutes"]
        == "${{ fromJSON(env.ALERTMANAGER_PUBLISHER_STEP_MINUTES) }}"
    )
    assert int(env["ALERTMANAGER_PUBLISHER_STEP_MINUTES"]) * 60 >= helper + 120
    assert job["permissions"] == {
        "contents": "read",
        "actions": "read",
        "pull-requests": "read",
        "packages": "write",
    }
    assert workflow["jobs"]["alertmanager-retained-candidate"]["timeout-minutes"] == 80


def _assert_prometheus_control_tuple(script: str, revision: str, raw: bytes) -> None:
    """Every fixed execution identity must agree with the actual pinned regular blob."""
    blob = hashlib.sha1(
        b"blob " + str(len(raw)).encode("ascii") + b"\0" + raw, usedforsecurity=False
    ).hexdigest()
    assert f"len(raw) != {len(raw)}" in script
    assert hashlib.sha256(raw).hexdigest() in script
    assert f"100644 blob {blob}\\tscripts/ci/prometheus_source_image.py\\0" in script
    assert revision in script


@pytest.mark.parametrize(
    "filename,job_name", [("cd.yml", "prometheus-image-security-pr"), ("ci.yml", "lint")]
)
@pytest.mark.parametrize("phase", ("classify", "select", "consume"))
@pytest.mark.parametrize("field", ("length", "digest", "blob", "revision", "mode"))
def test_fixed_prometheus_controller_tuple_rejects_one_stale_identity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    filename: str,
    job_name: str,
    field: str,
    phase: str,
) -> None:
    """Execute each fixed caller's real checks; correct text elsewhere cannot rescue a stale pin."""
    workflow = yaml.safe_load((REPO_ROOT / ".github/workflows" / filename).read_text())
    steps = {step["name"]: step for step in workflow["jobs"][job_name]["steps"] if "name" in step}
    revision = steps["Checkout fixed trusted Prometheus control"]["with"]["ref"]
    raw = pinned_prometheus_control_bytes(REPO_ROOT, revision)
    step_name = {
        "classify": "Classify the fixed regular Prometheus source blobs",
        "select": "Select authenticated Prometheus PR evidence",
        "consume": (
            "Consume exact Prometheus subject before PR startup"
            if filename == "ci.yml"
            else "Admit retained PR candidate or published immutable subject"
        ),
    }[phase]
    run_script = steps[step_name]["run"]
    program = run_script.split("python3 -I -S - <<'PY'\n", 1)[1].split("\nPY", 1)[0]
    material = tmp_path / "material"
    control = material / "artifacts/orchestration/prometheus-control"
    helper = control / "scripts/ci/prometheus_source_image.py"
    helper.parent.mkdir(parents=True)
    helper.write_bytes(raw)
    helper.chmod(0o644)
    head, base = "a" * 40, "b" * 40
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"pull_request": {"head": {"sha": head}, "base": {"sha": base}}}))
    output = tmp_path / "output"
    sources = {
        "scripts/ci/prometheus_source_image.py": raw,
        ".github/workflows/build.yml": b"synthetic producer workflow data\n",
        "deploy/prometheus/Containerfile": b"synthetic recipe data\n",
        "deploy/prometheus/image-manifest.json": b"{}\n",
    }

    def blob(data: bytes) -> str:
        return hashlib.sha1(
            b"blob " + str(len(data)).encode() + b"\0" + data, usedforsecurity=False
        ).hexdigest()

    objects = {blob(data): data for data in sources.values()}
    trace: list[str] = []

    def git(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        assert argv[0] == "/usr/bin/git" and "--no-replace-objects" in argv
        assert kwargs["env"]["GIT_CONFIG_GLOBAL"] == "/dev/null"
        assert kwargs["env"]["GIT_CONFIG_COUNT"] == "0"
        if "-C" in argv:
            assert argv[argv.index("-C") + 1] == str(control)
            if argv[-2:] == ["rev-parse", "HEAD"]:
                result = revision.encode() + b"\n"
            else:
                assert argv[-5:] == [
                    "ls-tree",
                    "-z",
                    "HEAD",
                    "--",
                    "scripts/ci/prometheus_source_image.py",
                ]
                result = (
                    "100644 blob " + blob(raw) + "\tscripts/ci/prometheus_source_image.py\0"
                ).encode()
        elif "ls-tree" in argv:
            assert argv[-3] in (head, base) and argv[-2] == "--" and argv[-1] in sources
            name = argv[-1]
            result = ("100644 blob " + blob(sources[name]) + "\t" + name + "\0").encode()
        elif argv[-2:] == ["rev-parse", "HEAD"]:
            result = head.encode() + b"\n"
        elif argv[-3:-1] == ["cat-file", "-t"]:
            assert argv[-1] in (head, base)
            result = b"commit\n"
        elif argv[-3:-1] == ["cat-file", "-s"]:
            result = str(len(objects[argv[-1]])).encode() + b"\n"
        else:
            assert argv[-3:-1] == ["cat-file", "blob"]
            result = objects[argv[-1]]
        return subprocess.CompletedProcess(argv, 0, result, b"")

    actual_run_path = runpy.run_path

    def namespace(path: str) -> dict[str, Any]:
        assert path == str(helper)
        trace.append("namespace")
        if phase != "classify":
            raise SystemExit("valid_tuple_before_import")
        loaded = actual_run_path(path)
        classify = loaded["classify_source_change"]

        def classify_sources(previous: dict[str, bytes], current: dict[str, bytes]) -> str:
            assert previous == current == sources
            trace.append("classification")
            return cast(str, classify(previous, current))

        loaded["classify_source_change"] = classify_sources
        return loaded

    for name in (
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "GHCR_READ_TOKEN",
        "GHCR_TOKEN",
        "GH_ENTERPRISE_TOKEN",
        "GITHUB_ENTERPRISE_TOKEN",
        "DOCKER_CONFIG",
        "DOCKER_AUTH_CONFIG",
    ):
        monkeypatch.delenv(name, raising=False)
    for name, value in {
        "GITHUB_WORKSPACE": str(material),
        "GITHUB_EVENT_NAME": "pull_request",
        "GITHUB_EVENT_PATH": str(event),
        "PROMETHEUS_EVENT_HEAD": head,
        "PROMETHEUS_EVENT_BASE": base,
        "GITHUB_OUTPUT": str(output),
    }.items():
        monkeypatch.setenv(name, value)
    if phase == "select":
        monkeypatch.setenv("GH_TOKEN", "synthetic.selector.reader")
        monkeypatch.setenv("GITHUB_TOKEN", "synthetic.selector.reader")
    monkeypatch.setattr(subprocess, "run", git)
    monkeypatch.setattr(runpy, "run_path", namespace)
    label = "<fixed-prometheus-classification>"
    if phase != "classify":
        with pytest.raises(SystemExit, match="^valid_tuple_before_import$"):
            exec(compile(program, label, "exec"), {})
        assert trace == ["namespace"] and not output.exists()
    else:
        exec(compile(program, label, "exec"), {})
        assert trace == ["namespace", "classification"]
        assert output.read_text() == (
            "mode=unchanged_pr_published\nhead=" + head + "\nbase=" + base + "\n"
        )
        output.unlink()
    trace.clear()

    values: dict[str, str | bytes | int] = {
        "length": len(raw),
        "digest": hashlib.sha256(raw).hexdigest(),
        "blob": ("100644 blob " + blob(raw) + "\tscripts/ci/prometheus_source_image.py\0").encode(),
        "revision": revision.encode(),
        "mode": 0o644,
    }
    selected = values[field]
    if isinstance(selected, int):
        stale: str | bytes | int = selected + 1
    elif isinstance(selected, bytes):
        stale = b"stale-" + selected
    else:
        stale = "stale-" + selected
    changed = 0

    class StalePin(ast.NodeTransformer):
        def visit_Constant(self, node: ast.Constant) -> ast.AST:
            nonlocal changed
            if type(node.value) is type(selected) and node.value == selected:
                changed += 1
                return ast.copy_location(ast.Constant(value=stale), node)
            return node

    # Unrelated correct tokens remain in an executed string, not just a comment.
    with_decoy = "unrelated_pin_text = " + repr(repr(values)) + "\n" + program
    poisoned = StalePin().visit(ast.parse(with_decoy))
    assert changed == 1
    diagnostic = {
        "length": "Prometheus_control_bytes_HOLD",
        "digest": "Prometheus_control_bytes_HOLD",
        "blob": "Prometheus_control_object_HOLD",
        "revision": "Prometheus_control_revision_HOLD",
        "mode": "Prometheus_control_mode_HOLD",
    }[field]
    with pytest.raises(SystemExit, match="^" + diagnostic + "$"):
        exec(compile(ast.fix_missing_locations(poisoned), label, "exec"), {})
    assert trace == [] and not output.exists()


@pytest.mark.parametrize("fault", ("stderr", "ambiguous", "wrong-resolved"))
def test_pinned_prometheus_git_read_rejects_uncertain_native_identity(
    monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    workflow = yaml.safe_load(CD_WORKFLOW_PATH.read_text())
    steps = {
        step["name"]: step for step in workflow["jobs"]["prometheus-image-security-pr"]["steps"]
    }
    revision = steps["Checkout fixed trusted Prometheus control"]["with"]["ref"]
    assert pinned_prometheus_control_bytes(REPO_ROOT, revision)
    original_run = subprocess.run

    def run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        result = original_run(argv, **kwargs)
        if "--disambiguate=" + revision in argv:
            if fault == "stderr":
                result.stderr = b"synthetic ambiguous native warning"
            elif fault == "ambiguous":
                result.stdout += b"f" * 40 + b"\n"
        elif fault == "wrong-resolved" and "--verify" in argv:
            result.stdout = b"f" * 40 + b"\n"
        return result

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(AssertionError, match="Pinned controller"):
        pinned_prometheus_control_bytes(REPO_ROOT, revision)


@pytest.mark.parametrize(
    ("branch", "protected", "native", "requested", "control", "expected"),
    [
        ("refs/heads/main", "true", "a", "b", "a", 0),
        ("refs/heads/main", "false", "a", "b", "a", 1),
        ("refs/heads/main", "true", "c", "b", "a", 1),
        ("refs/heads/Main", "true", "a", "b", "a", 1),
        (OTEL_BOOTSTRAP_REF, "false", "b", "b", "a", 0),
        (OTEL_BOOTSTRAP_REF, "false", "c", "b", "a", 1),
        (BOOTSTRAP_REF, "false", "b", "b", "a", 1),
        (HISTORICAL_BOOTSTRAP_REF, "false", "b", "b", "a", 1),
        (BOOTSTRAP_REF, "false", "c", "b", "a", 1),
        ("refs/heads/unrelated", "true", "b", "b", "a", 1),
    ],
)
def test_producer_precheckout_script_requires_literal_native_source(
    branch: str, protected: str, native: str, requested: str, control: str, expected: int
) -> None:
    workflow = yaml.safe_load((REPO_ROOT / ".github/workflows/build.yml").read_text())
    steps = workflow["jobs"]["prometheus-owner-admission"]["steps"]
    assert steps[0]["name"] == "Require the literal reviewed native ref before checkout"
    assert (
        steps[1]["uses"].startswith("actions/checkout@")
        and steps[1]["with"]["persist-credentials"] is False
    )
    bash = shutil.which("bash", path=os.defpath)
    assert bash
    run = subprocess.run(
        [bash, "-c", steps[0]["run"]],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
        env={
            "PATH": os.defpath,
            "REVIEWED_P": requested * 40,
            "REVIEWED_C": control * 40,
            "GITHUB_SHA": native * 40,
            "GITHUB_WORKFLOW_SHA": native * 40,
            "GITHUB_REF": branch,
            "GITHUB_REF_PROTECTED": protected,
        },
    )
    assert run.returncode == expected


def test_nominated_stages_keep_time_for_native_readback_outside_compute() -> None:
    workflow = yaml.safe_load((REPO_ROOT / ".github/workflows/build.yml").read_bytes())
    env = workflow["env"]
    call, cleanup, step = (
        int(env["PROMETHEUS_OWNER_ADMISSION_" + key])
        for key in ("SECONDS", "CLEANUP_SECONDS", "MINUTES")
    )
    assert (call, cleanup, step) == (360, 30, 8)
    assert call + cleanup < step * 60
    for name, limit, minimum in (
        ("prometheus-oras-qualification", 65, 30 + 2 + 8 + 10),
        ("prometheus-source-qualification", 60, 30 + 2 + 8 + 10),
        ("prometheus-source-build-pair", 220, 15 + 2 * 60 + 2 * 5 + 2 + 2 * 8 + 20),
    ):
        job = workflow["jobs"][name]
        assert f"inputs.prometheus_pr && '{limit}' || " in job["timeout-minutes"]
        assert limit > minimum
        binding = next(
            s
            for s in job["steps"]
            if s["name"] == "Bind the nominated producer data without executing it"
        )
        assert (
            binding["timeout-minutes"] == "${{ fromJSON(env.PROMETHEUS_OWNER_ADMISSION_MINUTES) }}"
        )
        assert (
            '--timeout-seconds "$PROMETHEUS_OWNER_ADMISSION_SECONDS" --cleanup-seconds "$PROMETHEUS_OWNER_ADMISSION_CLEANUP_SECONDS"'
            in binding["run"]
        )
    signer = next(
        s
        for s in workflow["jobs"]["prometheus-source-build-pair"]["steps"]
        if s["name"] == "Bind owner-reviewed source and executor in the signed SPDX predicate"
    )
    assert signer["timeout-minutes"] == binding["timeout-minutes"]
    assert (
        signer["env"]["PROMETHEUS_PAIR_INPUT"]
        == "${{ steps.pair.outputs.input_projection_sha256 }}"
    )


@pytest.mark.parametrize(
    "fault",
    [
        "valid",
        "larger",
        "low",
        "too-large",
        "non-integer",
        "unmerged-introducer",
        "foreign",
        "wrong-tree",
        "unknown-parent",
        "unrelated",
        "unrelated-recovery",
        "other-caller",
        "moved",
    ],
)
def test_caddy_compiler_recovery_authenticates_checkout_before_repository_code(
    tmp_path: Path, fault: str
) -> None:
    """Execute the real pre-checkout shell with only synthetic GitHub responses."""
    bash = shutil.which("bash")
    assert bash is not None
    job = yaml.safe_load(CD_WORKFLOW_PATH.read_text())["jobs"]["caddy-compiler-recovery"]
    step = job["steps"][0]
    merge, base, repair, final, head, tree, blob = (c * 40 for c in "abcdef0")
    repository = {"full_name": "Katsiarynakavaleuskaya/PulsePlate", "id": 1043311030}
    introducing_pr = {
        "number": 2513,
        "state": "closed",
        "merged": fault != "unmerged-introducer",
        "merge_commit_sha": merge,
        "head": {"repo": repository, "ref": "codex/stabilize-main-docker-proxy-20261204"},
        "base": {"repo": repository, "ref": "main"},
    }
    pr = {
        "number": 2508,
        "state": "closed",
        "merged": True,
        "merge_commit_sha": repair,
        "head": {
            "ref": "codex/caddy-retained-ordinary-consumer",
            "repo": repository if fault != "foreign" else {"full_name": "other", "id": 42},
            "sha": final,
        },
        "base": {"repo": repository, "ref": "main"},
    }
    squash = {
        "sha": repair,
        "parents": [] if fault == "unknown-parent" else [{"sha": base}],
        "tree": {"sha": tree},
    }
    original = {"sha": final, "tree": {"sha": tree if fault != "wrong-tree" else head}}
    current = {
        "ref": "refs/heads/main",
        "object": {"type": "commit", "sha": head if fault != "moved" else base},
    }
    original_caller = {"type": "file", "sha": blob}
    current_caller = (
        {**original_caller, "sha": tree} if fault == "other-caller" else original_caller
    )
    comparison = {
        "status": "diverged" if fault == "unrelated-recovery" else "ahead",
        "behind_by": 0,
        "base_commit": {"sha": repair},
        "merge_base_commit": {"sha": repair},
    }
    previous = {
        **comparison,
        "status": "diverged" if fault == "unrelated" else "ahead",
        "base_commit": {"sha": merge},
        "merge_base_commit": {"sha": merge},
    }
    gh = tmp_path / "gh"
    gh.write_text(
        "#!/bin/sh\n"
        'test "$5" = GET || exit 82\n'
        'echo "$6" >> "$CALL_LOG"\n'
        'case "$6" in\n'
        f"*/pulls/2513) record='{json.dumps(introducing_pr)}' ;;\n"
        f"*/pulls/2508) record='{json.dumps(pr)}' ;;\n"
        f"*/git/commits/{repair}) record='{json.dumps(squash)}' ;;\n"
        f"*/git/commits/{final}) record='{json.dumps(original)}' ;;\n"
        f"*/compare/{merge}...{base}) record='{json.dumps(previous)}' ;;\n"
        f"*/compare/{repair}...{head}) record='{json.dumps(comparison)}' ;;\n"
        f"*/contents/.github/workflows/cd.yml?ref={repair}) record='{json.dumps(original_caller)}' ;;\n"
        f"*/contents/.github/workflows/cd.yml?ref={head}) record='{json.dumps(current_caller)}' ;;\n"
        f"*/git/ref/heads/main) record='{json.dumps(current)}' ;;\n"
        "*) exit 83 ;;\nesac\n"
        'if [ "$#" -eq 6 ]; then\n'
        '  printf "%s\\n" "$record"\n'
        'elif [ "$#" -eq 8 ] && [ "$7" = --jq ]; then\n'
        '  printf "%s\\n" "$record" | jq -r "$8"\n'
        "else\n  exit 84\nfi\n"
    )
    gh.chmod(0o700)
    # Resolve prerequisites before isolating PATH. No real gh is visible to the shell.
    for name in ("jq", "timeout"):
        binary = shutil.which(name)
        if binary is None and name == "timeout":
            binary = shutil.which("gtimeout")
        assert binary is not None, f"Missing recovery shell prerequisite: {name}"
        (tmp_path / name).symlink_to(Path(binary).resolve(strict=True))
    output = tmp_path / "output"
    log = tmp_path / "requests"
    result = subprocess.run(
        [bash, "-c", step["run"]],
        cwd=tmp_path,
        env={
            "PATH": str(tmp_path),
            "CALL_LOG": str(log),
            "GITHUB_REF": "refs/heads/main",
            "GITHUB_REF_PROTECTED": "true",
            "GITHUB_SHA": head,
            "GITHUB_WORKFLOW_SHA": head,
            "GITHUB_OUTPUT": str(output),
            "GH_TOKEN": "synthetic",
            "CADDY_RECOVERY_BINDING": f"v1:{merge}:123",
            "RECOVERY_API_SECONDS": step["env"]["RECOVERY_API_SECONDS"],
            "RECOVERY_KILL_SECONDS": step["env"]["RECOVERY_KILL_SECONDS"],
            "RECOVERY_JOB_MINUTES": {
                "larger": "120",
                "low": "74",
                "too-large": "361",
                "non-integer": "abc",
            }.get(fault, ""),
        },
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if fault in ("valid", "larger"):
        assert result.returncode == 0, result.stderr
        assert output.read_text() == f"source={repair}\n"
    else:
        assert result.returncode in (1, 4), result.stderr
        assert not output.exists()
        if fault in {"low", "too-large", "non-integer"}:
            assert not log.exists()
        else:
            endpoint = {
                "unmerged-introducer": "pulls/2513",
                "foreign": "pulls/2508",
                "wrong-tree": f"git/commits/{final}",
                "unknown-parent": f"git/commits/{repair}",
                "unrelated": f"compare/{merge}...{base}",
                "unrelated-recovery": f"compare/{repair}...{head}",
                "other-caller": f"contents/.github/workflows/cd.yml?ref={head}",
                "moved": "git/ref/heads/main",
            }[fault]
            assert log.read_text().splitlines()[-1].endswith("/" + endpoint)
