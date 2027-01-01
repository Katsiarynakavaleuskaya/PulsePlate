"""Bounded replay controls over already admitted synthetic fields."""

from __future__ import annotations

from dataclasses import FrozenInstanceError, replace
from typing import cast

import pytest

from core.evidence.fingerprints import fingerprint_payload
from core.ocw.cognitive_state import CognitiveStateV1, EvidenceV1, ObservationV1, replay

STATE = CognitiveStateV1(
    goal_status="unavailable",
    goal_active=False,
    goal_source="unavailable",
    goal_data_status="unavailable",
    goal_revision=None,
    observation_count=0,
    source_status="default",
    needs_more_data=True,
    adherence_confidence=0.35,
    adherence_confidence_source="v1:adherence",
    daily_incomplete_probability=None,
    decision_status="no_intervention",
    no_intervention_reason="goal_unavailable",
    transition_state=None,
    recommended_scenario=None,
    plan_reasons=(),
    planner_confidence=None,
    planner_confidence_source=None,
    state_degraded=False,
    planner_degraded=False,
    degrade_reasons=(),
)
FIRST = ObservationV1(1, None, STATE, fingerprint_payload("capture"), None)
SECOND = replace(FIRST, step=2, previous_step=1)
OTHER = fingerprint_payload("other")


def test_A10_snapshot_and_event_identity() -> None:
    second = replace(SECOND, capture_fingerprint=fingerprint_payload("new-capture"))
    chain = (FIRST, FIRST, second)
    initial, repeated = replay("one", chain)
    assert replay("one", (FIRST, second)) == (initial, repeated)
    assert initial.previous_snapshot_id is None and initial.event == "initial"
    assert repeated.previous_snapshot_id == repeated.snapshot_id == initial.snapshot_id
    assert repeated.event == "unchanged" and repeated.changed_fields == ()
    assert initial.event_key != repeated.event_key
    assert replay("two", chain)[0].event_key != initial.event_key
    before = STATE.snapshot_id
    STATE.projection().clear()
    assert STATE.snapshot_id == before
    with pytest.raises(FrozenInstanceError):
        setattr(STATE, "observation_count", 1)


def test_A10_signed_zero_does_not_split_snapshot_identity() -> None:
    zero = replace(STATE, adherence_confidence=0.0, daily_incomplete_probability=0.0)
    negative = replace(STATE, adherence_confidence=-0.0, daily_incomplete_probability=-0.0)
    first, second = replay("one", (replace(FIRST, state=zero), replace(SECOND, state=negative)))
    assert first.snapshot_id == second.snapshot_id
    assert second.changed_fields == () and second.event == "unchanged"


def test_A09_simultaneous_changes_and_predecessor_identity() -> None:
    evidence = EvidenceV1(
        lookup="present",
        input_fingerprint=fingerprint_payload("inventory"),
        result_fingerprint=fingerprint_payload("neighborhood"),
        content_statuses=("loaded",),
        body_fingerprints=(fingerprint_payload("source"),),
        current_contradicted=1,
        historical_invalidated=1,
    )
    changed = replace(STATE, observation_count=1, source_status="loaded", evidence=evidence)
    last = replace(SECOND, state=changed)
    first, next_event = replay("one", (FIRST, last))
    assert next_event.event == "changed"
    assert next_event.changed_fields == (
        "observation_count",
        "source_status",
        "evidence.lookup",
        "evidence.input_fingerprint",
        "evidence.result_fingerprint",
        "evidence.content_statuses",
        "evidence.body_fingerprints",
        "evidence.current_contradicted",
        "evidence.historical_invalidated",
    )
    assert next_event.previous_snapshot_id == first.snapshot_id != next_event.snapshot_id
    alternate = replace(FIRST, state=changed)
    assert replay("one", (alternate, last))[1].event_key != next_event.event_key


@pytest.mark.parametrize("length", (1, 32))
def test_A10_bounds(length: int) -> None:
    raw = tuple(replace(FIRST, step=i + 1, previous_step=i or None) for i in range(length))
    assert len(replay("one", raw)) == length
    assert replay("one", (FIRST,) * length) == replay("one", (FIRST,))


@pytest.mark.parametrize(
    ("raw", "code"),
    (
        ((), "step_count"),
        ((FIRST,) * 33, "step_count"),
        ((SECOND,), "step_gap"),
        ((FIRST, replace(SECOND, step=3)), "step_gap"),
        ((FIRST, SECOND, FIRST), "step_order"),
        ((FIRST, replace(SECOND, previous_step=None)), "step_predecessor"),
        ((replace(FIRST, previous_step=0),), "step_predecessor"),
        ((replace(FIRST, step=True),), "step_type"),
        ((FIRST, replace(SECOND, previous_step=True)), "step_type"),
        ((cast(ObservationV1, object()),), "step_type"),
        ((FIRST, replace(FIRST, capture_fingerprint=OTHER)), "step_conflict"),
        ((FIRST, replace(FIRST, invocation_fingerprint=OTHER)), "step_conflict"),
        ((FIRST, replace(FIRST, state=replace(STATE, observation_count=1))), "step_conflict"),
    ),
)
def test_A10_reject_whole_chain(raw: tuple[ObservationV1, ...], code: str) -> None:
    with pytest.raises(ValueError) as error:
        replay("one", raw)
    assert error.value.args == (code,)
