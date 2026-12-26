"""Finite Alertmanager metadata replay tests. Native evidence remains a separate gate."""

from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
from typing import Any

import pytest

from scripts.ci import fetch_docker_source_artifacts as source


def _graph(net: str, compress: str) -> dict[str, Any]:
    dependency = {"Path": "github.com/klauspost/compress", "Version": compress}
    return {
        "selected_modules": [
            {"Path": "github.com/prometheus/alertmanager", "Main": True},
            {"Path": "golang.org/x/net", "Version": net},
            {"Path": "google.golang.org/grpc", "Version": "v1.83.2"},
            dependency,
            *({"Path": f"example.org/dep{n}", "Version": "v1.0.0"} for n in range(312)),
        ],
        "package_graphs": {
            command: [{"Module": dependency.copy()}] for command in ("alertmanager", "amtool")
        },
    }


@pytest.mark.parametrize(
    "fault",
    (
        "missing",
        "extra",
        "duplicate",
        "replace",
        "drift",
        "old",
        "baseline",
        "shared-drift",
        "missing-alertmanager",
        "stale-amtool",
    ),
)
def test_terminal_compress_rejects_drift_in_either_graph(
    monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    original = _graph("v0.60.0", "v1.19.1")
    intermediate = _graph("v0.62.0", "v1.19.1")
    final = _graph("v0.62.0", "v1.20.2")
    hashes = []
    for graph in (original, intermediate, final):
        rows = [f"{r['Path']} {r.get('Version', '')}".rstrip() for r in graph["selected_modules"]]
        hashes.append(sha256(("\n".join(sorted(rows)) + "\n").encode()).hexdigest())
    monkeypatch.setattr(source, "_ALERT_COMPRESS_MODULE_HASHES", tuple(hashes))
    delta = source._alertmanager_compress_delta(original, intermediate, final)
    assert [row["path"] for row in delta] == ["golang.org/x/net", "github.com/klauspost/compress"]
    assert delta[-1] == {
        "path": "github.com/klauspost/compress",
        "before": "v1.19.1",
        "after": "v1.20.2",
        "class": "authored",
    }
    modules = final["selected_modules"]
    if fault == "missing":
        modules.pop()
    elif fault == "extra":
        modules.append({"Path": "example.org/extra", "Version": "v1.0.0"})
    elif fault == "duplicate":
        modules[-1] = modules[-2].copy()
    elif fault == "replace":
        modules[-1]["Replace"] = {}
    elif fault == "drift":
        modules[1]["Version"] = "v0.60.0"
    elif fault == "old":
        modules[3]["Version"] = "v1.19.1"
    elif fault == "baseline":
        original["selected_modules"][-1]["Version"] = "v1.0.1"
    elif fault == "shared-drift":
        for graph in (original, intermediate, final):
            graph["selected_modules"][-1]["Version"] = "v1.0.1"
    elif fault == "missing-alertmanager":
        intermediate["package_graphs"]["alertmanager"].clear()
    else:
        final["package_graphs"]["amtool"][0]["Module"]["Version"] = "v1.19.1"
    with pytest.raises(RuntimeError, match="AM_compress_"):
        source._alertmanager_compress_delta(original, intermediate, final)


@pytest.mark.parametrize(
    "ref",
    [
        "refs/heads/codex/dependency-alertmanager-remediation",
        "refs/pull/2513/merge",
        "refs/heads/main-extra",
        "",
    ],
)
def test_unrelated_ref_stops_before_qualification_writes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, ref: str
) -> None:
    monkeypatch.setenv("GITHUB_REF", ref)
    output = tmp_path / "qualification"
    with pytest.raises(RuntimeError, match="AM_compress_qualification_ref"):
        source._alertmanager_module_phase(output, 100.0, 825)
    assert not output.exists()


@pytest.mark.parametrize("fault", ["old", "closure", "history", "duplicate", "owner", "replace"])
def test_xnet064_reconstructs_ordered_closure(monkeypatch: pytest.MonkeyPatch, fault: str) -> None:
    original = _graph("v0.60.0", "v1.19.1")
    intermediate = _graph("v0.62.0", "v1.19.1")
    incumbent = _graph("v0.62.0", "v1.20.2")
    final = _graph("v0.64.0", "v1.20.2")
    final["selected_modules"][-1]["Version"] = "v1.0.1"
    for packages in final["package_graphs"].values():
        packages.append({"Module": {"Path": "golang.org/x/net", "Version": "v0.64.0"}})
    hashes = []
    for graph in (original, intermediate, incumbent, final):
        rows = [f"{r['Path']} {r.get('Version', '')}".rstrip() for r in graph["selected_modules"]]
        hashes.append(sha256(("\n".join(sorted(rows)) + "\n").encode()).hexdigest())
    monkeypatch.setattr(source, "_ALERT_COMPRESS_MODULE_HASHES", tuple(hashes[:3]))
    monkeypatch.setattr(source, "_ALERT_XNET064_MODULE_HASH", hashes[3])

    def replay() -> list[dict[str, Any]]:
        return source._alertmanager_xnet064_delta(original, intermediate, incumbent, final)

    delta = replay()
    assert [row["after"] for row in delta if row["class"] == "authored"] == [
        "v0.62.0",
        "v1.20.2",
        "v0.64.0",
    ]
    assert delta[2] == {
        "path": "example.org/dep311",
        "before": "v1.0.0",
        "after": "v1.0.1",
        "class": "solver_closure_reproduced_by_fixed_get",
    }
    rows = final["selected_modules"]
    if fault == "old":
        rows[1]["Version"] = "v0.62.0"
    elif fault == "closure":
        rows[-1]["Version"] = "v1.0.0"
    elif fault == "history":
        incumbent["selected_modules"][3]["Version"] = "v1.19.1"
    elif fault == "duplicate":
        rows.append(rows[-1])
    elif fault == "owner":
        final["package_graphs"]["amtool"].pop()
    else:
        rows[1]["Replace"] = {}
    with pytest.raises(RuntimeError, match="AM_(compress|xnet064)_"):
        replay()


def test_retained_xnet064_selection_is_disjoint_from_live_and_old_producers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from copy import deepcopy

    monkeypatch.setattr(source, "_ALERT_ACCEPTED_CANDIDATE", source._ALERT_HISTORICAL_2508)
    selected = source._alertmanager_accepted_producer()
    monkeypatch.delenv("ALERTMANAGER_PRODUCER_PR", raising=False)
    monkeypatch.delenv("GITHUB_SHA", raising=False)
    monkeypatch.delenv("GITHUB_REF", raising=False)
    assert source._alertmanager_repair_owner(selected) == (
        2508,
        "codex/caddy-retained-ordinary-consumer",
    )
    assert source._alertmanager_xnet064_source(selected)
    assert not source._alertmanager_compress_source(selected)
    assert not source._alertmanager_xnet064_source(source._ALERT_HISTORICAL_2513)
    binding: dict[str, Any] = {
        "source": selected["source"],
        "source_files": {k: selected["source_files"][k] for k in source._ALERT_Q_SOURCE_FILES},
    }
    assert source._alertmanager_xnet064_source(binding)
    assert not source._alertmanager_xnet064_source(dict(binding, source="e" * 40))
    for path in binding["source_files"]:
        drift = deepcopy(binding)
        drift["source_files"][path] = "a" * 64
        assert not source._alertmanager_xnet064_source(drift)
    assert source._alertmanager_repair_plan_matches(
        binding, {"derivation_epoch": source._ALERT_XNET064_EPOCH}
    )
    assert not source._alertmanager_repair_plan_matches(
        binding, {"derivation_epoch": source._ALERT_COMPRESS_EPOCH}
    )
    for key in ("graph", "source_files", "source"):
        drift = deepcopy(selected)
        drift[key] = source._ALERT_HISTORICAL_2513[key]
        monkeypatch.setattr(source, "_ALERT_ACCEPTED_CANDIDATE", drift)
        with pytest.raises(RuntimeError, match="AM_xnet064_exact_accepted_C"):
            source._alertmanager_accepted_producer()


@pytest.mark.parametrize(
    "fault",
    [
        "duplicate",
        "replace",
        "remove",
        "unexpected",
        "wrong-addition",
        "missing-addition",
        "missing-history",
        "stale",
        "closure",
        "owner-alertmanager",
        "owner-amtool",
        "missing-log",
    ],
)
def test_otel_replays_exact_selection_after_three_prior_actions(
    monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    from copy import deepcopy

    otel = "go.opentelemetry.io/otel"
    before = {
        otel: "v1.45.0",
        otel + "/metric": "v1.45.0",
        otel + "/sdk": "v1.45.0",
        otel + "/sdk/metric": "v1.45.0",
        otel + "/trace": "v1.45.0",
        "go.yaml.in/yaml/v3": "v3.0.4",
        "github.com/stretchr/testify": "v1.11.1",
        "github.com/stretchr/objx": "v0.5.2",
    }
    after = {
        **{name: "v1.47.0" for name in before if name.startswith(otel)},
        otel + "/log": "v1.47.0",
        "go.yaml.in/yaml/v3": "v3.0.5",
        "github.com/stretchr/testify": "v1.12.1",
        "github.com/stretchr/objx": "v0.5.3",
    }
    original = _graph("v0.60.0", "v1.19.1")
    intermediate = _graph("v0.62.0", "v1.19.1")
    incumbent = _graph("v0.62.0", "v1.20.2")
    net = _graph("v0.64.0", "v1.20.2")
    for graph in (original, intermediate, incumbent, net):
        graph["selected_modules"][-len(before) :] = [
            {"Path": key, "Version": version} for key, version in before.items()
        ]
    for packages in net["package_graphs"].values():
        packages.append({"Module": net["selected_modules"][1].copy()})
    final = deepcopy(net)
    rows = final["selected_modules"]
    rows[-len(before) :] = [{"Path": key, "Version": version} for key, version in after.items()]
    for packages in final["package_graphs"].values():
        packages.extend(
            {"Module": row.copy()}
            for row in rows
            if row["Path"]
            in (
                otel,
                otel + "/metric",
                otel + "/sdk",
                otel + "/trace",
                otel + "/log",
                "go.yaml.in/yaml/v3",
            )
        )
    hashes = []
    for graph in (original, intermediate, incumbent, net, final):
        lines = [f"{r['Path']} {r.get('Version', '')}".rstrip() for r in graph["selected_modules"]]
        hashes.append(sha256(("\n".join(sorted(lines)) + "\n").encode()).hexdigest())
    monkeypatch.setattr(source, "_ALERT_COMPRESS_MODULE_HASHES", tuple(hashes[:3]))
    monkeypatch.setattr(source, "_ALERT_XNET064_MODULE_HASH", hashes[3])
    monkeypatch.setattr(source, "_ALERT_OTEL_MODULE_HASH", hashes[4])

    def replay() -> list[dict[str, Any]]:
        return source._alertmanager_otel_delta(original, intermediate, incumbent, net, final)

    delta = replay()
    assert [(item["path"], item["after"]) for item in delta if item["class"] == "authored"] == [
        ("golang.org/x/net", "v0.62.0"),
        ("github.com/klauspost/compress", "v1.20.2"),
        ("golang.org/x/net", "v0.64.0"),
        (otel, "v1.47.0"),
        (otel + "/sdk", "v1.47.0"),
        (otel + "/trace", "v1.47.0"),
    ]
    assert delta[3:] == [
        {
            "path": name,
            "before": before.get(name),
            "after": after[name],
            "class": (
                "authored"
                if name in (otel, otel + "/sdk", otel + "/trace")
                else "solver_closure_reproduced_by_fixed_get"
            ),
        }
        for name in sorted(after)
    ]
    if fault == "duplicate":
        rows.append(rows[-1])
    elif fault == "replace":
        rows[-1]["Replace"] = {}
    elif fault == "remove":
        rows.pop(8)
    elif fault == "unexpected":
        rows[8]["Path"] = "example.invalid/unreviewed"
    elif fault == "wrong-addition":
        next(r for r in rows if r["Path"] == otel + "/log")["Path"] = otel + "/sdk/log"
    elif fault == "missing-addition":
        rows.remove(next(r for r in rows if r["Path"] == otel + "/log"))
    elif fault == "missing-history":
        net["selected_modules"][1]["Version"] = "v0.62.0"
    elif fault == "stale":
        next(r for r in rows if r["Path"] == otel + "/trace")["Version"] = "v1.45.0"
    elif fault == "closure":
        rows[-1]["Version"] = "v0.5.2"
    elif fault == "missing-log":
        packages = final["package_graphs"]["amtool"]
        packages.remove(next(p for p in packages if p["Module"]["Path"] == otel + "/log"))
    else:
        packages = final["package_graphs"][fault.removeprefix("owner-")]
        packages.remove(next(p for p in packages if p["Module"]["Path"] == otel + "/sdk"))
    with pytest.raises(RuntimeError, match="AM_(otel|xnet064)_"):
        replay()


def test_otel_metadata_recipe_and_canonical_inventory_are_independent_of_xnet064() -> None:
    assert source._ALERT_OTEL_GET == (
        "get",
        "go.opentelemetry.io/otel@v1.47.0",
        "go.opentelemetry.io/otel/sdk@v1.47.0",
        "go.opentelemetry.io/otel/trace@v1.47.0",
    )
    assert source._ALERT_OTEL_LOCK_HASHES == {
        "go.mod": "e754709e7fb7d85e905150deb0fd7f30fa5f780f0a2caa83ff479da56a466852",  # pragma: allowlist secret - replayed public Go lock digest
        "go.sum": "cda36ec376c7af27c7e4b5fc648d1e7c210ea53148bced5673435b4d9540ec65",  # pragma: allowlist secret - replayed public Go lock digest
    }
    assert source._ALERT_OTEL_MODULE_HASH == (
        "92c84e36140850a5870617cd7e821d64a935f08a54bcbb361ae22d6980bfe476"  # pragma: allowlist secret - replayed public Go module inventory
    )
    assert source._ALERT_OTEL_LOCK_HASHES.keys() == source._ALERT_XNET064_LOCK_HASHES.keys()
    assert all(
        digest != source._ALERT_XNET064_LOCK_HASHES[name]
        for name, digest in source._ALERT_OTEL_LOCK_HASHES.items()
    )

    # The rejected SDK + trace command produced the same selected versions, but omitted
    # otel/log and its checksums in the locks, breaking the readonly package graph.
    incomplete = {
        "go.mod": "c5b4d7ce3a74ed2c4c6e675575d5ed2cf6cd099bb85f43c97d570fc03c717d7c",  # pragma: allowlist secret - failed replay
        "go.sum": "d058d2c7566b9ca8d8b542742edacde779e362dc0a2c84c19187fe3a758c3dbf",  # pragma: allowlist secret - failed replay
    }
    assert all(
        source._ALERT_OTEL_LOCK_HASHES[name] != digest for name, digest in incomplete.items()
    )


def test_otel_log_selection_without_its_import_checksum_is_insufficient() -> None:
    """Reproduce the missing log sum from the rejected SDK + trace replay."""
    root = "github.com/prometheus/alertmanager"
    module = "go.opentelemetry.io/otel/log"
    version = "v1.47.0"
    main = {"Path": root, "Main": True}
    log = {"Path": module, "Version": version}
    modules = (json.dumps(main) + "\n" + json.dumps(log)).encode()
    edges = f"{root} {module}@{version}\n".encode()
    commands = {}
    for binary in ("alertmanager", "amtool"):
        command = {
            "Name": "main",
            "ImportPath": root + "/cmd/" + binary,
            "Module": main,
            "Imports": [module],
            "Deps": [module, module + "/embedded"],
        }
        packages = [
            command,
            {"Name": "log", "ImportPath": module, "Module": log, "Imports": [module + "/embedded"]},
            {"Name": "embedded", "ImportPath": module + "/embedded", "Module": log},
        ]
        commands[binary] = "\n".join(json.dumps(row) for row in packages).encode()
    with pytest.raises(RuntimeError, match="AM_062_imported_module_not_locked"):
        source._alertmanager_xnet062_graph(modules, edges, commands, {"go.sum": b""})
    checksum = "h1:cOTS1CcLbSQeZKanGJ+0JpF/+t4PELi3O3bbl2lqCcI="  # pragma: allowlist secret - public Go sum
    locks = {"go.sum": f"{module} {version} {checksum}\n".encode()}
    graph = source._alertmanager_xnet062_graph(modules, edges, commands, locks)
    for binary in ("alertmanager", "amtool"):
        assert [
            row["ImportPath"]
            for row in graph["package_graphs"][binary]
            if row["Module"]["Path"] == module
        ] == [module, module + "/embedded"]


@pytest.mark.parametrize("binary", ["alertmanager", "amtool"])
@pytest.mark.parametrize("fault", ["omitted", "sum", "crossed"])
def test_otel_complete_command_projection_rejects_even_consistent_partial_metadata(
    monkeypatch: pytest.MonkeyPatch, binary: str, fault: str
) -> None:
    assert source._ALERT_OTEL_COMMAND_HASHES == {
        "alertmanager": "5f344ed978fed3ee644636fabaf1bcea11a8a6675a1bab4bb6751ba13f3718d3",  # pragma: allowlist secret - 116 external modules
        "amtool": "d9ac3eb639669776ff6724ec405b70345b42b93799e41e3fc74ca02b48c62d7d",  # pragma: allowlist secret - 111 external modules
    }
    checksum = "h1:" + "A" * 43 + "="
    net = {"Path": "golang.org/x/net", "Version": "v0.64.0"}
    modules = [net]
    packages = {}
    hashes = {}
    sums = f"golang.org/x/net v0.64.0 {checksum}\n"
    for name in ("alertmanager", "amtool"):
        extra = {"Path": "example.org/" + name, "Version": "v1.0.0"}
        modules.append(extra)
        packages[name] = [{"Module": net}, {"Module": extra}]
        line = f"example.org/{name} v1.0.0 {checksum}\n"
        sums += line
        hashes[name] = sha256(
            (line + f"golang.org/x/net v0.64.0 {checksum}\n").encode()
        ).hexdigest()
    monkeypatch.setattr(source, "_ALERT_OTEL_COMMAND_HASHES", hashes)
    replay = {"packages": packages, "modules": modules, "derived": {"go.sum": sums.encode()}}
    result = source._alertmanager_062_link_inputs(replay, xnet064=True, otel=True)
    assert result[binary]["example.org/" + binary] == ["v1.0.0", checksum]
    if fault == "omitted":
        packages[binary].pop()
    elif fault == "sum":
        changed = sums.replace(f"{binary} v1.0.0 h1:A", f"{binary} v1.0.0 h1:B")
        replay["derived"] = {"go.sum": changed.encode()}
    else:
        packages[binary] = packages["amtool" if binary == "alertmanager" else "alertmanager"]
    with pytest.raises(RuntimeError, match="AM_otel_complete_command_projection"):
        source._alertmanager_062_link_inputs(replay, xnet064=True, otel=True)


@pytest.mark.parametrize(
    "fault",
    ["digest", "missing-Q", "duplicate", "bool", "old-manifest", "old-alertmanager", "old-amtool"],
)
def test_otel_requires_exact_c_and_independent_q_s_evidence(
    monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    from tests.test_alertmanager_compress_admission import _select_synthetic_otel
    from scripts.ci.prometheus_source_image import canonical_data

    selected = _select_synthetic_otel(monkeypatch)
    assert source._alertmanager_otel_selected()
    old = source._alertmanager_prior_2508()
    assert source._alertmanager_repair_owner(old)[0] == 2508
    assert source._alertmanager_repair_owner(selected)[0] == 2507
    assert source._alertmanager_repair_base(selected) == source._ALERT_OTEL_BASE
    if fault == "digest":
        monkeypatch.setattr(source, "_ALERT_OTEL_C_SHA256", "")
    elif fault == "missing-Q":
        del source._ALERT_OTEL_INPUTS["qualification"]
    elif fault == "duplicate":
        source._ALERT_OTEL_INPUTS["qualification"] = source._ALERT_OTEL_INPUTS["support"]
    elif fault == "bool":
        source._ALERT_OTEL_INPUTS["support"] = (True, 112, 113, "6" * 64)
    else:
        if fault == "old-manifest":
            selected["graph"]["manifest"] = old["graph"]["manifest"].copy()
        else:
            path = "usr/bin/" + fault.removeprefix("old-")
            selected["graph"]["files"][path] = old["graph"]["files"][path]
        monkeypatch.setattr(
            source, "_ALERT_OTEL_C_SHA256", sha256(canonical_data(selected)).hexdigest()
        )
    with pytest.raises(RuntimeError, match="AM_otel_exact_accepted_C"):
        source._alertmanager_accepted_producer()
