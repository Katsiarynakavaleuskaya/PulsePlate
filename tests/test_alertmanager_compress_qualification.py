"""Finite Alertmanager metadata replay tests. Native evidence remains a separate gate."""

from __future__ import annotations

from hashlib import sha256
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
