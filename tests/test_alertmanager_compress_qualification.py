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
