"""Behavioral contract for the CAB-06 family-specific CI simulator selector."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from scripts.ci import select_ios_simulator as selector

IPHONE_UDID = "11111111-1111-4111-8111-111111111111"
IPAD_UDID = "22222222-2222-4222-8222-222222222222"
OTHER_IPHONE_UDID = "33333333-3333-4333-8333-333333333333"
IPHONE_TYPE = "com.apple.CoreSimulator.SimDeviceType.iPhone-18-Pro"
IPAD_TYPE = "com.apple.CoreSimulator.SimDeviceType.iPad-Air"


def _inventories() -> tuple[dict[str, object], dict[str, object]]:
    devices: dict[str, object] = {
        "devices": {
            selector.IOS_27_RUNTIME: [
                {
                    "name": "iPad Air",
                    "udid": IPAD_UDID,
                    "isAvailable": True,
                    "deviceTypeIdentifier": IPAD_TYPE,
                },
                {
                    "name": "iPhone 18 Pro",
                    "udid": IPHONE_UDID,
                    "isAvailable": True,
                    "deviceTypeIdentifier": IPHONE_TYPE,
                },
                {
                    "name": "iPhone Other",
                    "udid": OTHER_IPHONE_UDID,
                    "isAvailable": True,
                    "deviceTypeIdentifier": IPHONE_TYPE,
                },
            ]
        }
    }
    types: dict[str, object] = {
        "devicetypes": [
            {"identifier": IPHONE_TYPE, "productFamily": "iPhone"},
            {"identifier": IPAD_TYPE, "productFamily": "iPad"},
        ]
    }
    return devices, types


@pytest.mark.parametrize(
    ("family", "expected_udid"),
    [("iphone", IPHONE_UDID), ("ipad", IPAD_UDID)],
)
def test_selects_exact_requested_family(family: str, expected_udid: str) -> None:
    devices, types = _inventories()

    selected = selector.select_simulator(devices, types, family=family)

    assert selected == {
        "family": family,
        "ios_runtime_id": selector.IOS_27_RUNTIME,
        "device_name": "iPhone 18 Pro" if family == "iphone" else "iPad Air",
        "udid": expected_udid,
        "destination": f"platform=iOS Simulator,id={expected_udid}",
    }


def test_preference_and_fallback_stay_in_requested_family() -> None:
    devices, types = _inventories()
    selected = selector.select_simulator(
        devices, types, family="iphone", preferred_names=("iPad Air", "iPhone Other")
    )
    assert selected["udid"] == OTHER_IPHONE_UDID

    selected = selector.select_simulator(
        devices, types, family="iphone", preferred_names=("iPad Air",)
    )
    assert selected["udid"] == IPHONE_UDID


def test_product_family_wins_over_device_name() -> None:
    devices, types = _inventories()
    device_map = devices["devices"]
    assert isinstance(device_map, dict)
    device_list = device_map[selector.IOS_27_RUNTIME]
    assert isinstance(device_list, list)
    device = device_list[1]
    assert isinstance(device, dict)
    device["name"] = "iPad deceptive name"

    selected = selector.select_simulator(
        devices, types, family="iphone", preferred_names=("iPad deceptive name",)
    )
    assert selected["udid"] == IPHONE_UDID


def test_unknown_product_family_rejects_inventory_even_with_valid_candidates() -> None:
    devices, types = _inventories()
    device_types = types["devicetypes"]
    assert isinstance(device_types, list)
    ipad_type = device_types[1]
    assert isinstance(ipad_type, dict)
    ipad_type["productFamily"] = "Unknown"

    with pytest.raises(selector.SelectionError, match="Unknown iOS device productFamily"):
        selector.select_simulator(devices, types, family="iphone")


def test_inventory_order_does_not_change_selection() -> None:
    devices, types = _inventories()
    before = selector.select_simulator(devices, types, family="iphone", preferred_names=())
    device_map = devices["devices"]
    assert isinstance(device_map, dict)
    device_list = device_map[selector.IOS_27_RUNTIME]
    assert isinstance(device_list, list)
    device_list.reverse()
    type_list = types["devicetypes"]
    assert isinstance(type_list, list)
    type_list.reverse()
    after = selector.select_simulator(devices, types, family="iphone", preferred_names=())
    assert before == after


@pytest.mark.parametrize("family", ["iphone", "ipad"])
def test_missing_family_fails_instead_of_crossing_to_other_family(family: str) -> None:
    devices, types = _inventories()
    device_map = devices["devices"]
    assert isinstance(device_map, dict)
    device_list = device_map[selector.IOS_27_RUNTIME]
    assert isinstance(device_list, list)
    device_list[:] = [
        item
        for item in device_list
        if isinstance(item, dict)
        and item["deviceTypeIdentifier"] != (IPHONE_TYPE if family == "iphone" else IPAD_TYPE)
    ]

    with pytest.raises(selector.SelectionError, match="No available"):
        selector.select_simulator(devices, types, family=family)


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        ("family", "Unsupported simulator family"),
        ("devices_map", "no devices map"),
        ("runtime_devices", "must be a list"),
        ("types_list", "no devicetypes list"),
        ("type_entry", "type entry must be an object"),
        ("duplicate_udid", "Duplicate simulator UDID"),
    ],
)
def test_incomplete_inventory_and_duplicate_identity_fail(mutation: str, message: str) -> None:
    devices, types = _inventories()
    family = "iphone"
    if mutation == "family":
        family = "mac"
    elif mutation == "devices_map":
        devices["devices"] = []
    elif mutation == "runtime_devices":
        devices["devices"] = {selector.IOS_27_RUNTIME: None}
    elif mutation == "types_list":
        types["devicetypes"] = {}
    elif mutation == "type_entry":
        types["devicetypes"] = [None]
    else:
        device_map = devices["devices"]
        assert isinstance(device_map, dict)
        device_list = device_map[selector.IOS_27_RUNTIME]
        assert isinstance(device_list, list)
        second_iphone = device_list[2]
        assert isinstance(second_iphone, dict)
        second_iphone["udid"] = IPHONE_UDID

    with pytest.raises(selector.SelectionError, match=message):
        selector.select_simulator(devices, types, family=family)


def test_unavailable_preferred_device_is_not_selected() -> None:
    devices, types = _inventories()
    device_map = devices["devices"]
    assert isinstance(device_map, dict)
    device_list = device_map[selector.IOS_27_RUNTIME]
    assert isinstance(device_list, list)
    preferred = device_list[1]
    assert isinstance(preferred, dict)
    preferred["isAvailable"] = False

    assert selector.select_simulator(devices, types, family="iphone")["udid"] == OTHER_IPHONE_UDID


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        ("wrong_runtime", "Exactly one iOS 27.3"),
        ("non_string_runtime", "invalid runtime key"),
        ("unknown_type", "Unknown device type"),
        ("invalid_udid", "Invalid simulator UDID"),
        ("control_name", "unsafe characters"),
        ("unicode_separator_name", "unsafe characters"),
        ("markdown_name", "unsafe characters"),
        ("invalid_availability", "invalid availability"),
        ("duplicate_type", "Duplicate device type"),
    ],
)
def test_malformed_or_unproven_inventory_fails(mutation: str, message: str) -> None:
    devices, types = _inventories()
    device_map = devices["devices"]
    assert isinstance(device_map, dict)
    device_list = device_map[selector.IOS_27_RUNTIME]
    assert isinstance(device_list, list)
    device = device_list[1]
    assert isinstance(device, dict)
    if mutation == "wrong_runtime":
        device_map["com.apple.CoreSimulator.SimRuntime.iOS-27-0"] = device_map.pop(
            selector.IOS_27_RUNTIME
        )
    elif mutation == "non_string_runtime":
        device_map[27] = []
    elif mutation == "unknown_type":
        device["deviceTypeIdentifier"] = "com.apple.CoreSimulator.SimDeviceType.Unknown"
    elif mutation == "invalid_udid":
        device["udid"] = "not-a-uuid"
    elif mutation == "control_name":
        device["name"] = "iPhone\noutput=unsafe"
    elif mutation == "unicode_separator_name":
        device["name"] = "iPhone\u2028output=unsafe"
    elif mutation == "markdown_name":
        device["name"] = "iPhone`unsafe`"
    elif mutation == "invalid_availability":
        device["isAvailable"] = "true"
    else:
        type_list = types["devicetypes"]
        assert isinstance(type_list, list)
        type_list.append({"identifier": IPHONE_TYPE, "productFamily": "iPhone"})

    with pytest.raises(selector.SelectionError, match=message):
        selector.select_simulator(devices, types, family="iphone")


@pytest.mark.parametrize("family", ["iphone", "ipad"])
def test_cli_writes_family_and_udid_only_output(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    family: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    devices, types = _inventories()
    device_map = devices["devices"]
    assert isinstance(device_map, dict)
    device_map["com.apple.CoreSimulator.SimRuntime.iOS-untrusted\nextra"] = {
        "name": "untrusted-value",
        "udid": IPHONE_UDID,
        "isAvailable": True,
    }
    output_path = tmp_path / "github-output"
    summary_path = tmp_path / "summary"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output_path))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_path))
    monkeypatch.setattr(selector.shutil, "which", lambda name: "/usr/bin/xcrun")
    monkeypatch.setattr(
        selector,
        "_native_inventory",
        lambda _xcrun, *args: devices if args[0] == "devices" else types,
    )
    monkeypatch.setattr(selector.sys, "argv", ["select_ios_simulator.py", "--family", family])

    assert selector.main() == 0
    output = output_path.read_text()
    assert f"family={family}\n" in output
    assert (
        f"destination=platform=iOS Simulator,id={IPAD_UDID if family == 'ipad' else IPHONE_UDID}\n"
        in output
    )
    assert "ios_runtime_id=com.apple.CoreSimulator.SimRuntime.iOS-27-3" in output
    assert "### iOS Destination Selection" in summary_path.read_text()
    assert "untrusted" not in output + summary_path.read_text() + capsys.readouterr().out


def test_cli_failure_does_not_publish_a_destination(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    devices, types = _inventories()
    output_path = tmp_path / "github-output"
    summary_path = tmp_path / "summary"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output_path))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_path))
    monkeypatch.setattr(selector.shutil, "which", lambda name: "/usr/bin/xcrun")
    monkeypatch.setattr(
        selector,
        "_native_inventory",
        lambda _xcrun, *args: devices if args[0] == "devices" else types,
    )
    monkeypatch.setattr(selector.sys, "argv", ["select_ios_simulator.py", "--family", "ipad"])
    device_map = devices["devices"]
    assert isinstance(device_map, dict)
    device_map[selector.IOS_27_RUNTIME] = []

    assert selector.main() == 1
    assert not output_path.exists()
    assert not summary_path.exists()


@pytest.mark.parametrize("missing", ["xcrun", "github_output", "invalid_json"])
def test_cli_missing_prerequisite_fails_before_outputs(
    missing: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    devices, types = _inventories()
    output_path = tmp_path / "github-output"
    summary_path = tmp_path / "summary"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output_path))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_path))
    monkeypatch.setattr(selector.sys, "argv", ["select_ios_simulator.py", "--family", "iphone"])
    monkeypatch.setattr(
        selector.shutil,
        "which",
        lambda name: None if missing == "xcrun" else "/usr/bin/xcrun",
    )
    if missing == "invalid_json":
        monkeypatch.setattr(
            selector.subprocess,
            "run",
            lambda argv, **kwargs: selector.subprocess.CompletedProcess(argv, 0, stdout="{"),
        )
    else:
        monkeypatch.setattr(
            selector,
            "_native_inventory",
            lambda _xcrun, *args: devices if args[0] == "devices" else types,
        )
    if missing == "github_output":
        monkeypatch.delenv("GITHUB_OUTPUT")

    assert selector.main() == 1
    assert not output_path.exists()
    assert not summary_path.exists()


def test_cli_summary_is_optional(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    devices, types = _inventories()
    output_path = tmp_path / "github-output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output_path))
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(selector.shutil, "which", lambda name: "/usr/bin/xcrun")
    monkeypatch.setattr(
        selector,
        "_native_inventory",
        lambda _xcrun, *args: devices if args[0] == "devices" else types,
    )
    monkeypatch.setattr(selector.sys, "argv", ["select_ios_simulator.py", "--family", "iphone"])

    assert selector.main() == 0
    assert f"udid={IPHONE_UDID}\n" in output_path.read_text()


@pytest.mark.parametrize(
    "failed_call,error",
    [(0, None), (1, "timeout"), (2, "timeout"), (1, "nonzero"), (2, "nonzero")],
)
def test_native_inventory_uses_resolved_xcrun_with_exact_arguments(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, failed_call: int, error: str | None
) -> None:
    inventories = _inventories()
    tool = "/managed-runner/bin/xcrun"
    expected = [
        [tool, "simctl", "list", "devices", "available", "-j"],
        [tool, "simctl", "list", "devicetypes", "-j"],
    ]
    calls: list[list[str]] = []
    output = tmp_path / "github-output"
    sentinel = b"previous-step-output=preserved\n"
    output.write_bytes(sentinel)
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(selector.sys, "argv", ["select_ios_simulator.py", "--family", "iphone"])
    monkeypatch.setattr(selector.shutil, "which", lambda name: tool if name == "xcrun" else None)

    def fake_run(args: list[str], **kwargs: object) -> object:
        calls.append(args)
        assert args == expected[len(calls) - 1]
        assert kwargs.pop("shell", False) is False
        assert kwargs == {
            "check": True,
            "capture_output": True,
            "text": True,
            "timeout": 30,
        }
        if len(calls) == failed_call:
            if error == "timeout":
                raise selector.subprocess.TimeoutExpired(args, 30)
            raise selector.subprocess.CalledProcessError(1, args)
        return selector.subprocess.CompletedProcess(
            args, 0, stdout=json.dumps(inventories[len(calls) - 1])
        )

    monkeypatch.setattr(selector.subprocess, "run", fake_run)
    if failed_call:
        assert selector.main() == 1
        assert calls == expected[:failed_call]
        assert output.read_bytes() == sentinel
    else:
        assert selector.main() == 0
        assert calls == expected
        assert f"udid={IPHONE_UDID}\n" in output.read_text()


@pytest.mark.parametrize("family", ["iphone", "ipad"])
@pytest.mark.parametrize(
    "key",
    [
        "com.apple.CoreSimulator.SimRuntime.iOS-27-3-extra",
        "com.apple.CoreSimulator.SimRuntime.iOS-27-3-1",
        "com.apple.CoreSimulator.SimRuntime.iOS-27-0",
        "com.apple.CoreSimulator.SimRuntime.iOS-27-1",
        "com.apple.CoreSimulator.SimRuntime.iOS-27-3 ",
        "com.apple.CoreSimulator.SimRuntime.ios-27-3",
        "unrelated\nname=untrusted",
        "",
        "com.apple.CoreSimulator.SimRuntime.visionOS-3-0",
    ],
)
def test_unselected_runtime_data_cannot_influence_family_selection(family: str, key: str) -> None:
    devices, types = _inventories()
    expected = selector.select_simulator(devices, types, family=family)
    device_map = devices["devices"]
    assert isinstance(device_map, dict)
    for value in (
        None,
        False,
        27,
        "invalid",
        {},
        [None],
        device_map[selector.IOS_27_RUNTIME],
    ):
        device_map[key] = value
        assert selector.select_simulator(devices, types, family=family) == expected


@pytest.mark.parametrize("family", ["iphone", "ipad"])
@pytest.mark.parametrize("fault", ["missing", "alias-only", "null", "object", "empty", "unsafe"])
def test_cli_selected_runtime_failure_survives_valid_foreign_bucket(
    family: str,
    fault: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    devices, types = _inventories()
    device_map = devices["devices"]
    assert isinstance(device_map, dict)
    valid = device_map.pop(selector.IOS_27_RUNTIME)
    device_map["com.apple.CoreSimulator.SimRuntime.iOS-27-3-extra"] = valid
    if fault != "alias-only":
        device_map["com.apple.CoreSimulator.SimRuntime.iOS-27-0"] = valid
    if fault not in ("missing", "alias-only"):
        device_map[selector.IOS_27_RUNTIME] = {
            "null": None,
            "object": {},
            "empty": [],
            "unsafe": [
                {
                    "name": "unsafe\noutput=injected",
                    "isAvailable": True,
                    "udid": IPHONE_UDID,
                    "deviceTypeIdentifier": IPHONE_TYPE,
                }
            ],
        }[fault]
    output, summary = tmp_path / "output", tmp_path / "summary"
    output.write_text("existing=preserved\n")
    summary.write_text("previous summary\n")
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setattr(selector.shutil, "which", lambda name: "/usr/bin/xcrun")
    monkeypatch.setattr(
        selector,
        "_native_inventory",
        lambda _tool, *args: devices if args[0] == "devices" else types,
    )
    monkeypatch.setattr(selector.sys, "argv", ["select_ios_simulator.py", "--family", family])
    assert selector.main() == 1
    assert capsys.readouterr().out == ""
    assert output.read_text() == "existing=preserved\n"
    assert summary.read_text() == "previous summary\n"


def _runtime() -> dict[str, object]:
    return {"identifier": selector.IOS_27_RUNTIME, "version": "27.3", "isAvailable": True}


@pytest.mark.parametrize(
    "inventory",
    [
        {},
        {"runtimes": {}},
        {"runtimes": ["invalid"]},
        {"runtimes": [_runtime(), _runtime()]},
        {"runtimes": [dict(_runtime(), isAvailable="false")]},
        {"runtimes": [dict(_runtime(), isAvailable=False)]},
        {"runtimes": [dict(_runtime(), version="27.30")]},
    ],
)
def test_unproven_runtime_does_not_trigger_install(
    monkeypatch: pytest.MonkeyPatch, inventory: dict[str, object]
) -> None:
    monkeypatch.setattr(selector, "_native_inventory", lambda *_: inventory)
    monkeypatch.setattr(selector, "_native", lambda *_a, **_kw: pytest.fail("unexpected install"))
    with pytest.raises(selector.SelectionError):
        selector._provision_runtime("/usr/bin/xcrun")


@pytest.mark.parametrize("outcome", ["present", "installed", "missing", "timeout", "no-tool"])
def test_verified_runtime_provisioning_is_bounded(
    monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    calls: list[tuple[str, ...]] = []
    slept: list[int] = []

    def invoke(*args: str, timeout: int) -> str:
        calls.append(args)
        assert timeout == 720
        if outcome == "timeout":
            raise selector.subprocess.TimeoutExpired(args, timeout)
        return ""

    def inventory(*args: str) -> dict[str, object]:
        assert args == ("/usr/bin/xcrun", "runtimes")
        available = outcome == "present" or (outcome == "installed" and len(slept) == 1)
        return {"runtimes": [_runtime()] if available else []}

    monkeypatch.setattr(selector, "_native_inventory", inventory)
    monkeypatch.setattr(selector, "_native", invoke)
    monkeypatch.setattr(selector.time, "sleep", slept.append)
    monkeypatch.setattr(
        selector.shutil, "which", lambda name: None if outcome == "no-tool" else f"/usr/bin/{name}"
    )
    if outcome == "timeout":
        with pytest.raises(selector.subprocess.TimeoutExpired):
            selector._provision_runtime("/usr/bin/xcrun")
    elif outcome in {"missing", "no-tool"}:
        with pytest.raises(selector.SelectionError):
            selector._provision_runtime("/usr/bin/xcrun")
    else:
        selector._provision_runtime("/usr/bin/xcrun")
    if outcome in {"present", "no-tool"}:
        assert calls == []
    else:
        assert calls == [
            (
                "/usr/bin/xcodebuild",
                "-downloadPlatform",
                "iOS",
                "-buildVersion",
                "27.3",
                "-architectureVariant",
                "arm64",
            )
        ]
    assert len(slept) == {"missing": 10, "installed": 1}.get(outcome, 0)


@pytest.mark.parametrize("family", ["iphone", "ipad"])
@pytest.mark.parametrize(
    "fault", ["none", "wrong-type", "wrong-udid", "bad-udid", "duplicate", "no-type", "no-runtime"]
)
def test_creation_verifies_native_runtime_model_family_and_udid(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, family: str, fault: str
) -> None:
    created: list[str] = []
    model = selector.PREFERRED_NAMES[family][0]
    type_id = selector.PROVISION_TYPES[family]
    udid = IPHONE_UDID if family == "iphone" else IPAD_UDID
    product = selector.FAMILIES[family]
    output = tmp_path / "output"

    def invoke(*args: str) -> str:
        assert args == (
            "/usr/bin/xcrun",
            "simctl",
            "create",
            model,
            type_id,
            "com.apple.CoreSimulator.SimRuntime.iOS-27-3",
        )
        created.append(model)
        return "broken" if fault == "bad-udid" else udid + "\n"

    def inventory(tool: str, *args: str) -> dict[str, object]:
        assert tool == "/usr/bin/xcrun"
        if args == ("runtimes",):
            return {"runtimes": [] if created and fault == "no-runtime" else [_runtime()]}
        if args == ("devicetypes",):
            entry = {"identifier": type_id, "productFamily": product}
            if created and fault == "wrong-type":
                entry["productFamily"] = "iPad" if family == "iphone" else "iPhone"
            return {"devicetypes": [] if fault == "no-type" else [entry]}
        assert args == ("devices", "available")
        rows = []
        if created:
            rows.append(
                {
                    "name": model,
                    "deviceTypeIdentifier": type_id,
                    "udid": OTHER_IPHONE_UDID if fault == "wrong-udid" else udid,
                    "isAvailable": True,
                }
            )
            if fault == "duplicate":
                rows.append(dict(rows[0], udid=OTHER_IPHONE_UDID))
        return {"devices": {selector.IOS_27_RUNTIME: rows}}

    monkeypatch.setattr(selector, "_native_inventory", inventory)
    monkeypatch.setattr(selector, "_native", invoke)
    monkeypatch.setattr(selector.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(selector.sys, "argv", ["selector", "--family", family, "--provision"])
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    if fault == "none":
        assert selector.main() == 0
        assert f"destination=platform=iOS Simulator,id={udid}" in output.read_text()
    else:
        assert selector.main() == 1
        assert not output.exists()
    assert created == ([] if fault == "no-type" else [model])


def test_snapshot_cli_checks_both_devices_without_recreating_or_publishing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = [
        {
            "name": selector.PREFERRED_NAMES[family][0],
            "udid": udid,
            "deviceTypeIdentifier": selector.PROVISION_TYPES[family],
            "isAvailable": True,
        }
        for family, udid in [("iphone", IPHONE_UDID), ("ipad", IPAD_UDID)]
    ]
    types = [
        {"identifier": identifier, "productFamily": selector.FAMILIES[family]}
        for family, identifier in selector.PROVISION_TYPES.items()
    ]
    inventories = {
        "devices": {"devices": {selector.IOS_27_RUNTIME: rows}},
        "devicetypes": {"devicetypes": types},
        "runtimes": {"runtimes": [_runtime()]},
    }
    monkeypatch.setattr(selector, "_native_inventory", lambda _tool, *args: inventories[args[0]])
    monkeypatch.setattr(selector, "_native", lambda *_a, **_kw: pytest.fail("unexpected write"))
    monkeypatch.setattr(selector.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(selector.sys, "argv", ["selector", "--snapshots", "--provision"])
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    assert selector.main() == 0
    out = capsys.readouterr().out
    assert IPHONE_UDID in out and IPAD_UDID in out


@pytest.mark.parametrize("family", ["iphone", "ipad"])
def test_snapshot_models_match_fastlane_order(family: str) -> None:
    fastfile = Path(__file__).resolve().parents[1] / "ios/fastlane/Fastfile"
    block = fastfile.read_text().split(f"{family.upper()}_DEVICE_CANDIDATES = [", 1)[1]
    names = re.findall(r'"([^"]+)"', block.split("].freeze", 1)[0])
    assert list(selector.SNAPSHOT_MODELS[family]) == names


@pytest.mark.parametrize(
    ("family", "model", "suffix"),
    [
        ("iphone", "iPhone 17 Pro Max", "iPhone-17-Pro-Max"),
        ("iphone", "iPhone 16 Pro Max", "iPhone-16-Pro-Max"),
        ("ipad", "iPad Pro 13-inch (M4)", "iPad-Pro-13-inch-M4-8GB"),
        ("ipad", "iPad Pro (12.9-inch) (6th generation)", "iPad-Pro-12-9-inch-6th-generation-8GB"),
    ],
)
@pytest.mark.parametrize("action", ["reuse", "create", "wrong-udid", "wrong-model"])
def test_snapshot_fallback_preserves_family_model_and_created_identity(
    monkeypatch: pytest.MonkeyPatch, family: str, model: str, suffix: str, action: str
) -> None:
    type_id = f"com.apple.CoreSimulator.SimDeviceType.{suffix}"
    product = selector.FAMILIES[family]
    preferred = selector.PROVISION_TYPES[family]
    udid = IPHONE_UDID if family == "iphone" else IPAD_UDID
    created: list[str] = []

    def invoke(*args: str) -> str:
        expected = (model, type_id, selector.IOS_27_RUNTIME)
        assert args == ("/usr/bin/xcrun", "simctl", "create", *expected)
        created.append(model)
        return OTHER_IPHONE_UDID if action == "wrong-udid" else udid

    def inventory(tool: str, *args: str) -> dict[str, object]:
        assert tool == "/usr/bin/xcrun"
        if args == ("runtimes",):
            return {"runtimes": [_runtime()]}
        if args == ("devicetypes",):
            entries = [{"identifier": type_id, "productFamily": product}]
            if action in {"reuse", "wrong-model"}:
                entries.append({"identifier": preferred, "productFamily": product})
            return {"devicetypes": entries}
        assert args == ("devices", "available")
        row = {
            "name": model,
            "deviceTypeIdentifier": preferred if action == "wrong-model" else type_id,
            "udid": udid,
            "isAvailable": True,
        }
        visible = created or action in {"reuse", "wrong-model"}
        return {"devices": {selector.IOS_27_RUNTIME: [row] if visible else []}}

    monkeypatch.setattr(selector, "_native_inventory", inventory)
    monkeypatch.setattr(selector, "_native", invoke)
    if action in {"wrong-udid", "wrong-model"}:
        with pytest.raises(selector.SelectionError):
            selector._destination("/usr/bin/xcrun", family, provision=True, snapshot=True)
    else:
        result = selector._destination("/usr/bin/xcrun", family, provision=True, snapshot=True)
        assert result["device_name"] == model
        assert result["udid"] == udid
    assert created == ([] if action in {"reuse", "wrong-model"} else [model])


@pytest.mark.parametrize("family", ["iphone", "ipad"])
def test_snapshot_prefers_fastlane_order_over_inventory_order(family: str) -> None:
    models = list(selector.SNAPSHOT_MODELS[family].items())
    ids = [IPHONE_UDID, IPAD_UDID]
    rows = [
        {"name": name, "deviceTypeIdentifier": type_id, "udid": udid, "isAvailable": True}
        for (name, type_id), udid in zip(reversed(models[1:]), ids, strict=True)
    ]
    types = [
        {"identifier": type_id, "productFamily": selector.FAMILIES[family]} for _, type_id in models
    ]
    selected = selector.select_simulator(
        {"devices": {selector.IOS_27_RUNTIME: rows}},
        {"devicetypes": types},
        family=family,
        snapshot=True,
    )
    assert selected["device_name"] == models[1][0]
