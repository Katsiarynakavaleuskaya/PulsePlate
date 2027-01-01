"""Opt-in FitChef replay of independently bound synthetic observations, in memory only."""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, fields, is_dataclass, replace
from datetime import date, datetime, timezone
from typing import cast, get_args, get_type_hints

from pydantic import BaseModel

from app.schemas import user_coaching_state as coaching
from core.bayes.daily_adherence import DailyEstimate
from core.evidence.federation import EvidenceProjectionV1, select_claim_neighborhood
from core.evidence.fingerprints import JsonValue, fingerprint_payload
from core.ocw.cognitive_state import (
    MAX_STEPS,
    POLICY_VERSION,
    CognitiveStateV1,
    EvidenceV1,
    ObservationV1,
    OCWTransitionV1,
    replay,
)
from scripts.orchestration.qoder_dispatch_bridge import (
    build_ocw_evidence_attachment,
    validate_ocw_invocation,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class Binding:
    scope: str
    step: int
    subject: int
    goal_ref: str | None
    goal_version_ref: str | None
    assembled_at: str
    shadow_enabled: bool
    allowed_scenarios: tuple[coaching.FitChefCoachingScenario, ...] | None


@dataclass(frozen=True, slots=True)
class Expected:
    """Caller-owned control captured separately, before reading the candidate."""

    binding: Binding
    result_fingerprint: str
    invocation: dict[str, object] | None = None


@dataclass(frozen=True, slots=True)
class Observed:
    binding: Binding
    previous_step: int | None
    result: coaching.MarkovCoachingOrchestrationResultV1
    projection: EvidenceProjectionV1 | None = None
    evidence: dict[str, object] | None = None


@dataclass(frozen=True, slots=True)
class ReferenceStep:
    step: int
    values: dict[str, JsonValue]
    changed_fields: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ReplayReport:
    """Keep confidence values in memory. Only the restricted summary is serialized."""

    transitions: tuple[OCWTransitionV1, ...]
    encoded: bytes


def _check_binding(binding: Binding) -> None:
    if (
        type(binding) is not Binding
        or type(binding.scope) is not str
        or not binding.scope.strip()
        or type(binding.step) is not int
        or type(binding.subject) is not int
        or type(binding.assembled_at) is not str
        or type(binding.shadow_enabled) is not bool
        or any(
            ref is not None and type(ref) is not str
            for ref in (binding.goal_ref, binding.goal_version_ref)
        )
    ):
        raise ValueError("binding")
    allowed = binding.allowed_scenarios
    if allowed is not None and (
        type(allowed) is not tuple
        or any(
            type(item) is not str or item not in get_args(coaching.FitChefCoachingScenario)
            for item in allowed
        )
    ):
        raise ValueError("binding")


def _prepare(expected: tuple[Expected, ...]) -> tuple[Expected, ...]:
    if type(expected) is not tuple or not 1 <= len(expected) <= MAX_STEPS:
        raise ValueError("expected")
    prepared: list[Expected] = []
    for row in expected:
        if type(row) is not Expected or type(row.result_fingerprint) is not str:
            raise ValueError("expected")
        binding = row.binding
        _check_binding(binding)
        if (
            binding.scope != expected[0].binding.scope
            or binding.subject != expected[0].binding.subject
        ):
            raise ValueError("expected")
        invocation = None if row.invocation is None else validate_ocw_invocation(row.invocation)
        prepared.append(replace(row, invocation=invocation))
    return tuple(prepared)


_MODELS = (
    coaching.MarkovCoachingOrchestrationResultV1,
    coaching.UserCoachingStateV1,
    coaching.ProfileSignalSnapshot,
    coaching.CoachingGoalAuthoritySnapshotV1,
    coaching.AdherenceSnapshot,
    coaching.RecentBehaviorSnapshot,
    coaching.MarkovCoachingOrchestrationTraceV1,
    coaching.MarkovCoachingTransitionPlanV1,
    coaching.MarkovScenarioProbability,
    coaching.PromptSafeMarkovTransitionContext,
)


def _check_record_fields(record: object) -> None:
    """Dataclass equality can overlook extras and fall back to class defaults."""
    cls = type(record)
    if not is_dataclass(cls):
        raise ValueError("fields")
    keys = vars(record).keys()
    if any(type(key) is not str for key in keys) or keys != {field.name for field in fields(cls)}:
        raise ValueError("fields")


def _native(value: object, name: str = "") -> object:
    """Read original fields before serializers can drop extras or convert types."""
    if type(value) in _MODELS:
        model = cast(BaseModel, value)
        if (
            model.model_extra is not None
            or any(type(key) is not str for key in vars(model))
            or vars(model).keys() != type(model).model_fields.keys()
        ):
            raise ValueError("fields")
        return {key: _native(child, key) for key, child in vars(model).items()}
    if type(value) is DailyEstimate:
        _check_record_fields(value)
        return {key: _native(child, key) for key, child in vars(value).items()}
    if type(value) is tuple:
        return tuple(_native(child) for child in value)
    if type(value) is datetime and value.tzinfo is not None:
        # Read the supplied tzinfo once. Only its fixed offset is part of the
        # ISO binding, and subsequent validators and encoders must not call it.
        try:
            offset = value.utcoffset()
        except Exception as exc:
            raise ValueError("date") from exc
        if offset is None:
            raise ValueError("date")
        return value.replace(tzinfo=timezone(offset))
    if type(value) is float:
        shape = name in {"alpha", "beta", "complete_shape", "incomplete_shape"}
        if not math.isfinite(value) or not (value > 0 if shape else 0 <= value <= 1):
            raise ValueError("score")
    elif value is not None and type(value) not in (int, bool, str, datetime, date):
        raise ValueError("primitive")
    return value


def _date_value(value: date) -> dict[str, str]:
    if type(value) not in (date, datetime):
        raise ValueError("date")
    return {type(value).__name__: value.isoformat()}


def _encode(value: object) -> bytes:
    return json.dumps(
        value, default=_date_value, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("ascii")


def _markov(row: Observed, control: Expected) -> coaching.MarkovCoachingOrchestrationResultV1:
    if type(row.result) is not coaching.MarkovCoachingOrchestrationResultV1:
        raise ValueError("model")
    raw = _native(row.result)
    result = coaching.MarkovCoachingOrchestrationResultV1.model_validate(raw)
    # Canonical validators deliberately recompute some caller-supplied fields.
    # Compare the full tree, including bool/int/float and native time representations.
    if _encode(raw) != _encode(_native(result)):
        raise ValueError("normalization")
    state, plan, trace = result.coaching_state, result.transition_plan, result.decision_trace
    binding = control.binding
    if (
        state.user_id != binding.subject
        or state.goal.goal_ref != binding.goal_ref
        or state.goal.goal_version_ref != binding.goal_version_ref
        or state.assembled_at.isoformat() != binding.assembled_at
        or (trace.decision_status != "shadow_disabled") != binding.shadow_enabled
    ):
        raise ValueError("identity")
    if plan is None:
        if (
            trace.recommended_scenario is not None
            or trace.transition_state is not None
            or trace.planner_version is not None
            or trace.confidence != 0.0
            or trace.ranked_scenario_count
            or trace.available_scenario_count
            or (trace.decision_status == "no_recommendation")
            != ("planner_unavailable" in trace.degrade_reasons)
        ):
            raise ValueError("absent_plan")
    else:
        allowed = binding.allowed_scenarios
        if (
            plan.available_scenarios
            != tuple(s for s in state.available_scenarios if allowed is None or s in allowed)
            or (plan.recommended_scenario is None) != (trace.decision_status == "no_recommendation")
            or "planner_unavailable" in trace.degrade_reasons
        ):
            raise ValueError("plan")
    if fingerprint_payload(result.model_dump(mode="json")) != control.result_fingerprint:
        raise ValueError("capture")
    return result


def _evidence(row: Observed, control: Expected) -> tuple[EvidenceV1, str | None]:
    if control.invocation is None:
        if row.projection is not None or row.evidence is not None:
            raise ValueError("unexpected")
        return EvidenceV1(), None
    if (
        row.projection is None
        or type(row.evidence) is not dict
        or any(type(key) is not str for key in row.evidence)
    ):
        raise ValueError("missing")
    query = cast(dict[str, str], control.invocation["binding"])
    neighborhood = select_claim_neighborhood(
        row.projection,
        claim_ref=query["claim_ref"],
        context_ref=query["context_ref"],
        time_scope=query["time_scope"],
    )
    # Selection bounds and re-admits the full graph, then returns rebuilt
    # records. Inspect the original non-slotted inventory, even outside the query.
    snapshot = row.projection.snapshot
    _check_record_fields(snapshot)
    for entry in snapshot.assets:
        _check_record_fields(entry)
        _check_record_fields(entry.asset)
    for records in (snapshot.links, snapshot.assertions, row.projection.assessments):
        for record in records:
            _check_record_fields(record)
    attachment = build_ocw_evidence_attachment(
        neighborhood, expected_invocation=control.invocation, observed=row.evidence
    )
    sources = attachment["sources"]
    current = tuple(link.relation for link in neighborhood.main_links)
    history = tuple(link.relation for link in neighborhood.history_links)
    return (
        EvidenceV1(
            lookup=neighborhood.lookup_state,
            input_fingerprint=attachment["neighborhood"]["input_fingerprint"],
            result_fingerprint=neighborhood.result_fingerprint,
            content_statuses=tuple(source["content_status"] for source in sources),
            body_fingerprints=tuple(
                source["body_sha256"] if source["content_status"] == "loaded" else None
                for source in sources
            ),
            current_contradicted=current.count("contradicted_by"),
            current_invalidated=current.count("invalidated_by"),
            historical_contradicted=history.count("contradicted_by"),
            historical_invalidated=history.count("invalidated_by"),
        ),
        attachment["material_fingerprint"],
    )


def _observe(
    row: Observed, control: Expected, revisions: dict[tuple[str, str], int]
) -> ObservationV1:
    if type(row) is not Observed:
        raise ValueError("observation")
    _check_binding(row.binding)
    if row.binding != control.binding:
        raise ValueError("binding")
    result = _markov(row, control)
    evidence, invocation = _evidence(row, control)
    state = result.coaching_state
    goal, adherence = state.goal, state.adherence
    daily = state.daily_adherence
    trace, plan = result.decision_trace, result.transition_plan
    revision = None
    if goal.goal_ref is not None and goal.goal_version_ref is not None:
        revision = revisions.setdefault((goal.goal_ref, goal.goal_version_ref), len(revisions) + 1)
    snapshot = CognitiveStateV1(
        goal_status=goal.status,
        goal_active=goal.has_active_authority,
        goal_source=goal.source,
        goal_data_status=goal.data_status,
        goal_revision=revision,
        observation_count=adherence.n,
        source_status=adherence.source_status,
        needs_more_data=adherence.needs_more_data,
        adherence_confidence=adherence.confidence,
        adherence_confidence_source=adherence.analyzer_key,
        daily_incomplete_probability=None if daily is None else daily.incomplete_probability,
        decision_status=trace.decision_status,
        no_intervention_reason=trace.no_intervention_reason,
        transition_state=trace.transition_state,
        recommended_scenario=trace.recommended_scenario,
        plan_reasons=() if plan is None else plan.reasons,
        planner_confidence=None if plan is None else plan.confidence,
        planner_confidence_source=None if plan is None else plan.plan_version,
        state_degraded=trace.state_degraded,
        planner_degraded=trace.planner_degraded,
        degrade_reasons=trace.degrade_reasons,
        evidence=evidence,
    )
    capture = fingerprint_payload(
        {"binding": asdict(row.binding), "result": control.result_fingerprint}
    )
    return ObservationV1(row.binding.step, row.previous_step, snapshot, capture, invocation)


def _reference_fields() -> dict[str, object]:
    """Derive the fixed flat inventory independently of any actual replay step."""
    state = get_type_hints(CognitiveStateV1)
    evidence = get_type_hints(EvidenceV1)
    return {
        **{f.name: state[f.name] for f in fields(CognitiveStateV1) if f.name != "evidence"},
        **{f"evidence.{f.name}": evidence[f.name] for f in fields(EvidenceV1)},
    }


def _matches_field(name: str, value: object, annotation: object) -> bool:
    """v1 has only builtin scalars, optional scalars and flat source/code tuples."""
    if annotation in (tuple[str, ...], tuple[str | None, ...]):
        return type(value) is tuple and all(
            type(item) is str or (item is None and annotation == tuple[str | None, ...])
            for item in value
        )
    if type(value) not in (str, int, bool, float, type(None)):
        return False
    if type(value) is float and not 0.0 <= value <= 1.0:
        return False
    if type(value) is int and value < (1 if name == "goal_revision" else 0):
        return False
    return type(value) is annotation or type(value) in get_args(annotation)


def _report(
    events: tuple[OCWTransitionV1, ...], reference: tuple[ReferenceStep, ...]
) -> ReplayReport:
    if type(reference) is not tuple or not 1 <= len(reference) <= MAX_STEPS:
        raise ValueError("reference")
    actual = {event.step: event for event in events}
    expected: dict[int, ReferenceStep] = {}
    schema = _reference_fields()
    for item in reference:
        if (
            type(item) is not ReferenceStep
            or type(item.step) is not int
            or not 1 <= item.step <= MAX_STEPS
            or item.step in expected
            or type(item.values) is not dict
            or any(type(key) is not str for key in item.values)
            or item.values.keys() != schema.keys()
            or any(not _matches_field(key, item.values[key], schema[key]) for key in schema)
            or type(item.changed_fields) is not tuple
            or any(type(key) is not str or key not in schema for key in item.changed_fields)
        ):
            raise ValueError("reference")
        expected[item.step] = item
    differences: list[dict[str, JsonValue]] = []
    for step in range(1, MAX_STEPS + 1):
        event, target = actual.get(step), expected.get(step)
        if event is None and target is None:
            continue
        if event is None or target is None:
            code = "missing_step" if event is None else "extra_step"
            differences.append({"step": step, "field": "step", "code": code})
            continue
        values = event.state.projection()
        changed = [name for name in values if values[name] != target.values[name]]
        if event.changed_fields != target.changed_fields:
            changed.append("changed_fields")
        for name in changed:
            differences.append({"step": step, "field": name, "code": "different_value"})
    steps: list[dict[str, JsonValue]] = [
        {
            "step": event.step,
            "event": event.event,
            "changed_fields": event.changed_fields,
            "snapshot_id": event.snapshot_id,
            "previous_snapshot_id": event.previous_snapshot_id,
            "event_key": event.event_key,
            "goal_status": event.state.goal_status,
            "decision_status": event.state.decision_status,
            "no_intervention_reason": event.state.no_intervention_reason,
            "transition_state": event.state.transition_state,
            "recommended_scenario": event.state.recommended_scenario,
            "degrade_reasons": event.state.degrade_reasons,
            "observation_count": event.state.observation_count,
            "evidence": asdict(event.state.evidence),
        }
        for event in events
    ]
    report: dict[str, JsonValue] = {
        "schema_version": "ocw_replay_v1",
        "asset_type": "gate_report",
        "policy_version": POLICY_VERSION,
        "upstream_assets": tuple(event.invocation_fingerprint for event in events),
        "admission_behavior": "synthetic_bound_inputs_only",
        "replay_behavior": "read_only",
        "authority_granted": False,
        "answer_change_allowed": False,
        "steps": steps,
        "differences": differences,
        "first_difference": differences[0] if differences else None,
    }
    report["idempotency_key"] = fingerprint_payload({"purpose": "ocw-replay", "report": report})
    report["fingerprint"] = fingerprint_payload(report)
    return ReplayReport(events, _encode(report))


def replay_fitchef(
    *,
    expected: tuple[Expected, ...],
    observed: tuple[Observed, ...],
    reference: tuple[ReferenceStep, ...],
    enabled: bool = False,
) -> ReplayReport | None:
    """Reject malformed material as a unit without disclosing native exceptions."""
    if enabled is False:
        return None
    if enabled is not True:
        raise ValueError("enabled_type")
    if type(observed) is not tuple or not 1 <= len(observed) <= MAX_STEPS:
        raise ValueError("step_count")
    code = "expected_binding"
    try:
        prepared = _prepare(expected)
        if len(prepared) != len(observed):
            raise ValueError("binding_count")
        code = "observation_invalid"
        revisions: dict[tuple[str, str], int] = {}
        inputs = tuple(
            _observe(row, control, revisions)
            for row, control in zip(observed, prepared, strict=True)
        )
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
        pass
    else:
        events = replay(prepared[0].binding.scope, inputs)
        try:
            return _report(events, reference)
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
            code = "reference_invalid"
    raise ValueError(code)
