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


def _live_control() -> dict[str, Any]:
    # Independent Trivy 0.74.0 observation from CD job 152011469843.
    reference = (
        "prom/alertmanager@sha256:84967b9b7ba45e38a9278d3e594305f43d4993c310df3905b51138b816c365f3"
    )
    report = _control()
    report.update(
        ArtifactID="sha256:03d83cb135904e4cb2ad02724b3aa2c4e0a9121c6d5911898dd830125601ba3d",
        ArtifactName=_OLD,
        Trivy={"Version": "0.74.0"},
        Metadata={"ImageID": _OLD, "Reference": reference, "RepoDigests": [reference]},
    )
    return report


@pytest.mark.parametrize(
    "fault",
    [
        "archive",
        "bare-id",
        "wrong-hash",
        "name",
        "image-id",
        "reference",
        "extra-digest",
        "missing-digests",
        "scanner",
        "epoch",
        "retained",
        "non-bool",
        "missing-finding",
    ],
)
def test_compress_live_control_binds_reference_and_transport(fault: str) -> None:
    report = _live_control()

    selector: Any = 1 if fault == "non-bool" else fault != "archive"

    def check() -> dict[str, Any]:
        return am._alertmanager_vulnerability_control(
            report,
            _OLD,
            current=True,
            qualification_plan=None if fault == "epoch" else _plan(),
            fresh_scan=fault != "retained",
            live_docker=selector,
        )

    valid = am._alertmanager_vulnerability_control(
        report, _OLD, current=True, qualification_plan=_plan(), fresh_scan=True, live_docker=True
    )
    assert valid["known_HIGH_occurrences"] == 16
    if fault == "bare-id":
        report["ArtifactID"] = _OLD
    elif fault == "wrong-hash":
        report["ArtifactID"] = "sha256:" + "b" * 64
    elif fault == "name":
        report["ArtifactName"] = "prom/alertmanager:latest"
    elif fault == "image-id":
        report["Metadata"]["ImageID"] = "sha256:" + "d" * 64
    elif fault == "reference":
        report["Metadata"]["Reference"] = "prom/alertmanager:latest"
    elif fault == "extra-digest":
        report["Metadata"]["RepoDigests"].append("other")
    elif fault == "missing-digests":
        del report["Metadata"]["RepoDigests"]
    elif fault == "scanner":
        report["Trivy"]["Version"] = "other"
    elif fault == "missing-finding":
        report["Results"][0]["Vulnerabilities"].pop(0)
    with pytest.raises(source.QualificationError, match="AM_"):
        check()


def _build(
    binary: str,
    plan: dict[str, Any],
    *,
    version: str = "v1.20.2",
    retained: bool = False,
    native_sdk_checksum: str | None = None,
) -> dict[str, Any]:
    compiler = "go1.27.3" if retained else "go1.27.4"
    artifact = source.RETAINED_GO if retained else source.PREVIOUS_GO
    net, checksum = "v0.62.0", "h1:" + "A" * 43 + "="
    if plan["derivation_epoch"] in (am._ALERT_XNET064_EPOCH, am._ALERT_OTEL_EPOCH):
        net, checksum = "v0.64.0", _NET_SUM
        compiler = "go1.27.4" if retained else "go1.27.5"
        artifact = source.PREVIOUS_GO if retained else source.CURRENT_GO
    native_modules = dict(plan["command_module_inputs"][binary])
    if native_sdk_checksum is not None:
        sdk = "go.opentelemetry.io/otel/sdk"
        native_modules[sdk] = [native_modules[sdk][0], native_sdk_checksum]
    extra_links = "".join(
        f"\tdep\t{name}\t{pair[0]}\t{pair[1]}\n"
        for name, pair in native_modules.items()
        if name not in (_MODULE, "golang.org/x/net") and pair
    )
    stream = (
        f"/out/{binary}: {compiler}\n"
        f"\tpath\tgithub.com/prometheus/alertmanager/cmd/{binary}\n"
        "\tmod\tgithub.com/prometheus/alertmanager\t(devel)\n"
        f"\tdep\t{_MODULE}\t{version}\t{_SUM}\n"
        f"\tdep\tgolang.org/x/net\t{net}\t{checksum}\n"
        f"{extra_links}"
        "\tbuild\tCGO_ENABLED=0\n\tbuild\tGOOS=linux\n\tbuild\tGOARCH=amd64\n"
        "\tbuild\t-tags=netgo\n\tbuild\t-trimpath=true\n"
    )
    return am._alertmanager_build_information(
        stream.encode(),
        binary,
        current=True,
        upstream_version="0.34.2",
        qualification_plan=plan,
        compiler_artifact=artifact,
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
            compiler_artifact=source.PREVIOUS_GO,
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


_NET_SUM = (
    "h1:53ifrhEzp+ONK30skBCpjs0ucZyn/eIpWUhqQQjrFNM="  # pragma: allowlist secret - public Go sum
)


def _xnet064_plan() -> dict[str, Any]:
    plan = _plan()
    plan["derivation_epoch"] = "alertmanager-0.34.2-xnet062-compress1202-xnet064"
    for name in _COMMANDS:
        plan["command_module_inputs"][name]["golang.org/x/net"] = ["v0.64.0", _NET_SUM]
    return plan


def _add_xnet064_control_findings(report: dict[str, Any]) -> None:
    for row in report["Results"]:
        for name, version, ids in (
            ("stdlib", "v1.26.8", (97044, 97047, 97048, 97049, 97053)),
            ("golang.org/x/net", "v0.58.0", (97044, 97047)),
        ):
            for identifier in ids:
                row["Vulnerabilities"].append(
                    {
                        "VulnerabilityID": "CVE-2026-" + str(identifier),
                        "PkgName": name,
                        "InstalledVersion": version,
                        "PkgIdentifier": {"PURL": f"pkg:golang/{name}@{version}"},
                        "Severity": "HIGH",
                    }
                )


@pytest.mark.parametrize("target", [0, 1], ids=_COMMANDS)
@pytest.mark.parametrize("fresh", [False, True])
def test_xnet064_control_is_distinct_from_retained_2513(target: int, fresh: bool) -> None:
    report = _control()
    plan = _xnet064_plan()

    def check() -> int:
        result = am._alertmanager_vulnerability_control(
            report, _OLD, current=True, qualification_plan=plan, fresh_scan=fresh
        )
        return int(result["known_HIGH_occurrences"])

    with pytest.raises(source.QualificationError, match="inventory_changed_HOLD"):
        check()
    _add_xnet064_control_findings(report)
    assert check() == 30
    plan = _plan()
    with pytest.raises(source.QualificationError, match="inventory_changed_HOLD"):
        check()
    plan = _xnet064_plan()
    selected = report["Results"][target]
    finding = selected["Vulnerabilities"][-1]
    original_id = finding["VulnerabilityID"]
    finding["VulnerabilityID"] = "CVE-2026-97050"
    with pytest.raises(source.QualificationError, match="inventory_changed_HOLD"):
        check()
    finding["VulnerabilityID"] = original_id
    assert check() == 30
    selected["Packages"].append({"Name": "stdlib", "Version": "v1.26.8"})
    with pytest.raises(source.QualificationError, match="AM_xnet064_control_inventory"):
        check()


@pytest.mark.parametrize("binary", _COMMANDS)
def test_xnet064_native_link_and_archive_compiler_are_one_epoch(binary: str) -> None:
    plan = _xnet064_plan()
    result = _build(binary, plan)
    assert result["Go"] == "go1.27.5"
    assert result["linked_modules"] == plan["command_module_inputs"][binary]
    with pytest.raises(source.QualificationError, match="AM_compress_build_compiler"):
        _build(binary, plan, retained=True)
    plan["command_module_inputs"][binary]["golang.org/x/net"][1] = _SUM
    with pytest.raises(source.QualificationError, match="AM_xnet064_qualified_module_version"):
        _build(binary, plan)


@pytest.mark.parametrize("target", [1, 2], ids=_COMMANDS)
@pytest.mark.parametrize("identifier", [97044, 97047, 97048, 97049, 97050, 97053])
def test_xnet064_dynamic_candidate_rejects_any_residual(target: int, identifier: int) -> None:
    from tests.test_docker_workflow_build_path_contract import _alertmanager_current_scan_report

    report = _alertmanager_current_scan_report()
    base = deepcopy(report)
    base["Metadata"]["ImageID"] = source.BASE_CONFIG
    base["Results"] = base["Results"][:1]
    plan = _xnet064_plan()
    native = {binary: _build(binary, plan) for binary in _COMMANDS}
    for row in report["Results"][1:]:
        row["Packages"] = [
            {"Name": "github.com/prometheus/alertmanager", "Version": "v0.34.2"},
            {"Name": "stdlib", "Version": "v1.27.5"},
            {"Name": _MODULE, "Version": "v1.20.2"},
            {"Name": "golang.org/x/net", "Version": "v0.64.0"},
        ]

    def check() -> dict[str, Any]:
        return am._alertmanager_candidate_inventory(
            report,
            report["Metadata"]["ImageID"],
            base,
            native,
            proof_mode="dynamic",
            current=True,
            upstream_version="0.34.2",
            compiler_artifact=source.CURRENT_GO,
            qualification_plan=plan,
        )

    assert check()["findings"] == []
    selected = report["Results"][target]
    selected["Vulnerabilities"] = [
        {
            "VulnerabilityID": "CVE-2026-" + str(identifier),
            "PkgName": "stdlib",
            "InstalledVersion": "v1.27.5",
            "Severity": "LOW",
        }
    ]
    with pytest.raises(source.QualificationError, match="AM_xnet064_candidate_finding_persists"):
        check()
    selected["Vulnerabilities"].clear()
    selected["Packages"][3]["Version"] = "v0.62.0"
    with pytest.raises(source.QualificationError, match="AM_xnet064_candidate_package"):
        check()


@pytest.mark.parametrize("target", [1, 2], ids=_COMMANDS)
def test_xnet064_retained_live_profile_requires_exact_epoch_and_compiler(
    target: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.test_docker_workflow_build_path_contract import _alertmanager_current_scan_report

    monkeypatch.setattr(am, "_ALERT_ACCEPTED_CANDIDATE", am._ALERT_HISTORICAL_2508)
    monkeypatch.setattr(am, "_ALERT_CURRENT_SCAN_ORACLE", am._ALERT_HISTORICAL_2508_SCAN_ORACLE)
    report = _alertmanager_current_scan_report()
    image = report["Metadata"]["ImageID"]

    def check(plan: dict[str, Any] | None, compiler: object) -> dict[str, Any]:
        return am._alertmanager_candidate_inventory(
            report,
            image,
            None,
            None,
            proof_mode="accepted-live",
            current=True,
            upstream_version="0.34.2",
            compiler_artifact=compiler,
            qualification_plan=plan,
        )

    assert check(_xnet064_plan(), source.CURRENT_GO)["findings"] == []
    for plan in (None, _plan()):
        with pytest.raises(source.QualificationError, match="AM_live_compress_source_epoch"):
            check(plan, source.CURRENT_GO)
    with pytest.raises(source.QualificationError, match="AM_compress_candidate_context"):
        check(_xnet064_plan(), source.PREVIOUS_GO)
    packages = report["Results"][target]["Packages"]
    package = next(p for p in packages if p["Name"] == "golang.org/x/net")
    package["Version"] = "v0.62.0"
    with pytest.raises(source.QualificationError, match="AM_xnet064_candidate_package"):
        check(_xnet064_plan(), source.CURRENT_GO)


def _otel_plan() -> dict[str, Any]:
    plan = _xnet064_plan()
    plan["derivation_epoch"] = "alertmanager-0.34.2-xnet062-compress1202-xnet064-otel147"
    pairs = {
        "go.opentelemetry.io/otel": (
            "v1.47.0",
            "h1:j7ALJ/zgkS7Z6aeJW09p8VC9804bC+PpeTfCD4XPnOM=",
        ),  # pragma: allowlist secret - public Go sum
        "go.opentelemetry.io/otel/log": (
            "v1.47.0",
            "h1:cOTS1CcLbSQeZKanGJ+0JpF/+t4PELi3O3bbl2lqCcI=",
        ),  # pragma: allowlist secret - public Go sum
        "go.opentelemetry.io/otel/metric": (
            "v1.47.0",
            "h1:4PptaldXx3Eat1XjMZ68pPJEs5wrhlemctZE9a3UdWY=",
        ),  # pragma: allowlist secret - public Go sum
        "go.opentelemetry.io/otel/sdk": (
            "v1.47.0",
            "h1:zWXEr4j2lFefG87TU6Yg8a7ngfohIKFZHKp0Hf5hC6I=",
        ),  # pragma: allowlist secret - public Go sum
        "go.opentelemetry.io/otel/trace": (
            "v1.47.0",
            "h1:JOjX/Oci8K94QHddo+bbfya/Ai/nf6/dt9ZfrFNWSrM=",
        ),  # pragma: allowlist secret - public Go sum
        "go.yaml.in/yaml/v3": (
            "v3.0.5",
            "h1:N6y/pJk8buWs9NY5ERU2HSMfm+IuD/OtfdAnq6kESPw=",
        ),  # pragma: allowlist secret - public Go sum
    }
    for modules in plan["command_module_inputs"].values():
        modules.update({name: list(pair) for name, pair in pairs.items()})
    return plan


@pytest.mark.parametrize("target", [0, 1], ids=_COMMANDS)
@pytest.mark.parametrize(
    "fault", ["omitted", "duplicate", "severity", "version", "package", "purl"]
)
def test_otel_old_control_requires_all_four_medium_occurrences(target: int, fault: str) -> None:
    report = _control()
    _add_xnet064_control_findings(report)
    plan = _otel_plan()

    def check() -> int:
        return int(
            am._alertmanager_vulnerability_control(
                report, _OLD, current=True, qualification_plan=plan
            )["known_HIGH_occurrences"]
        )

    for row in report["Results"]:
        for suffix in ("sdk", "trace"):
            name = "go.opentelemetry.io/otel/" + suffix
            row["Packages"].append({"Name": name, "Version": "v1.44.0"})
            row["Vulnerabilities"].append(
                {
                    "VulnerabilityID": "CVE-2026-128085",
                    "PkgName": name,
                    "InstalledVersion": "v1.44.0",
                    "PkgIdentifier": {"PURL": f"pkg:golang/{name}@v1.44.0"},
                    "Severity": "MEDIUM",
                }
            )
    assert check() == 30
    row = report["Results"][target]
    findings = row["Vulnerabilities"]
    diagnostic = "AM_known_vulnerable_control_inventory_changed_HOLD"
    if fault == "omitted":
        findings.pop(-2)
    elif fault == "duplicate":
        findings.append(deepcopy(findings[-1]))
    elif fault == "severity":
        findings[-1]["Severity"] = "UNKNOWN"
    elif fault == "version":
        findings[-1]["InstalledVersion"] = "v1.45.0"
        diagnostic = "AM_compress_control_package_identity"
    elif fault == "package":
        row["Packages"][-1]["Version"] = "v1.45.0"
        diagnostic = "AM_otel_control_inventory"
    else:
        findings[-1]["PkgIdentifier"]["PURL"] += "0"
        diagnostic = "AM_compress_control_package_identity"
    with pytest.raises(source.QualificationError, match=diagnostic):
        check()


@pytest.mark.parametrize("binary", _COMMANDS)
@pytest.mark.parametrize("suffix", ["sdk", "trace", "log"])
def test_otel_build_requires_both_fixed_links_and_real_module_sums(
    binary: str, suffix: str
) -> None:
    plan = _otel_plan()
    result = _build(binary, plan)
    assert result["Go"] == "go1.27.5"
    assert result["derivation_epoch"] == plan["derivation_epoch"]
    assert result["linked_modules"] == plan["command_module_inputs"][binary]
    with pytest.raises(source.QualificationError, match="AM_compress_build_compiler"):
        _build(binary, plan, retained=True)
    name = "go.opentelemetry.io/otel/" + suffix
    modules = plan["command_module_inputs"][binary]
    for invalid in (["v1.47.0", _SUM], ["v1.45.0", modules[name][1]], []):
        modules[name] = invalid
        with pytest.raises(source.QualificationError, match="AM_otel_qualified_module_version"):
            _build(binary, plan)


@pytest.mark.parametrize("binary", _COMMANDS)
def test_otel_build_rejects_native_sdk_checksum_drift_under_valid_plan(binary: str) -> None:
    plan = _otel_plan()
    expected_modules = deepcopy(plan["command_module_inputs"])
    assert _build(binary, plan)["linked_modules"] == expected_modules[binary]
    with pytest.raises(source.QualificationError, match="^AM_062_native_command_module_join$"):
        _build(binary, plan, native_sdk_checksum="h1:" + "A" * 43 + "=")
    assert plan["command_module_inputs"] == expected_modules


@pytest.mark.parametrize("target", [1, 2], ids=_COMMANDS)
@pytest.mark.parametrize(
    "fault", ["medium", "unknown", "absent", "stale", "duplicate", "log", "epoch"]
)
def test_otel_candidate_checks_native_and_scanned_modules_together(target: int, fault: str) -> None:
    from tests.test_docker_workflow_build_path_contract import _alertmanager_current_scan_report

    report = _alertmanager_current_scan_report()
    base = deepcopy(report)
    base["Metadata"]["ImageID"] = source.BASE_CONFIG
    base["Results"] = base["Results"][:1]
    plan = _otel_plan()
    native = {binary: _build(binary, plan) for binary in _COMMANDS}
    for row in report["Results"][1:]:
        binary = row["Target"].split("/")[-1]
        row["Packages"] = [
            {"Name": "github.com/prometheus/alertmanager", "Version": "v0.34.2"},
            {"Name": "stdlib", "Version": "v1.27.5"},
            *[
                {"Name": key, "Version": value[0]}
                for key, value in plan["command_module_inputs"][binary].items()
            ],
        ]

    def check() -> dict[str, Any]:
        return am._alertmanager_candidate_inventory(
            report,
            report["Metadata"]["ImageID"],
            base,
            native,
            proof_mode="dynamic",
            current=True,
            upstream_version="0.34.2",
            compiler_artifact=source.CURRENT_GO,
            qualification_plan=plan,
        )

    assert check()["findings"] == []
    row = report["Results"][target]
    packages = row["Packages"]
    name = "go.opentelemetry.io/otel/trace"
    package = next(p for p in packages if p["Name"] == name)
    diagnostic = "AM_otel_candidate_package"
    if fault in ("medium", "unknown"):
        row["Vulnerabilities"] = [
            {
                "VulnerabilityID": "CVE-2026-128085",
                "PkgName": name,
                "InstalledVersion": "v1.47.0",
                "Severity": fault.upper(),
            }
        ]
        diagnostic = "AM_otel_candidate_finding_persists"
    elif fault == "stale":
        package["Version"] = "v1.45.0"
    elif fault == "duplicate":
        packages.append(package.copy())
    elif fault == "absent":
        packages.remove(package)
    elif fault == "log":
        packages.append({"Name": "go.opentelemetry.io/otel/sdk/log", "Version": "v0.19.0"})
        diagnostic = "AM_otel_unselected_module"
    else:
        native[row["Target"].split("/")[-1]]["derivation_epoch"] = am._ALERT_XNET064_EPOCH
        diagnostic = "AM_compress_build_epoch"
    with pytest.raises(source.QualificationError, match=diagnostic):
        check()


@pytest.mark.parametrize("plan", [None, _xnet064_plan()])
def test_otel_accepted_live_cannot_use_missing_or_older_qualification(
    monkeypatch: pytest.MonkeyPatch, plan: dict[str, Any] | None
) -> None:
    from tests.test_alertmanager_compress_admission import _select_synthetic_otel
    from tests.test_docker_workflow_build_path_contract import _alertmanager_current_scan_report

    candidate = _select_synthetic_otel(monkeypatch)
    oracle = deepcopy(am._ALERT_HISTORICAL_2508_SCAN_ORACLE)
    graph = candidate["graph"]
    oracle["subject"].update(
        source=candidate["source"],
        manifest=graph["manifest"]["digest"],
        config=graph["config"]["digest"],
        binary_sha256={name: graph["files"]["usr/bin/" + name] for name in _COMMANDS},
    )
    monkeypatch.setattr(am, "_ALERT_CURRENT_SCAN_ORACLE", oracle)
    with pytest.raises(source.QualificationError, match="AM_live_compress_source_epoch"):
        am._alertmanager_candidate_inventory(
            _alertmanager_current_scan_report(),
            graph["config"]["digest"],
            None,
            None,
            proof_mode="accepted-live",
            current=True,
            upstream_version="0.34.2",
            compiler_artifact=source.CURRENT_GO,
            qualification_plan=plan,
        )


@pytest.mark.parametrize(
    "fault",
    [None, "historical", "mixed", "duplicate", "missing", "critical", "other-cve", "archive"],
)
def test_otel_old_control_97047_requires_one_complete_native_profile(fault: str | None) -> None:
    report = _control() if fault == "archive" else _live_control()
    _add_xnet064_control_findings(report)
    affected = []
    for row in report["Results"]:
        for suffix in ("sdk", "trace"):
            name = "go.opentelemetry.io/otel/" + suffix
            row["Packages"].append({"Name": name, "Version": "v1.44.0"})
            row["Vulnerabilities"].append(
                {
                    "VulnerabilityID": "CVE-2026-128085",
                    "PkgName": name,
                    "InstalledVersion": "v1.44.0",
                    "PkgIdentifier": {"PURL": f"pkg:golang/{name}@v1.44.0"},
                    "Severity": "MEDIUM",
                }
            )
        for finding in row["Vulnerabilities"]:
            if finding["VulnerabilityID"] == "CVE-2026-97047":
                affected.append(finding)
                if fault != "historical":
                    finding["Severity"] = "MEDIUM"
    assert len(affected) == 4
    findings = report["Results"][0]["Vulnerabilities"]
    if fault == "mixed":
        affected[0]["Severity"] = "HIGH"
    elif fault == "duplicate":
        findings.append(deepcopy(affected[0]))
    elif fault == "missing":
        findings.remove(affected[0])
    elif fault == "critical":
        affected[0]["Severity"] = "CRITICAL"
    elif fault == "other-cve":
        other = next(f for f in findings if f["VulnerabilityID"] == "CVE-2026-97044")
        other["Severity"] = "MEDIUM"

    def verify() -> dict[str, Any]:
        return am._alertmanager_vulnerability_control(
            report,
            _OLD,
            current=True,
            qualification_plan=_otel_plan(),
            live_docker=fault != "archive",
            fresh_scan=True,
        )

    if fault in (None, "historical"):
        before = deepcopy(report)
        result = verify()
        assert result["known_HIGH_occurrences"] == (30 if fault else 26)
        assert result["scope"] == "KNOWN_VULNERABLE_CONTROL_ONLY_NEVER_CANDIDATE"
        assert report == before
    else:
        with pytest.raises(
            source.QualificationError,
            match="^AM_known_vulnerable_control_inventory_changed_HOLD_duplicate_or_identity$",
        ):
            verify()
