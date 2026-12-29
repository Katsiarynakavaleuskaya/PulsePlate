"""Guard the B01 iOS AppIcon inventory and canonical validator result.

The current-Xcode/actool-qualified marketing entry has four exact keys:
filename, idiom, scale, and size. The unified release validator owns marketing PNG
signature, IHDR, CRC, dimensions, and approved-byte identity checks.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from PIL import Image

from scripts.release import check_ios_appstore_verify as validator_module

REPO_ROOT = Path(__file__).resolve().parents[2]
CONTENTS_JSON = (
    REPO_ROOT / "ios" / "PulsePlate" / "Assets.xcassets" / "AppIcon.appiconset" / "Contents.json"
)
EXPECTED_MARKETING_ENTRY = {
    "filename": "AppIcon-1024.png",
    "idiom": "ios-marketing",
    "scale": "1x",
    "size": "1024x1024",
}


def test_appicon_marketing_entry_is_declared_once() -> None:
    """Contents.json must declare exactly one ios-marketing entry at 1024x1024."""
    assert not CONTENTS_JSON.is_symlink(), "AppIcon Contents.json must be a regular repo file"
    assert CONTENTS_JSON.is_file(), f"Missing {CONTENTS_JSON.relative_to(REPO_ROOT)}"

    data = json.loads(CONTENTS_JSON.read_text(encoding="utf-8"))
    marketing_entries = [
        img for img in data.get("images", []) if img.get("idiom") == "ios-marketing"
    ]

    assert (
        len(marketing_entries) == 1
    ), f"Expected exactly 1 ios-marketing entry, found {len(marketing_entries)}"

    entry = marketing_entries[0]
    assert entry == EXPECTED_MARKETING_ENTRY, (
        "ios-marketing entry must contain exactly the canonical four-field tuple; " f"got {entry}"
    )


def test_appicon_marketing_validator_reports_exact_canonical_success() -> None:
    """The sole canonical PNG validator must report the exact admitted success."""

    assert validator_module.check_appicon_marketing() == [
        (
            True,
            "appicon_marketing",
            "AppIcon exact ios-marketing slot and approved PNG OK (AppIcon-1024.png)",
        )
    ]


# Approved B01 Appendix A, sorted by product path. Each UTF-8 row is path<TAB>sha256<LF>.
P01_INVENTORY_SHA256 = (
    "aaa2a01c3a41d20fa55c12b7d233fe383c8cfdacab9320262709231e6608ac96"  # pragma: allowlist secret
)
P01_ICC_SHA256 = (
    "2b3aa1645779a9e634744faf9b01e9102b0c9b88fd6deced7934df86b949af7e"  # pragma: allowlist secret
)


def test_b01_appicon_slots_and_approved_files() -> None:
    """Check every iOS slot and the exact named exports, including shared pixel sizes."""
    directory = CONTENTS_JSON.parent
    assert directory.resolve() == directory and directory.is_dir()
    assert CONTENTS_JSON.is_file() and not CONTENTS_JSON.is_symlink()
    slots = []
    sizes = {}
    for idiom, points, scales in (
        ("iphone", (20, 29, 40, 60), (2, 3)),
        ("ipad", (20, 29, 40, 76), (1, 2)),
        ("ipad", (83.5,), (2,)),
    ):
        for side in points:
            for scale in scales:
                name = f"AppIcon-{side}@{scale}x.png"
                sizes[name] = int(side * scale)
                slots.append(
                    {
                        "filename": name,
                        "idiom": idiom,
                        "scale": f"{scale}x",
                        "size": f"{side}x{side}",
                    }
                )
    slots.append(EXPECTED_MARKETING_ENTRY)
    sizes[EXPECTED_MARKETING_ENTRY["filename"]] = 1024
    assert len(slots) == 18 and len(sizes) == 15
    metadata = json.loads(CONTENTS_JSON.read_text(encoding="utf-8"))
    assert metadata == {"images": slots, "info": {"author": "xcode", "version": 1}}
    assert {item.name for item in directory.iterdir()} == {*sizes, "Contents.json"}

    inventory = {}
    for name in sorted(sizes):
        path = directory / name
        assert path.is_file() and not path.is_symlink(), name
        assert 0 < path.stat().st_size <= 512_000, name
        relative_path = path.relative_to(REPO_ROOT).as_posix()
        inventory[relative_path] = hashlib.sha256(path.read_bytes()).hexdigest()
    rows = "".join(f"{path}\t{digest}\n" for path, digest in inventory.items())
    assert hashlib.sha256(rows.encode("utf-8")).hexdigest() == P01_INVENTORY_SHA256, inventory

    canon = REPO_ROOT / "docs/design/FITCHEF_MASCOT_ASSET_CANON.md"
    text = canon.read_text(encoding="utf-8")
    heading = "\n## BRAND-B01 Apple artwork\n"
    assert text.count(heading) == 1
    section = text.split(heading)[1].split("\n## ", 1)[0]
    records = []
    for line in section.splitlines():
        if "AppIcon.appiconset/" in line:
            assert line.startswith("|") and line.endswith("|")
            columns = [cell.strip() for cell in line[1:-1].split("|")]
            assert len(columns) == 6
            records.append((columns[2], columns[3]))
    assert sorted(records) == [(f"`{path}`", f"`{digest}`") for path, digest in inventory.items()]

    for name, side_px in sizes.items():
        with Image.open(directory / name) as image:
            assert image.format == "PNG" and image.mode == "RGB", name
            assert image.size == (side_px, side_px), name
            assert "transparency" not in image.info, name
            profile = image.info["icc_profile"]
            assert len(profile) == 3144 and hashlib.sha256(profile).hexdigest() == P01_ICC_SHA256
            image.verify()
