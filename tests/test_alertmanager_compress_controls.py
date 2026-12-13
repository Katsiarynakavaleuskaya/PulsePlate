"""Synthetic scan and native build-info contracts for the 0.34.2 compress repair."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

import pytest

from scripts.ci import fetch_docker_source_artifacts as am
from scripts.ci import prometheus_source_image as source

_MODULE = "github.com/klauspost/compress"
_COMMANDS = ("alertmanager", "amtool")
_SUM = "h1:" + "B" * 43 + "="
_OLD = "sha256:53622b714941158bc20cc92a7571aef515556218eef914b7b8ec5b2a0cb6f607"


def _plan() -> dict[str, Any]:
    return {
        "derivation_epoch": "alertmanager-0.34.2-xnet062-compress1202",
        "command_module_inputs": {
            name: {
                _MODULE: ["v1.20.2", _SUM],
                "golang.org/x/net": ["v0.62.0", "h1:" + "A" * 43 + "="],
            }
            for name in _COMMANDS
        },
    }


def _control() -> dict[str, Any]:
    # Independently transcribed controlled rows. Nonblocking findings are retained too.
    rows = [
        ("CVE-2026-116591", _MODULE, "v1.19.1", "HIGH"),
        ("CVE-2026-78661", "golang.org/x/net", "v0.58.0", "HIGH"),
        ("CVE-2026-78669", "golang.org/x/net", "v0.58.0", "HIGH"),
        ("CVE-2026-84445", "google.golang.org/grpc", "v1.83.1", "HIGH"),
        ("CVE-2026-111943", "stdlib", "v1.26.8", "HIGH"),
        ("CVE-2026-78667", "stdlib", "v1.26.8", "HIGH"),
        ("CVE-2026-78669", "stdlib", "v1.26.8", "HIGH"),
        ("CVE-2026-97031", "stdlib", "v1.26.8", "HIGH"),
        ("CVE-2026-97054", "stdlib", "v1.26.8", "MEDIUM"),
        ("CVE-2026-94440", "stdlib", "v1.26.8", "MEDIUM"),
    ]
    return {
        "ArtifactType": "container_image",
        "ArtifactID": _OLD,
        "SchemaVersion": 2,
        "Metadata": {"ImageID": _OLD},
        "Results": [
            {
                "Target": "bin/" + binary,
                "Type": "gobinary",
                "Class": "lang-pkgs",
                "Packages": [
                    {"Name": name, "Version": version}
                    for name, version in sorted({(name, version) for _, name, version, _ in rows})
                ],
                "Vulnerabilities": [
                    {
                        "VulnerabilityID": cve,
                        "PkgName": name,
                        "InstalledVersion": version,
                        "PkgIdentifier": {"PURL": f"pkg:golang/{name}@{version}"},
                        "Severity": severity,
                    }
                    for cve, name, version, severity in rows
                ],
            }
            for binary in _COMMANDS
        ],
    }


@pytest.mark.parametrize("fresh", [False, True], ids=["retained", "fresh"])
def test_compress_control_preserves_historical_scan_phases(fresh: bool) -> None:
    report = _control()
    original = deepcopy(report)
    plan = _plan()

    def check() -> int:
        result = am._alertmanager_vulnerability_control(
            report, _OLD, current=True, qualification_plan=plan, fresh_scan=fresh
        )
        return int(result["known_HIGH_occurrences"])

    assert check() == 16
    assert report == original
    plan["derivation_epoch"] = "alertmanager-0.34.2-xnet062"
    with pytest.raises(source.QualificationError, match="inventory_changed_HOLD"):
        check()
    for row in report["Results"]:
        row["Vulnerabilities"].pop(0)
        row["Vulnerabilities"][-2]["Severity"] = "MEDIUM" if fresh else "UNKNOWN"
    assert check() == 14
    plan = _plan()
    with pytest.raises(source.QualificationError, match="inventory_changed_HOLD"):
        check()


@pytest.mark.parametrize("target", [0, 1], ids=_COMMANDS)
@pytest.mark.parametrize(
    "fault",
    [
        "missing",
        "duplicate",
        "target",
        "extra-high",
        "downgrade",
        "vendor-high",
        "vendor-unknown",
        "package",
        "purl",
        "inventory",
        "secret",
        "subject",
    ],
)
def test_compress_control_requires_exact_vulnerable_pair(target: int, fault: str) -> None:
    report = _control()

    def check() -> None:
        am._alertmanager_vulnerability_control(
            report, _OLD, current=True, qualification_plan=_plan()
        )

    check()
    row = report["Results"][target]
    findings = row["Vulnerabilities"]
    first = findings[0]
    diagnostic = "inventory_changed_HOLD"
    if fault == "missing":
        findings.pop(0)
    elif fault == "duplicate":
        findings.append(deepcopy(first))
    elif fault == "target":
        report["Results"][1 - target]["Vulnerabilities"].append(findings.pop(0))
    elif fault == "extra-high":
        findings.append(dict(first, VulnerabilityID="other"))
    elif fault == "downgrade":
        first["Severity"] = "MEDIUM"
    elif fault.startswith("vendor-"):
        findings[-2]["Severity"] = fault.removeprefix("vendor-").upper()
    elif fault in ("package", "purl"):
        if fault == "package":
            first["InstalledVersion"] = "v1.19.0"
        else:
            first["PkgIdentifier"]["PURL"] += "0"
        diagnostic = "AM_compress_control_package_identity"
    elif fault == "inventory":
        row["Packages"] = [p for p in row["Packages"] if p["Name"] != _MODULE]
        diagnostic = "AM_compress_control_inventory"
    elif fault == "secret":
        row["Secrets"] = [{"RuleID": "synthetic"}]
        diagnostic = "AM_vulnerable_control_result"
    elif fault == "subject":
        report["ArtifactID"] = "wrong"
        diagnostic = "AM_compress_control_subject"
    with pytest.raises(source.QualificationError, match=diagnostic):
        check()


def _build(
    binary: str,
    plan: dict[str, Any],
    *,
    version: str = "v1.20.2",
    retained: bool = False,
) -> dict[str, Any]:
    compiler = "go1.27.3" if retained else "go1.27.4"
    stream = (
        f"/out/{binary}: {compiler}\n"
        f"\tpath\tgithub.com/prometheus/alertmanager/cmd/{binary}\n"
        "\tmod\tgithub.com/prometheus/alertmanager\t(devel)\n"
        f"\tdep\t{_MODULE}\t{version}\t{_SUM}\n"
        f"\tdep\tgolang.org/x/net\tv0.62.0\th1:{'A' * 43}=\n"
        "\tbuild\tCGO_ENABLED=0\n\tbuild\tGOOS=linux\n\tbuild\tGOARCH=amd64\n"
        "\tbuild\t-tags=netgo\n\tbuild\t-trimpath=true\n"
    )
    return am._alertmanager_build_information(
        stream.encode(),
        binary,
        current=True,
        upstream_version="0.34.2",
        qualification_plan=plan,
        compiler_artifact=source.RETAINED_GO if retained else source.CURRENT_GO,
    )


@pytest.mark.parametrize("binary", _COMMANDS)
def test_compress_build_uses_qualified_version_in_both_commands(binary: str) -> None:
    plan = _plan()
    assert _build(binary, plan)["dependencies"][_MODULE] == "v1.20.2"
    with pytest.raises(source.QualificationError, match="AM_compress_build_compiler"):
        _build(binary, plan, retained=True)
    with pytest.raises(source.QualificationError, match="AM_062_native_command_module_join"):
        _build(binary, plan, version="v1.19.1")
    plan["command_module_inputs"][binary][_MODULE][1] = "h1:" + "C" * 43 + "="
    with pytest.raises(source.QualificationError, match="AM_compress_qualified_module_pair"):
        _build(binary, plan)
    for name in _COMMANDS:
        plan["command_module_inputs"][name][_MODULE] = ["v1.19.1", _SUM]
    with pytest.raises(source.QualificationError, match="AM_compress_qualified_module_version"):
        _build(binary, plan, version="v1.19.1")


@pytest.mark.parametrize("mode", ["dynamic", "static", "publication"])
@pytest.mark.parametrize("target", [1, 2], ids=_COMMANDS)
@pytest.mark.parametrize(
    ("fault", "diagnostic"),
    [
        ("old", "AM_compress_candidate_package"),
        ("missing", "AM_compress_candidate_package"),
        ("duplicate", "AM_compress_candidate_package"),
        ("alias", "AM_compress_candidate_targets"),
        ("epoch", "AM_(live_compress_source_epoch|compress_build_epoch)"),
        ("unknown", "AM_compress_finding_persists"),
        ("low", "AM_compress_finding_persists"),
        ("medium", "AM_compress_finding_persists"),
        ("high", "AM_new_blocking_support_finding_HOLD"),
        ("critical", "AM_new_blocking_support_finding_HOLD"),
        ("secret", "AM_support_secret_HOLD_private_report"),
        ("unrelated-extra", "AM_candidate_all_and_only_actual_Go_dependencies"),
    ],
)
def test_compress_candidate_requires_exact_native_and_static_pair(
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    target: int,
    fault: str,
    diagnostic: str,
) -> None:
    selected = deepcopy(am._ALERT_HISTORICAL_C10)
    selected["source"] = "b" * 40
    files = selected["source_files"]
    files["deploy/alertmanager/Containerfile"] = am._ALERT_CURRENT_ASSEMBLY_RECIPE_SHA256
    files["scripts/ci/fetch_docker_source_artifacts.py"] = "f" * 64
    monkeypatch.setattr(am, "_ALERT_COMPRESS_PRODUCER_SHA256", "f" * 64)
    monkeypatch.setattr(am, "_ALERT_ACCEPTED_CANDIDATE", selected)
    graph = selected["graph"]
    image_id = graph["config"]["digest"]
    oracle = deepcopy(am._ALERT_CURRENT_SCAN_ORACLE)
    oracle["subject"] = {
        "source": selected["source"],
        "upstream_version": "0.34.2",
        "manifest": graph["manifest"]["digest"],
        "config": image_id,
        "binary_sha256": {name: graph["files"]["usr/bin/" + name] for name in _COMMANDS},
    }
    oracle["expected_modules"] = {
        name: {
            "github.com/prometheus/alertmanager": "0.34.2",
            "stdlib": "v1.27.4",
            "golang.org/x/net": "v0.62.0",
            _MODULE: "v1.20.2",
        }
        for name in _COMMANDS
    }
    monkeypatch.setattr(am, "_ALERT_CURRENT_SCAN_ORACLE", oracle)
    from tests.test_docker_workflow_build_path_contract import _alertmanager_current_scan_report

    report = _alertmanager_current_scan_report()
    base = deepcopy(report)
    base["Metadata"]["ImageID"] = source.BASE_CONFIG
    base["Results"] = base["Results"][:1]
    plan = _plan()
    native = {name: _build(name, plan) for name in _COMMANDS}

    def check() -> dict[str, Any]:
        return am._alertmanager_candidate_inventory(
            report,
            image_id,
            base if mode == "dynamic" else None,
            None if mode == "static" else native,
            proof_mode="dynamic" if mode == "dynamic" else "accepted-live",
            current=True,
            upstream_version="0.34.2",
            compiler_artifact=source.CURRENT_GO,
            qualification_plan=None if mode == "static" and not crossed else plan,
        )

    crossed = False
    assert check()["findings"] == []
    row = report["Results"][target]
    packages = row["Packages"]
    module = next(item for item in packages if item["Name"] == _MODULE)
    if fault == "old":
        module["Version"] = "v1.19.1"
        # A matching bad reference must not authorize the vulnerable package.
        binary = row["Target"].split("/")[-1]
        native[binary]["dependencies"][_MODULE] = "v1.19.1"
        oracle["expected_modules"][binary][_MODULE] = "v1.19.1"
    elif fault == "missing":
        packages.remove(module)
    elif fault == "duplicate":
        packages.append(deepcopy(module))
    elif fault == "alias":
        row["Target"] = row["Target"].removeprefix("usr/")
    elif fault == "epoch":
        crossed = True
        plan["derivation_epoch"] = "alertmanager-0.34.2-xnet062"
    elif fault == "secret":
        row["Secrets"] = [{"RuleID": "synthetic"}]
    elif fault == "unrelated-extra":
        packages.append({"Name": "example.invalid/extra", "Version": "v1.0.0"})
    else:
        row["Vulnerabilities"] = [
            {
                "VulnerabilityID": "CVE-2026-116591",
                "PkgName": _MODULE,
                "InstalledVersion": "v1.20.2",
                "Severity": fault.upper(),
            }
        ]
    with pytest.raises(source.QualificationError, match=diagnostic):
        check()
