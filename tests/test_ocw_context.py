"""Check OCW wire sizes independently of the CLI envelope tests."""

from __future__ import annotations

import json

import pytest

from scripts.orchestration.qoder_dispatch_bridge import validate_ocw_wire_size


@pytest.mark.parametrize("pretty", [False, True])
def test_actual_depth_one_wire_boundary(pretty: bool) -> None:
    data = {"text": ""}
    options = {"ensure_ascii": False, "indent": 2 if pretty else None, "sort_keys": False}
    encoded = json.dumps({"ocw_evidence": data}, **options)
    empty = json.dumps({"ocw_evidence": None}, **options)
    overhead = len(empty.encode()) - 4
    data["text"] = "x" * (65536 - (len(encoded.encode()) - overhead))
    assert validate_ocw_wire_size(data, pretty=pretty) == 65536
    data["text"] += "x"
    with pytest.raises(ValueError, match="ocw_wire_limit"):
        validate_ocw_wire_size(data, pretty=pretty)


def test_pretty_and_unicode_escaping_use_actual_wire_bytes() -> None:
    data = {"text": 'я💥\n\\"' * 100}
    compact = validate_ocw_wire_size(data, pretty=False)
    pretty = validate_ocw_wire_size(data, pretty=True)
    assert pretty > compact
    for invalid in (float("nan"), float("inf"), "\ud800"):
        with pytest.raises(ValueError, match="ocw_json"):
            validate_ocw_wire_size({"text": invalid}, pretty=False)
