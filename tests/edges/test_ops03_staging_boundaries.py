"""Fast deterministic state transition checks for CI smoke selection."""

from __future__ import annotations

import pytest

from scripts.ops import staging_monitor as monitor


@pytest.mark.parametrize(
    "profile,signal,ticks",
    [
        ("local", "BlocksWarning", 6),
        ("local", "InodesCritical", 3),
        ("local", "Mount", 1),
        ("local", "Backup", 1),
        ("local", "Worker", 2),
        ("external", "Path", 3),
        ("external", "Heartbeat", 1),
    ],
)
def test_fire_preserve_unknown_and_resolve(profile: str, signal: str, ticks: int) -> None:
    state: monitor.Json = {}
    flags: monitor.Observations = dict.fromkeys(monitor.PROFILES[profile], False)
    flags[signal] = True
    for tick in range(ticks):
        now = 1000 + tick * 60
        result = monitor._advance(profile, state, flags, now)
        assert result == ({signal: 1000} if tick == ticks - 1 else {})
    for offset, fault in enumerate([None, False, None, True, False, False, False], start=1):
        flags[signal] = fault
        result = monitor._advance(profile, state, flags, now + 60 * offset)
        assert result == ({} if offset == 7 else {signal: -1000 if offset == 6 else 1000})


def test_gap_is_not_continuity_or_recovery() -> None:
    state: monitor.Json = {}
    flags: monitor.Observations = dict.fromkeys(monitor.EXTERNAL, False)
    flags["Path"] = True
    for now in (1000, 1060, 1300, 1360):
        assert monitor._advance("external", state, flags, now) == {}
    assert monitor._advance("external", state, flags, 1420) == {"Path": 1300}
    flags["Path"] = False
    for now in (1480, 1700):
        assert monitor._advance("external", state, flags, now) == {"Path": 1300}
    with pytest.raises(ValueError):
        monitor._advance("external", state, flags, 1700)
    with pytest.raises(ValueError):
        monitor._advance("external", state, {"other": True}, 1760)
