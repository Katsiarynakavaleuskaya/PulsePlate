"""Offline behavioral tests for the Google Apps Script food research pilot."""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import zlib

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "scripts" / "data_prep" / "pulseplate_cloud_agent"


@pytest.mark.parametrize(
    "scenario",
    [
        "auth",
        "ui_authority",
        "private_destination",
        "privacy_records",
        "session_policy",
        "lifecycle_recovery",
        "csv",
        "context",
        "budget",
        "concurrency",
        "reservation",
        "accounting",
        "cycles",
        "charge_safety",
        "reconciliation_io",
        "integration",
        "ui",
        "failures",
        "probes",
        "safe_publication",
        "context_recovery",
        "leases",
        "row_report",
        "format_observation",
        "question_analysis",
        "replay_boundary",
        "historical_owner",
        "reconciliation_chronology",
    ],
)
def test_apps_script_behavior(scenario: str) -> None:
    """Execute the actual Apps Script against isolated synthetic service doubles."""
    node = shutil.which("node")
    assert node is not None, "Node.js is required to execute Apps Script behavioral checks"
    result = subprocess.run(
        [node, str(PACKAGE / "test_harness.js"), scenario],
        cwd=ROOT,
        env={"PATH": os.defpath, "LANG": "C.UTF-8"},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, f"scenario={scenario}\n{result.stdout}\n{result.stderr}"
    assert result.stdout.strip() == f"PASS {scenario}"


def test_deployment_contract_is_explicit() -> None:
    """The manifest keeps user execution and the fixed outbound service explicit."""
    manifest = json.loads((PACKAGE / "appsscript.json").read_text(encoding="utf-8"))
    assert manifest["webapp"] == {"access": "ANYONE", "executeAs": "USER_ACCESSING"}
    assert set(manifest["oauthScopes"]) == {
        "https://www.googleapis.com/auth/userinfo.email",
        "https://www.googleapis.com/auth/drive",
        "https://www.googleapis.com/auth/script.external_request",
    }
    assert manifest["urlFetchWhitelist"] == [
        "https://api.nal.usda.gov/fdc/v1/",
        "https://api.openai.com/v1/agents/",
        "https://api.openai.com/v1/models/gpt-6.1-terra",
    ]


def test_google_conversion_doubles_produce_decodable_artifacts(tmp_path: Path) -> None:
    """Independent parsers validate fixtures passed through the real publication flow."""
    node, pdfinfo = shutil.which("node"), shutil.which("pdfinfo")
    assert node is not None, "Node.js is required on PATH for the Apps Script behavior tests"
    assert pdfinfo is not None, "Poppler pdfinfo is required on PATH for independent PDF parsing"
    env = {"PATH": os.defpath, "LANG": "C.UTF-8"}
    result = subprocess.run(
        [node, str(PACKAGE / "test_harness.js"), "emit_fixtures"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    files = json.loads(result.stdout)
    pdf = tmp_path / "report.pdf"
    pdf.write_bytes(base64.b64decode(files["pdf"], validate=True))
    parsed = subprocess.run(
        [pdfinfo, str(pdf)], env=env, capture_output=True, text=True, timeout=10, check=False
    )
    assert parsed.returncode == 0, parsed.stderr
    assert "Pages:           1" in parsed.stdout
    png = base64.b64decode(files["png"], validate=True)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    offset, image_data, seen_end = 8, bytearray(), False
    while offset < len(png):
        length = struct.unpack_from(">I", png, offset)[0]
        kind = png[offset + 4 : offset + 8]
        payload = png[offset + 8 : offset + 8 + length]
        crc = struct.unpack_from(">I", png, offset + 8 + length)[0]
        assert zlib.crc32(kind + payload) == crc
        if kind == b"IHDR":
            assert struct.unpack(">IIBBBBB", payload) == (1, 1, 8, 6, 0, 0, 0)
        if kind == b"IDAT":
            image_data.extend(payload)
        offset += length + 12
        if kind == b"IEND":
            seen_end = True
            break
    assert seen_end and offset == len(png)
    assert zlib.decompress(image_data) == b"\x00\xff\x00\x00\xff"


def test_structural_counterexamples_are_not_decodable(tmp_path: Path) -> None:
    """The published-byte doubles expose limits of the bounded structural checks."""
    node, pdfinfo = shutil.which("node"), shutil.which("pdfinfo")
    assert node is not None, "Node.js is required on PATH for the Apps Script behavior tests"
    assert pdfinfo is not None, "Poppler pdfinfo is required on PATH for independent PDF parsing"
    env = {"PATH": os.defpath, "LANG": "C.UTF-8"}
    result = subprocess.run(
        [node, str(PACKAGE / "test_harness.js"), "emit_counterexamples"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    files = json.loads(result.stdout)
    pdf_bytes = base64.b64decode(files["pdf"], validate=True)
    png = base64.b64decode(files["png"], validate=True)
    assert len(pdf_bytes) == 250 and len(png) == 62
    pdf = tmp_path / "invalid.pdf"
    pdf.write_bytes(pdf_bytes)
    parsed = subprocess.run(
        [pdfinfo, str(pdf)], env=env, capture_output=True, text=True, timeout=10, check=False
    )
    assert parsed.returncode == 1, parsed.stderr
    assert "Syntax Error:" in parsed.stderr and "trailer dictionary" in parsed.stderr, parsed.stderr
    offset, image_data = 8, bytearray()
    while offset < len(png):
        length = struct.unpack_from(">I", png, offset)[0]
        kind = png[offset + 4 : offset + 8]
        payload = png[offset + 8 : offset + 8 + length]
        assert zlib.crc32(kind + payload) == struct.unpack_from(">I", png, offset + 8 + length)[0]
        if kind == b"IDAT":
            image_data.extend(payload)
        offset += length + 12
    assert offset == len(png)
    with pytest.raises(zlib.error):
        zlib.decompress(image_data)
