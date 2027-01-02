"""Finite replay over already admitted observations. No decision policy lives here."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import ClassVar, Literal

from core.evidence.fingerprints import JsonValue, fingerprint_payload

MAX_STEPS = 32
POLICY_VERSION = "ocw1b-replay-v1"


@dataclass(frozen=True, slots=True)
class EvidenceV1:
    """Positional source tuples preserve the canonical neighborhood asset order."""

    lookup: str = "no_attachment"
    input_fingerprint: str | None = None
    result_fingerprint: str | None = None
    content_statuses: tuple[str, ...] = ()
    body_fingerprints: tuple[str | None, ...] = ()
    current_contradicted: int = 0
    current_invalidated: int = 0
    historical_contradicted: int = 0
    historical_invalidated: int = 0


@dataclass(frozen=True, slots=True, kw_only=True)
class CognitiveStateV1:
    """The declaration order fixes the order of simultaneous changes."""

    schema_version: ClassVar[str] = "cognitive_state_v1"
    policy_version: ClassVar[str] = POLICY_VERSION
    goal_status: str
    goal_active: bool
    goal_source: str
    goal_data_status: str
    goal_revision: int | None
    observation_count: int
    source_status: str
    needs_more_data: bool
    adherence_confidence: float
    adherence_confidence_source: str
    daily_incomplete_probability: float | None
    decision_status: str
    no_intervention_reason: str | None
    transition_state: str | None
    recommended_scenario: str | None
    plan_reasons: tuple[str, ...]
    planner_confidence: float | None
    planner_confidence_source: str | None
    state_degraded: bool
    planner_degraded: bool
    degrade_reasons: tuple[str, ...]
    evidence: EvidenceV1 = EvidenceV1()

    def projection(self) -> dict[str, JsonValue]:
        """Return a fresh ordered projection shared by hashing and comparison."""
        values = asdict(self)
        evidence = values.pop("evidence")
        # JSON preserves the sign of zero while numeric comparison does not.
        for name, value in values.items():
            if type(value) is float and value == 0.0:
                values[name] = 0.0
        return {**values, **{f"evidence.{name}": value for name, value in evidence.items()}}

    @property
    def snapshot_id(self) -> str:
        digest: str = fingerprint_payload(
            {
                "schema_version": self.schema_version,
                "policy_version": self.policy_version,
                "fields": self.projection(),
            }
        )
        return digest


@dataclass(frozen=True, slots=True)
class ObservationV1:
    step: int
    previous_step: int | None
    state: CognitiveStateV1
    capture_fingerprint: str
    invocation_fingerprint: str | None


@dataclass(frozen=True, slots=True)
class OCWTransitionV1:
    step: int
    previous_snapshot_id: str | None
    snapshot_id: str
    event: Literal["initial", "changed", "unchanged"]
    changed_fields: tuple[str, ...]
    event_key: str
    invocation_fingerprint: str | None
    state: CognitiveStateV1


def replay(scope: str, observations: tuple[ObservationV1, ...]) -> tuple[OCWTransitionV1, ...]:
    """Check the supplied chain in order. Only an adjacent full repeat is idempotent."""
    if type(observations) is not tuple or not 1 <= len(observations) <= MAX_STEPS:
        raise ValueError("step_count")
    transitions: list[OCWTransitionV1] = []
    previous: ObservationV1 | None = None
    for item in observations:
        if type(item) is not ObservationV1 or type(item.step) is not int:
            raise ValueError("step_type")
        if item.previous_step is not None and type(item.previous_step) is not int:
            raise ValueError("step_type")
        if previous is not None and item.step == previous.step:
            if item != previous:
                raise ValueError("step_conflict")
            continue
        if item.step <= len(transitions):
            raise ValueError("step_order")
        if item.step != len(transitions) + 1:
            raise ValueError("step_gap")
        if item.previous_step != (previous.step if previous else None):
            raise ValueError("step_predecessor")

        before = previous.state.projection() if previous else {}
        changes = tuple(
            key for key, value in item.state.projection().items() if before and value != before[key]
        )
        prior_id = transitions[-1].snapshot_id if transitions else None
        snapshot_id = item.state.snapshot_id
        event: Literal["initial", "changed", "unchanged"] = (
            "initial" if previous is None else "changed" if changes else "unchanged"
        )
        event_key = fingerprint_payload(
            {
                "policy_version": POLICY_VERSION,
                "scope": scope,
                "step": item.step,
                "previous_snapshot_id": prior_id,
                "snapshot_id": snapshot_id,
                "event": event,
            }
        )
        transitions.append(
            OCWTransitionV1(
                item.step,
                prior_id,
                snapshot_id,
                event,
                changes,
                event_key,
                item.invocation_fingerprint,
                item.state,
            )
        )
        previous = item
    return tuple(transitions)
