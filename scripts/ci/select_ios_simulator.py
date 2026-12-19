"""Select one exact iOS 27.3 simulator from a requested device family."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess  # nosec B404: bounded native simulator operations require a subprocess (remove-by: 2027-01-31, ref: PR-2460)
import sys
import time
from typing import Any
import unicodedata
from uuid import UUID

IOS_27_RUNTIME = "com.apple.CoreSimulator.SimRuntime.iOS-27-3"
RUNTIME_VERSION = "27.3"
# Same priority as the snapshot candidates in ios/fastlane/Fastfile. Names alone
# cannot establish the actual model of a renamed simulator.
_TYPE = "com.apple.CoreSimulator.SimDeviceType."
SNAPSHOT_MODELS = {
    "iphone": {
        "iPhone 18 Pro Max": _TYPE + "iPhone-18-Pro-Max",
        "iPhone 17 Pro Max": _TYPE + "iPhone-17-Pro-Max",
        "iPhone 16 Pro Max": _TYPE + "iPhone-16-Pro-Max",
    },
    "ipad": {
        "iPad Pro 13-inch (M5)": _TYPE + "iPad-Pro-13-inch-M5-12GB",
        "iPad Pro 13-inch (M4)": _TYPE + "iPad-Pro-13-inch-M4-8GB",
        "iPad Pro (12.9-inch) (6th generation)": _TYPE + "iPad-Pro-12-9-inch-6th-generation-8GB",
    },
}
FAMILIES = {"iphone": "iPhone", "ipad": "iPad"}
PREFERRED_NAMES = {
    "iphone": ("iPhone 18 Pro Max", "iPhone 18 Pro", "iPhone 17e", "iPhone 17"),
    "ipad": (
        "iPad Pro 13-inch (M5)",
        "iPad Pro 11-inch (M5)",
        "iPad Air 13-inch (M4)",
        "iPad Air 11-inch (M4)",
    ),
}
PROVISION_TYPES = {
    family: models[PREFERRED_NAMES[family][0]] for family, models in SNAPSHOT_MODELS.items()
}
UDID_RE = re.compile(r"[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\Z")


class SelectionError(ValueError):
    """The native simulator inventory cannot prove a valid family destination."""


class MissingDevice(SelectionError):
    """Only a valid inventory without a matching device permits creation."""


def _safe_text(value: Any, *, label: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or any(
            unicodedata.category(char).startswith("C") or char in "\u2028\u2029`" for char in value
        )
    ):
        raise SelectionError(f"{label} must be nonempty text without unsafe characters")
    return value


def select_simulator(
    devices_inventory: Any,
    types_inventory: Any,
    *,
    family: str,
    preferred_names: tuple[str, ...] | None = None,
    snapshot: bool = False,
) -> dict[str, str]:
    """Use simctl productFamily as the sole family recognizer; never cross families."""
    if family not in FAMILIES:
        raise SelectionError(f"Unsupported simulator family: {family}")
    if not isinstance(devices_inventory, dict) or not isinstance(
        devices_inventory.get("devices"), dict
    ):
        raise SelectionError("simctl devices inventory has no devices map")
    devices = devices_inventory["devices"]
    if any(not isinstance(key, str) for key in devices):
        raise SelectionError("simctl devices inventory has an invalid runtime key")
    if IOS_27_RUNTIME not in devices:
        raise SelectionError("Exactly one iOS 27.3 simulator runtime is required")
    runtime_devices = devices[IOS_27_RUNTIME]
    if not isinstance(runtime_devices, list):
        raise SelectionError("iOS 27.3 devices inventory must be a list")
    if not isinstance(types_inventory, dict) or not isinstance(
        types_inventory.get("devicetypes"), list
    ):
        raise SelectionError("simctl device types inventory has no devicetypes list")

    families_by_type: dict[str, str] = {}
    for item in types_inventory["devicetypes"]:
        if not isinstance(item, dict):
            raise SelectionError("simctl device type entry must be an object")
        identifier = _safe_text(item.get("identifier"), label="device type identifier")
        product_family = _safe_text(item.get("productFamily"), label="productFamily")
        if identifier in families_by_type:
            raise SelectionError(f"Duplicate device type identifier: {identifier}")
        families_by_type[identifier] = product_family

    candidates: list[dict[str, str]] = []
    seen_udids: set[str] = set()
    for item in runtime_devices:
        if not isinstance(item, dict) or not isinstance(item.get("isAvailable"), bool):
            raise SelectionError("iOS 27.3 device entry has invalid availability")
        if not item["isAvailable"]:
            continue
        name = _safe_text(item.get("name"), label="device name")
        type_id = _safe_text(item.get("deviceTypeIdentifier"), label="device type identifier")
        if type_id not in families_by_type:
            raise SelectionError(f"Unknown device type identifier: {type_id}")
        product_family = families_by_type[type_id]
        if product_family not in FAMILIES.values():
            raise SelectionError(f"Unknown iOS device productFamily: {product_family}")
        udid = _safe_text(item.get("udid"), label="UDID")
        if not UDID_RE.fullmatch(udid):
            raise SelectionError(f"Invalid simulator UDID for {name}")
        if str(UUID(udid)).casefold() in seen_udids:
            raise SelectionError(f"Duplicate simulator UDID for {name}")
        seen_udids.add(str(UUID(udid)).casefold())
        if snapshot:
            expected_type = SNAPSHOT_MODELS[family].get(name)
            if expected_type is None:
                continue
            if type_id != expected_type or product_family != FAMILIES[family]:
                raise SelectionError("Snapshot name does not match its device type")
        if product_family == FAMILIES[family]:
            candidates.append({"device_name": name, "udid": udid})

    if not candidates:
        raise MissingDevice(f"No available {FAMILIES[family]} simulator on iOS 27.3")
    preferred = PREFERRED_NAMES[family] if preferred_names is None else preferred_names
    if snapshot:
        preferred = tuple(SNAPSHOT_MODELS[family])
        if len({item["device_name"] for item in candidates}) != len(candidates):
            raise SelectionError("Ambiguous snapshot simulator")
    order = {name: index for index, name in enumerate(preferred)}
    candidates.sort(
        key=lambda item: (
            order.get(item["device_name"], len(order)),
            item["device_name"],
            item["udid"],
        )
    )
    selected = candidates[0]
    return {
        "family": family,
        "ios_runtime_id": IOS_27_RUNTIME,
        "device_name": selected["device_name"],
        "udid": selected["udid"],
        "destination": f"platform=iOS Simulator,id={selected['udid']}",
    }


def _native(tool: str, *args: str, timeout: int = 30) -> str:
    result = subprocess.run(  # nosec B603: absolute Apple tools and fixed argv, no shell (remove-by: 2027-01-31, ref: PR-2460)
        [tool, *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return result.stdout


def _native_inventory(xcrun: str, *args: str) -> Any:
    return json.loads(_native(xcrun, "simctl", "list", *args, "-j"))


def _available(xcrun: str) -> bool:
    inventory = _native_inventory(xcrun, "runtimes")
    if not isinstance(inventory, dict) or not isinstance(inventory.get("runtimes"), list):
        raise SelectionError("Invalid runtime inventory")
    seen: set[str] = set()
    for item in inventory["runtimes"]:
        if not isinstance(item, dict) or not isinstance(item.get("isAvailable"), bool):
            raise SelectionError("Invalid runtime availability")
        identifier = _safe_text(item.get("identifier"), label="runtime ID")
        version = _safe_text(item.get("version"), label="runtime version")
        if identifier in seen:
            raise SelectionError("Duplicate runtime ID")
        seen.add(identifier)
        if identifier == IOS_27_RUNTIME and (version != RUNTIME_VERSION or not item["isAvailable"]):
            raise SelectionError("iOS 27.3 simulator runtime is incompatible or unavailable")
    return IOS_27_RUNTIME in seen


def _provision_runtime(xcrun: str) -> None:
    if _available(xcrun):
        return
    xcodebuild = shutil.which("xcodebuild")
    if not xcodebuild or not Path(xcodebuild).is_absolute():
        raise SelectionError("xcodebuild is unavailable as an absolute executable")
    print("Installing iOS 27.3 simulator runtime", flush=True)
    _native(
        xcodebuild,
        "-downloadPlatform",
        "iOS",
        "-buildVersion",
        RUNTIME_VERSION,
        "-architectureVariant",
        "arm64",
        timeout=720,
    )
    for _ in range(10):
        if _available(xcrun):
            return
        time.sleep(2)
    raise SelectionError("iOS 27.3 simulator runtime did not register")


def _destination(xcrun: str, family: str, *, provision: bool, snapshot: bool) -> dict[str, str]:
    devices = _native_inventory(xcrun, "devices", "available")
    types = _native_inventory(xcrun, "devicetypes")
    try:
        return select_simulator(devices, types, family=family, snapshot=snapshot)
    except MissingDevice:
        if not provision:
            raise

    available = {
        row["identifier"]
        for row in types["devicetypes"]
        if row["productFamily"] == FAMILIES[family]
    }
    models = (
        SNAPSHOT_MODELS[family]
        if snapshot
        else {PREFERRED_NAMES[family][0]: PROVISION_TYPES[family]}
    )
    for name, type_id in models.items():
        if type_id in available:
            break
    else:
        raise SelectionError(f"No supported {family} device type for provisioning")
    created = _native(xcrun, "simctl", "create", name, type_id, IOS_27_RUNTIME).strip()
    if not UDID_RE.fullmatch(created) or not _available(xcrun):
        raise SelectionError("Simulator creation did not return a valid runtime and UDID")
    selected = select_simulator(
        _native_inventory(xcrun, "devices", "available"),
        _native_inventory(xcrun, "devicetypes"),
        family=family,
        snapshot=True,
    )
    if selected["device_name"] != name or selected["udid"].casefold() != created.casefold():
        raise SelectionError("Created simulator model or UDID did not match the inventory")
    return selected


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--family", choices=tuple(FAMILIES))
    mode.add_argument("--snapshots", action="store_true")
    parser.add_argument("--provision", action="store_true")
    args = parser.parse_args()
    try:
        xcrun = shutil.which("xcrun")
        if not xcrun or not Path(xcrun).is_absolute():
            raise SelectionError("xcrun is unavailable as an absolute executable")
        output_path = os.environ.get("GITHUB_OUTPUT", "")
        if not args.snapshots and not output_path:
            raise SelectionError("GITHUB_OUTPUT is required")
        if args.provision:
            _provision_runtime(xcrun)
        if args.snapshots:
            for family in FAMILIES:
                selected = _destination(xcrun, family, provision=args.provision, snapshot=True)
                print(f"Snapshot {family} on {IOS_27_RUNTIME}: {selected['udid']}")
            return 0
        result = _destination(xcrun, args.family, provision=args.provision, snapshot=False)
        with open(output_path, "a", encoding="utf-8") as output:
            for key, value in result.items():
                print(f"{key}={value}", file=output)
        summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary_path:
            with open(summary_path, "a", encoding="utf-8") as summary:
                print("### iOS Destination Selection", file=summary)
                for key, value in result.items():
                    print(f"- {key}: `{value.replace('`', '')}`", file=summary)
        for key, value in result.items():
            print(f"{key}={value}")
    except (
        OSError,
        subprocess.SubprocessError,
        json.JSONDecodeError,
        SelectionError,
    ) as exc:
        print(f"::error::iOS simulator selection failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
