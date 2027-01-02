"""Snapshot immutability and numeric identity for synthetic observations."""

from __future__ import annotations

from dataclasses import FrozenInstanceError, replace

import pytest

from core.ocw.cognitive_state import CognitiveStateV1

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


def test_A10_immutable_snapshot_and_independent_projection() -> None:
    before = STATE.snapshot_id
    STATE.projection().clear()
    assert STATE.snapshot_id == before
    with pytest.raises(FrozenInstanceError):
        setattr(STATE, "observation_count", 1)


def test_A10_signed_zero_does_not_split_snapshot_identity() -> None:
    zero = replace(STATE, adherence_confidence=0.0, daily_incomplete_probability=0.0)
    negative = replace(STATE, adherence_confidence=-0.0, daily_incomplete_probability=-0.0)
    assert zero.snapshot_id == negative.snapshot_id
    assert type(negative.projection()["adherence_confidence"]) is float
    assert type(negative.projection()["observation_count"]) is int
    assert negative.projection()["goal_active"] is False
