"""Synthetic FitChef replay controls frozen before OCW-1B implementation."""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path
from typing import NamedTuple, cast
from unittest.mock import Mock

import pytest
from sqlalchemy.orm import Session

from app.schemas.user_coaching_state import (
    AdherenceSnapshot,
    CoachingGoalAuthoritySnapshotV1,
    CoachingGoalStatus,
    FitChefCoachingScenario,
    MarkovCoachingOrchestrationResultV1,
    UserCoachingStateV1,
)
from app.services import coaching_markov_orchestration_adapter as adapter
from app.services.coaching_transition_planner import build_markov_coaching_transition_plan
from core.bayes.daily_adherence import Closing, estimate_daily
from core.evidence.assets import create_evidence_asset_ref
from core.evidence.federation import (
    ClaimNeighborhoodV1,
    EvidenceProjectionV1,
    build_evidence_projection,
    select_claim_neighborhood,
)
from core.evidence.fingerprints import JsonValue, fingerprint_payload
from core.evidence.relations import parse_snapshot
from scripts.evals import fitchef_ocw_replay as ocw
from scripts.orchestration.qoder_dispatch_bridge import (
    build_ocw_evidence_attachment,
    validate_ocw_wire_size,
)

# BEGIN OCW REFERENCE
VERSION = "OCW-1B-AC-v1"
SUBJECT = 819_753_462
STAMP = datetime(2026, 12, 26, 9, tzinfo=timezone.utc)
MARKER = "PRIVATE_OCW_PROBE"
DISABLED = (None, 0)  # no report, no input reads
COLD = (
    "cold_start_default",
    "default_prior_not_observed_slip",
    "recent_behavior_unavailable",
)


class Decision(NamedTuple):
    status: str
    abstention: str | None = None
    transition: str | None = None
    scenario: str | None = None
    confidence: float | None = None
    reasons: tuple[str, ...] = ()
    degraded: tuple[str, ...] = ()
    state_degraded: bool = False
    planner_degraded: bool = False


READY = Decision(
    "ready",
    transition="cold_start_default",
    scenario="mascot_insight",
    confidence=0.35,
    reasons=(*COLD, "mascot_fallback_allowed"),
)
STEADY = Decision(
    "ready",
    transition="steady_state_default",
    scenario="mascot_insight",
    confidence=0.5,
    reasons=("recent_behavior_unavailable",),
)
DECISIONS = {
    "A02-cold": Decision("no_intervention", "goal_unavailable"),
    "A03-active": READY,
    "A03-paused": Decision("no_intervention", "goal_paused"),
    "A04-withdrawn": Decision("no_intervention", "goal_withdrawn"),
    "A04-superseded": Decision("no_intervention", "goal_superseded"),
    "A04-invalid": Decision("no_intervention", "goal_invalid_degraded"),
    "A05-disabled": Decision("shadow_disabled", degraded=("feature_gate_disabled",)),
    "A05-empty": Decision(
        "no_recommendation",
        transition="no_recommendation_available",
        confidence=0.0,
        reasons=(*COLD, "no_available_scenarios"),
        degraded=("no_available_scenarios", "no_recommendation_available"),
        planner_degraded=True,
    ),
    "A05-failure": Decision(
        "no_recommendation", degraded=("planner_unavailable",), planner_degraded=True
    ),
    "A05-degraded": Decision(
        "degraded",
        transition="cold_start_default",
        scenario="mascot_insight",
        confidence=0.15,
        reasons=(*COLD, "adherence_state_invalid_degraded", "mascot_fallback_allowed"),
        degraded=("adherence_state_invalid_degraded",),
        state_degraded=True,
        planner_degraded=True,
    ),
    "A06-prior-with-daily": READY,
    "A06-insufficient": STEADY,
    "A06-sufficient": STEADY,
}
ADHERENCE_PRIOR = (0, "default", True, 0.35, "v1:adherence")
MAIN_LINKS = ("contradicted_by",)
HISTORY_LINKS = ("invalidated_by",)
LOOKUPS = (
    ("absent", "T1", "claim_absent"),
    ("C2", "T2", "scope_absent"),
    ("C1", "T1", "no_epistemic_links"),
    ("C2", "T1", "present"),
)
# Synthetic observations only. N02 changes the diary entry. N04 and N05 have
# equal edible mass with distinct measurement histories.
BODIES = (
    (None, "missing"),
    ("  ", "empty"),
    ("N02: corrected diary entry", "loaded"),
    ("N04: 180 g whole, 60 g peel weighed separately", "loaded"),
    ("N05: 120 g portion weighed directly", "loaded"),
)
PAUSE = (
    "goal_status",
    "goal_active",
    "decision_status",
    "no_intervention_reason",
    "transition_state",
    "recommended_scenario",
    "plan_reasons",
    "planner_confidence",
    "planner_confidence_source",
)
# (start, next, expected ordered changes). All other fields stay equal.
TRANSITIONS = (
    ("A03-active", "A03-paused", PAUSE),
    ("A06-insufficient", "A06-sufficient", ("needs_more_data",)),
    ("A09-N04", "A09-N05", ("evidence.body_fingerprints",)),
    ("A09-N04", "A09-paused-N05", (*PAUSE, "evidence.body_fingerprints")),
    ("A10-original", "A10-new-invocation", ()),
)
ACCEPTED_LENGTHS = (1, 32)
REJECTED_LENGTHS = (0, 33)
REPLAY_ERRORS = {
    "empty": "step_count",
    "over_limit": "step_count",
    "duplicate_conflict": "step_conflict",
    "gap": "step_gap",
    "reversal": "step_order",
    "wrong_previous": "step_predecessor",
}
BINDING_MUTATIONS = (
    "subject",
    "revision",
    "step",
    "time",
    "allowed_scenarios",
    "shadow_enabled",
    "result",
    "invocation",
    "source",
    "fingerprint",
    "authority",
    "answer_change",
)
REFERENCE_STEPS = ((1, "A03-active"), (2, "A03-paused"), (3, "A04-withdrawn"))
FIRST_DIFFERENCE = (2, "no_intervention_reason")
MISSING_LAST = (3, "step", "missing_step")
EXTRA_LAST = (3, "step", "extra_step")
# END OCW REFERENCE
REFERENCE_SHA256 = "sha256:f150d6589003985407358120a1fec3d4f768020e9d76e7e6db7442f3fc803d9d"


def test_frozen_reference() -> None:
    """Pin the input labels, literal decisions and expected differences as one unit."""
    source = Path(__file__).read_bytes()
    block = source.split(b"# BEGIN OCW REFERENCE\n", 1)[1].split(b"# END OCW REFERENCE\n", 1)[0]
    assert f"sha256:{hashlib.sha256(block).hexdigest()}" == REFERENCE_SHA256


def _goal(name: str) -> CoachingGoalAuthoritySnapshotV1:
    if name == "A04-invalid":
        return CoachingGoalAuthoritySnapshotV1(data_status="invalid_degraded")
    if name in ("A02-cold", "A05-disabled"):
        return CoachingGoalAuthoritySnapshotV1()
    statuses: dict[str, CoachingGoalStatus] = {
        "A03-paused": "paused",
        "A04-withdrawn": "withdrawn",
        "A04-superseded": "superseded",
    }
    return CoachingGoalAuthoritySnapshotV1(
        status=statuses.get(name, "active"),
        source="user_confirmed",
        data_status="confirmed",
        goal_ref=f"{MARKER}:goal",
        goal_version_ref=f"{MARKER}:v1",
        superseded_by_ref=f"{MARKER}:v2" if name == "A04-superseded" else None,
    )


def _capture(
    name: str,
    monkeypatch: pytest.MonkeyPatch,
    *,
    goal: CoachingGoalAuthoritySnapshotV1 | None = None,
) -> MarkovCoachingOrchestrationResultV1:
    """Supply the state in memory and exercise the existing adapter and planner."""
    adherence = AdherenceSnapshot()
    daily = None
    if name == "A05-degraded":
        adherence = AdherenceSnapshot(source_status="invalid_degraded")
    elif name in ("A06-insufficient", "A06-sufficient"):
        adherence = AdherenceSnapshot(
            n=4,
            alpha=3.0,
            beta=3.0,
            source_status="loaded",
            confidence=0.6,
            needs_more_data=name == "A06-insufficient",
        )
    elif name == "A06-prior-with-daily":
        yesterday = STAMP.replace(day=25)
        closing = Closing(
            SUBJECT,
            yesterday.date(),
            "day_close",
            "day_closed",
            {"applied": True, "adherence_score": 1.0},
            yesterday,
        )
        daily = estimate_daily([closing], subject_id=SUBJECT, today=STAMP.date())
    state = UserCoachingStateV1(
        user_id=SUBJECT,
        assembled_at=STAMP,
        goal=_goal(name) if goal is None else goal,
        adherence=adherence,
        daily_adherence=daily,
    )
    planner = Mock(wraps=build_markov_coaching_transition_plan)
    if name == "A05-failure":
        planner.side_effect = ValueError(MARKER)
    with monkeypatch.context() as patch:
        patch.setattr(adapter, "build_user_coaching_state", Mock(return_value=state))
        patch.setattr(adapter, "build_markov_coaching_transition_plan", planner)
        result = adapter.build_markov_coaching_orchestration_result(
            user_id=SUBJECT,
            session=cast(Session, object()),
            allowed_scenarios=() if name == "A05-empty" else None,
            shadow_enabled=name != "A05-disabled",
        )
    skips_planner = name in ("A02-cold", "A03-paused", "A05-disabled") or name.startswith("A04-")
    assert planner.call_count == (0 if skips_planner else 1)
    return result


@pytest.mark.parametrize("name", tuple(DECISIONS))
def test_markov_owner(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    result = _capture(name, monkeypatch)
    plan = result.transition_plan
    trace = result.decision_trace
    assert trace.confidence == (0.0 if plan is None else plan.confidence)
    assert (
        Decision(
            trace.decision_status,
            trace.no_intervention_reason,
            trace.transition_state,
            trace.recommended_scenario,
            None if plan is None else plan.confidence,
            () if plan is None else plan.reasons,
            trace.degrade_reasons,
            trace.state_degraded,
            trace.planner_degraded,
        )
        == DECISIONS[name]
    )
    if name == "A06-prior-with-daily":
        state = result.coaching_state
        assert (
            state.adherence.n,
            state.adherence.source_status,
            state.adherence.needs_more_data,
            state.adherence.confidence,
            state.adherence.analyzer_key,
        ) == ADHERENCE_PRIOR
        assert state.daily_adherence is not None
        assert state.daily_adherence.observed_days == 1
        assert state.daily_adherence.incomplete_probability == 1 / 3


CONTEXT = "evidence:eval_run:advisory:v1:e5e0c649bcb2f8dac2ed3218"


def _projection(*, history: bool = False) -> EvidenceProjectionV1:
    fixture = Path(__file__).parents[1] / "fixtures/evidence_relation_audit_v1.jsonl"
    rows = [json.loads(line) for line in fixture.read_text(encoding="utf-8").splitlines()]
    if history:
        # The original symbolic fixture has no captured bodies. Give its link
        # a new synthetic asset and an explicit prior revision in a private copy.
        asset = create_evidence_asset_ref(
            asset_type="eval_run",
            rail="advisory",
            version="v1",
            policy_version="noos1a-v1",
            payload=SOURCE_PAYLOAD,
        )
        rows.append(
            {
                "kind": "asset",
                "use_kind": "evidence",
                "asset": {**asdict(asset), "upstream_ids": []},
            }
        )
        link = next(row for row in rows if row.get("id") == "L1")
        del link["record_fingerprint"]
        link.update(evidence_ref=asset.asset_id, source_fingerprint=asset.fingerprint)
        prior = dict(link, id="L0", time_scope="T0", relation="invalidated_by")
        prior["record_fingerprint"] = fingerprint_payload(prior)
        rows.append(prior)
        link["revision_of_ref"] = "L0"
        link["record_fingerprint"] = fingerprint_payload(link)
    return build_evidence_projection(parse_snapshot(rows))


@pytest.mark.parametrize(("claim", "period", "lookup"), LOOKUPS)
def test_A07_graph_owner(claim: str, period: str, lookup: str) -> None:
    graph = select_claim_neighborhood(
        _projection(), claim_ref=claim, context_ref=CONTEXT, time_scope=period
    )
    assert graph.lookup_state == lookup
    if lookup == "present":
        assert tuple(link.relation for link in graph.main_links) == MAIN_LINKS


SOURCE_PAYLOAD = {"fixture": "synthetic-measurement"}


def _expected_invocation(graph: ClaimNeighborhoodV1, body: str | None) -> dict[str, object]:
    """Build harness expectations without reading any candidate attachment."""
    input_hash = graph.to_dict()["input_fingerprint"]
    binding = {
        "task_packet_id": "synthetic-ocw",
        "role_context_order": 1,
        "case_id": "synthetic-case",
        "run_id": "synthetic-run",
        "message": f"{MARKER}:message",
        "answer": f"{MARKER}:answer",
        "claim_ref": graph.claim_ref,
        "context_ref": graph.context_ref,
        "time_scope": graph.time_scope,
        "input_fingerprint": input_hash,
        "result_fingerprint": graph.result_fingerprint,
    }
    synthetic_hash = fingerprint_payload(SOURCE_PAYLOAD)
    sources = [
        {
            "ref": {
                "namespace": "evidence.asset",
                "snapshot_fingerprint": input_hash,
                "local_id": entry.asset.asset_id,
            },
            "version": entry.asset.version,
            "content": body if entry.asset.fingerprint == synthetic_hash else None,
            "payload": SOURCE_PAYLOAD.copy() if entry.asset.fingerprint == synthetic_hash else None,
        }
        for entry in graph.assets
    ]
    return {"binding": binding, "sources": sources}


@pytest.mark.parametrize(("body", "status"), BODIES)
def test_A08_source_owner(body: str | None, status: str) -> None:
    graph = select_claim_neighborhood(
        _projection(history=True), claim_ref="C2", context_ref=CONTEXT, time_scope="T1"
    )
    assert tuple(link.relation for link in graph.main_links) == MAIN_LINKS
    assert tuple(link.relation for link in graph.history_links) == HISTORY_LINKS
    expected = _expected_invocation(graph, body)
    observed = {**deepcopy(expected), "authority_granted": False, "answer_change_allowed": False}
    attachment = build_ocw_evidence_attachment(
        graph, expected_invocation=expected, observed=observed
    )
    source = next(
        row
        for row in attachment["sources"]
        if row["ref"]["local_id"] == graph.main_links[0].evidence_ref
    )
    assert source["content_status"] == status
    assert source["body_sha256"] == (
        None if body is None else "sha256:" + hashlib.sha256(body.encode()).hexdigest()
    )
    assert attachment["authority_granted"] is False
    assert attachment["answer_change_allowed"] is False


class Sample(NamedTuple):
    expected: ocw.Expected
    observed: ocw.Observed
    reference: ocw.ReferenceStep


def _reference(name: str) -> dict[str, JsonValue]:
    """Literal test expectations, independent of both projection and replay."""
    decision = DECISIONS[name]
    goal = _goal(name)
    loaded = name in ("A06-insufficient", "A06-sufficient")
    source = "invalid_degraded" if name == "A05-degraded" else "loaded" if loaded else "default"
    return {
        "goal_status": goal.status,
        "goal_active": goal.status == "active",
        "goal_source": goal.source,
        "goal_data_status": goal.data_status,
        "goal_revision": 1 if goal.goal_ref else None,
        "observation_count": 4 if loaded else 0,
        "source_status": source,
        "needs_more_data": name != "A06-sufficient",
        "adherence_confidence": 0.6 if loaded else 0.35,
        "adherence_confidence_source": "v1:adherence",
        "daily_incomplete_probability": 1 / 3 if name == "A06-prior-with-daily" else None,
        "decision_status": decision.status,
        "no_intervention_reason": decision.abstention,
        "transition_state": decision.transition,
        "recommended_scenario": decision.scenario,
        "plan_reasons": decision.reasons,
        "planner_confidence": decision.confidence,
        "planner_confidence_source": (
            None if decision.confidence is None else "markov_transition_v1"
        ),
        "state_degraded": decision.state_degraded,
        "planner_degraded": decision.planner_degraded,
        "degrade_reasons": decision.degraded,
        "evidence.lookup": "no_attachment",
        "evidence.input_fingerprint": None,
        "evidence.result_fingerprint": None,
        "evidence.content_statuses": (),
        "evidence.body_fingerprints": (),
        "evidence.current_contradicted": 0,
        "evidence.current_invalidated": 0,
        "evidence.historical_contradicted": 0,
        "evidence.historical_invalidated": 0,
    }


def _sample(
    monkeypatch: pytest.MonkeyPatch,
    name: str = "A03-active",
    *,
    step: int = 1,
    changes: tuple[str, ...] = (),
    goal: CoachingGoalAuthoritySnapshotV1 | None = None,
) -> Sample:
    if goal is None:
        goal = _goal(name)
    binding = ocw.Binding(
        scope=f"{MARKER}:scope",
        step=step,
        subject=SUBJECT,
        goal_ref=goal.goal_ref,
        goal_version_ref=goal.goal_version_ref,
        assembled_at=STAMP.isoformat(),
        shadow_enabled=name != "A05-disabled",
        allowed_scenarios=() if name == "A05-empty" else None,
    )
    captured = _capture(name, monkeypatch, goal=goal)
    digest = fingerprint_payload(captured.model_dump(mode="json"))
    return Sample(
        ocw.Expected(binding, digest),
        ocw.Observed(replace(binding), step - 1 or None, captured.model_copy(deep=True)),
        ocw.ReferenceStep(step, _reference(name), changes),
    )


def _with_graph(
    sample: Sample,
    *,
    lookup: tuple[str, str, str] = LOOKUPS[-1],
    history: bool = True,
    body: tuple[str | None, str] = BODIES[0],
) -> Sample:
    claim, period, expected_lookup = lookup
    projection = _projection(history=history)
    graph = select_claim_neighborhood(
        projection, claim_ref=claim, context_ref=CONTEXT, time_scope=period
    )
    text, status = body
    expected = _expected_invocation(graph, text)
    cast(dict[str, object], expected["binding"])["run_id"] = f"run-{sample.reference.step}"
    observed = {**deepcopy(expected), "authority_granted": False, "answer_change_allowed": False}
    selected = tuple(history and asset.use_kind == "evidence" for asset in graph.assets)
    digest = (
        None
        if not text or not text.strip()
        else "sha256:" + hashlib.sha256(text.encode()).hexdigest()
    )
    values: dict[str, JsonValue] = {
        **sample.reference.values,
        "evidence.lookup": expected_lookup,
        "evidence.input_fingerprint": projection.snapshot.input_fingerprint,
        "evidence.result_fingerprint": graph.result_fingerprint,
        "evidence.content_statuses": tuple(status if use else "missing" for use in selected),
        "evidence.body_fingerprints": tuple(digest if use else None for use in selected),
        "evidence.current_contradicted": int(expected_lookup == "present"),
        "evidence.historical_invalidated": int(history),
    }
    return Sample(
        replace(sample.expected, invocation=expected),
        replace(sample.observed, projection=projection, evidence=observed),
        replace(sample.reference, values=values),
    )


def _run(
    *samples: Sample, baseline: tuple[ocw.ReferenceStep, ...] | None = None
) -> ocw.ReplayReport:
    report = ocw.replay_fitchef(
        enabled=True,
        expected=tuple(sample.expected for sample in samples),
        observed=tuple(sample.observed for sample in samples),
        reference=baseline if baseline is not None else tuple(s.reference for s in samples),
    )
    assert report is not None
    return report


def _clean(*samples: Sample) -> ocw.ReplayReport:
    report = _run(*samples)
    data = json.loads(report.encoded)
    assert data["differences"] == [] and data["first_difference"] is None
    assert data["authority_granted"] is False and data["answer_change_allowed"] is False
    assert len(data["steps"]) == len(samples)
    assert MARKER.encode() not in report.encoded and str(SUBJECT).encode() not in report.encoded
    return report


def test_A01_disabled_reads_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    sample = _sample(monkeypatch)
    before = deepcopy(sample)
    graph = Mock(side_effect=AssertionError)
    monkeypatch.setattr(ocw, "select_claim_neighborhood", graph)
    assert (
        ocw.replay_fitchef(
            expected=(sample.expected,), observed=(sample.observed,), reference=(sample.reference,)
        )
        is None
    )
    assert sample == before

    class Unreadable:
        def __getattribute__(self, name: str) -> object:
            raise AssertionError(name)

    sentinel = Unreadable()

    def call(flag: object) -> ocw.ReplayReport | None:
        return ocw.replay_fitchef(
            enabled=cast(bool, flag),
            expected=cast(tuple[ocw.Expected, ...], sentinel),
            observed=cast(tuple[ocw.Observed, ...], sentinel),
            reference=cast(tuple[ocw.ReferenceStep, ...], sentinel),
        )

    assert (call(False), graph.call_count) == DISABLED
    for flag in (1, 0):
        with pytest.raises(ValueError, match="^enabled_type$"):
            call(flag)
    graph.assert_not_called()


@pytest.mark.parametrize("name", tuple(DECISIONS))
def test_replay_decisions(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    sample = _sample(monkeypatch, name)
    before = deepcopy(sample)
    state = _clean(sample).transitions[0].state
    assert sample == before
    assert "goal_confidence" not in state.projection()
    if name == "A06-prior-with-daily":
        assert state.daily_incomplete_probability == 1 / 3
        assert state.observation_count == 0


@pytest.mark.parametrize("retired", ("withdrawn", "superseded"))
@pytest.mark.parametrize("next_case", ("A03-active", "A05-empty"))
def test_A04_goal_replacement(
    retired: str, next_case: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = _sample(monkeypatch)
    middle = _sample(monkeypatch, f"A04-{retired}", step=2, changes=PAUSE)
    successor = CoachingGoalAuthoritySnapshotV1(
        status="active",
        source="user_confirmed",
        data_status="confirmed",
        goal_ref=f"{MARKER}:goal",
        goal_version_ref=f"{MARKER}:v2",
        supersedes_ref=f"{MARKER}:v1" if retired == "superseded" else None,
    )
    # When no scenarios are allowed the recommendation stays null across steps 2 and 3.
    changes: tuple[str, ...] = (*PAUSE[:2], "goal_revision", *PAUSE[2:])
    if next_case == "A05-empty":
        changes = (
            *PAUSE[:2],
            "goal_revision",
            *PAUSE[2:5],
            *PAUSE[6:],
            "planner_degraded",
            "degrade_reasons",
        )
    last = _sample(monkeypatch, next_case, step=3, changes=changes, goal=successor)
    values: dict[str, JsonValue] = {**last.reference.values, "goal_revision": 2}
    last = last._replace(reference=replace(last.reference, values=values))
    report = _clean(first, middle, last)
    assert [event.state.goal_revision for event in report.transitions] == [1, 1, 2]
    assert middle.observed.result.transition_plan is None
    assert report.transitions[1].state.no_intervention_reason == f"goal_{retired}"
    assert report.transitions[2].state.recommended_scenario == DECISIONS[next_case].scenario


@pytest.mark.parametrize("lookup", LOOKUPS, ids=[item[2] for item in LOOKUPS])
def test_A07_replay_lookup(lookup: tuple[str, str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    _clean(_with_graph(_sample(monkeypatch), lookup=lookup, history=False))


@pytest.mark.parametrize("body", BODIES)
def test_A08_replay_source(body: tuple[str | None, str], monkeypatch: pytest.MonkeyPatch) -> None:
    sample = _with_graph(_sample(monkeypatch), body=body)
    before = deepcopy(sample)
    report = _clean(sample)
    assert sample == before
    assert report.transitions[0].state.evidence.current_contradicted == 1
    assert report.transitions[0].state.evidence.historical_invalidated == 1
    if body[0] and body[0].strip():
        assert body[0].encode() not in report.encoded


@pytest.mark.parametrize(("start", "end", "changes"), TRANSITIONS)
def test_ordered_changes(
    start: str, end: str, changes: tuple[str, ...], monkeypatch: pytest.MonkeyPatch
) -> None:
    def observation(label: str, step: int) -> Sample:
        if label in DECISIONS:
            name = label
        else:
            name = "A03-paused" if label == "A09-paused-N05" else "A03-active"
        sample = _sample(monkeypatch, name, step=step, changes=changes if step == 2 else ())
        if label in DECISIONS:
            return sample
        return _with_graph(sample, body=BODIES[-1] if label.endswith("N05") else BODIES[-2])

    a, b = observation(start, 1), observation(end, 2)
    report = _clean(a, b)
    assert _run(a, b).encoded == report.encoded
    first, second = report.transitions
    assert second.changed_fields == changes
    assert second.previous_snapshot_id == first.snapshot_id
    if not changes:
        assert first.snapshot_id == second.snapshot_id
        assert first.event_key != second.event_key
        assert first.invocation_fingerprint != second.invocation_fingerprint
    if changes == ("evidence.body_fingerprints",):
        assert a.observed.result.transition_plan == b.observed.result.transition_plan


def test_A10_raw_bounds_and_duplicates(monkeypatch: pytest.MonkeyPatch) -> None:
    one = _with_graph(_sample(monkeypatch))
    baseline = (one.reference,)
    assert _run(one, one, baseline=baseline).encoded == _run(one).encoded
    for length in ACCEPTED_LENGTHS:
        _clean(*(_sample(monkeypatch, step=i + 1) for i in range(length)))
    for length in REJECTED_LENGTHS:
        with pytest.raises(ValueError, match="^step_count$"):
            _run(*((one,) * length), baseline=baseline)
    second = _sample(monkeypatch, step=2)
    other = deepcopy(one)
    assert other.expected.invocation is not None and other.observed.evidence is not None
    for material in (other.expected.invocation, other.observed.evidence):
        cast(dict[str, object], material["binding"])["run_id"] = "other-run"
    for case, rows in (
        ("duplicate_conflict", (one, other)),
        ("gap", (second,)),
        ("reversal", (one, second, one)),
        ("wrong_previous", (one._replace(observed=replace(one.observed, previous_step=0)),)),
    ):
        with pytest.raises(ValueError) as error:
            _run(*rows, baseline=baseline)
        assert error.value.args == (REPLAY_ERRORS[case],)


def _reject(sample: Sample, code: str = "observation_invalid") -> None:
    with pytest.raises(ValueError) as error:
        _run(sample)
    assert error.value.args == (code,)
    assert error.value.__context__ is None


@pytest.mark.parametrize(
    "target",
    ("snapshot", "asset_entry", "asset", "link", "unselected_assertion", "assessment"),
)
def test_A11_reject_original_graph_extras(target: str, monkeypatch: pytest.MonkeyPatch) -> None:
    case = _with_graph(_sample(monkeypatch))
    _clean(case)
    altered = deepcopy(case)
    projection = altered.observed.projection
    assert projection is not None
    snapshot = projection.snapshot
    records = {
        "snapshot": snapshot,
        "asset_entry": snapshot.assets[0],
        "asset": snapshot.assets[0].asset,
        "link": snapshot.links[0],
        "unselected_assertion": next(a for a in snapshot.assertions if a.claim_ref == "C1"),
        "assessment": projection.assessments[0],
    }
    object.__setattr__(records[target], MARKER, 0)
    _reject(altered)
    with pytest.raises(ValueError) as error:
        _run(case, altered, baseline=(case.reference,))
    assert error.value.args == ("observation_invalid",)
    assert error.value.__context__ is None


@pytest.mark.parametrize("flag", ("authority_granted", "answer_change_allowed"))
@pytest.mark.parametrize("alias", (False, True), ids=("missing", "aliased"))
def test_A11_graph_default_fields(flag: str, alias: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    class Alias(str):
        pass

    case = _with_graph(_sample(monkeypatch))
    _clean(case)
    projection = case.observed.projection
    assert projection is not None
    assessment = projection.assessments[0]
    original = vars(assessment).pop(flag)
    if alias:
        vars(assessment)[Alias(flag)] = original
    assert getattr(assessment, flag) is False
    _reject(case)


class _UnimplementedZone(tzinfo):
    def dst(self, dt: datetime | None) -> timedelta | None:
        return None

    def tzname(self, dt: datetime | None) -> str | None:
        return None

    def utcoffset(self, dt: datetime | None) -> timedelta | None:
        raise NotImplementedError


class _BrokenZone(_UnimplementedZone):
    def utcoffset(self, dt: datetime | None) -> timedelta:
        raise RuntimeError(MARKER)


class _MissingOffset(_UnimplementedZone):
    def utcoffset(self, dt: datetime | None) -> None:
        return None


@pytest.mark.parametrize("field", ("assembled_at", "last_day_closed_at"))
@pytest.mark.parametrize(
    "zone",
    (_UnimplementedZone(), _BrokenZone(), _MissingOffset()),
    ids=("base", "marker", "missing"),
)
def test_A11_reject_invalid_timezone(
    field: str, zone: tzinfo, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _sample(monkeypatch)
    _clean(case)
    state = case.observed.result.coaching_state
    target = state if field == "assembled_at" else state.recent_behavior
    object.__setattr__(target, field, STAMP.replace(tzinfo=zone))
    _reject(case)


@pytest.mark.parametrize("mutation", BINDING_MUTATIONS)
def test_A11_independent_bindings(mutation: str, monkeypatch: pytest.MonkeyPatch) -> None:
    case = _with_graph(_sample(monkeypatch), body=BODIES[-1])
    _clean(case)
    row = case.observed
    state = row.result.coaching_state
    evidence = row.evidence
    assert evidence is not None
    binding = cast(dict[str, object], evidence["binding"])
    if mutation == "subject":
        state = state.model_copy(update={"user_id": SUBJECT + 1})
    elif mutation == "revision":
        goal = state.goal.model_copy(update={"goal_version_ref": "other"})
        state = state.model_copy(update={"goal": goal})
    elif mutation == "time":
        state = state.model_copy(update={"assembled_at": STAMP.replace(hour=8)})
    elif mutation == "step":
        row = replace(row, binding=replace(row.binding, step=2))
    elif mutation == "allowed_scenarios":
        row = replace(row, binding=replace(row.binding, allowed_scenarios=()))
    elif mutation == "shadow_enabled":
        row = replace(row, binding=replace(row.binding, shadow_enabled=False))
    elif mutation == "result":
        # A genuine, internally consistent result under a different allowed set.
        row = replace(row, result=_capture("A05-empty", monkeypatch))
    elif mutation == "invocation":
        binding["run_id"] = MARKER
    elif mutation == "source":
        sources = cast(list[dict[str, object]], evidence["sources"])
        next(item for item in sources if item["content"])["content"] = MARKER
    elif mutation == "fingerprint":
        binding["result_fingerprint"] = fingerprint_payload(MARKER)
    elif mutation == "authority":
        evidence["authority_granted"] = 0
    else:
        assert mutation == "answer_change"
        evidence["answer_change_allowed"] = 0
    result = row.result.model_copy(update={"coaching_state": state})
    _reject(case._replace(observed=replace(row, result=result)))


@pytest.mark.parametrize(
    ("field", "value"),
    (
        ("confidence", float("nan")),
        ("risk_slip", float("inf")),
        ("alpha", float("-inf")),
        ("confidence", 1.1),
        ("confidence", -0.01),
        ("confidence", "0.35"),
        ("confidence", True),
        ("needs_more_data", 1),
        ("n", False),
        (MARKER, "unexpected"),
    ),
)
def test_A11_native_admission(field: str, value: object, monkeypatch: pytest.MonkeyPatch) -> None:
    case = _sample(monkeypatch)
    _clean(case)
    state = case.observed.result.coaching_state
    object.__setattr__(state.adherence, field, value)
    _reject(case)


@pytest.mark.parametrize(
    ("name", "target", "field", "value"),
    (
        ("A03-active", "transition_plan", "confidence", 0.5),
        ("A03-active", "transition_plan", "recommended_scenario", "slip_support"),
        ("A03-active", "prompt_safe_context", "safety_labels", ()),
        ("A03-active", "decision_trace", "trace_version", "other"),
        ("A03-active", "decision_trace", "degrade_reasons", []),
        ("A03-active", "coaching_state", "coaching_urgency", 1.0),
        ("A03-active", "coaching_state", "coaching_urgency", object()),
        ("A05-disabled", "decision_trace", "recommended_scenario", "mascot_insight"),
        ("A05-failure", "decision_trace", "confidence", 0.5),
        ("A05-failure", "decision_trace", "degrade_reasons", ("planner_unavailable",) * 2),
    ),
)
def test_A11_no_silent_repair(
    name: str, target: str, field: str, value: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _sample(monkeypatch, name)
    _clean(case)
    object.__setattr__(getattr(case.observed.result, target), field, value)
    _reject(case)


def test_A11_daily_shape_and_extra_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    case = _sample(monkeypatch, "A06-prior-with-daily")
    _clean(case)
    daily = case.observed.result.coaching_state.daily_adherence
    assert daily is not None and daily.complete_shape == 2.0
    object.__setattr__(daily, "incomplete_probability", 1.1)
    _reject(case)
    object.__setattr__(daily, "incomplete_probability", 1 / 3)
    object.__setattr__(daily, MARKER, 0)
    _reject(case)


def test_A11_daily_adherence_rejects_aliased_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    class Alias(str):
        pass

    case = _sample(monkeypatch, "A06-prior-with-daily")
    _clean(case)
    daily = case.observed.result.coaching_state.daily_adherence
    assert daily is not None
    original = vars(daily).pop("status")
    vars(daily)[Alias("status")] = original
    _reject(case)


def test_A11_capture_covers_unprojected_data(monkeypatch: pytest.MonkeyPatch) -> None:
    case = _sample(monkeypatch)
    _clean(case)
    result = case.observed.result
    object.__setattr__(result.coaching_state.recent_behavior, "event_scan_limit", 99)
    _reject(case)
    digest = fingerprint_payload(result.model_dump(mode="json"))
    control = replace(case.expected, result_fingerprint=digest)
    other = case._replace(expected=control)
    _clean(other)
    with pytest.raises(ValueError, match="^step_conflict$"):
        _run(_sample(monkeypatch), other, baseline=(case.reference,))


def test_A11_missing_unexpected_and_malformed_evidence(monkeypatch: pytest.MonkeyPatch) -> None:
    plain = _sample(monkeypatch)
    case = _with_graph(plain)
    _clean(case)
    _reject(case._replace(observed=plain.observed))
    _reject(plain._replace(observed=case.observed))
    _reject(case._replace(expected=replace(case.expected, invocation={})), "expected_binding")
    _reject(case._replace(observed=replace(case.observed, evidence={MARKER: True})))
    projection = case.observed.projection
    assert projection is not None
    altered = replace(projection, projection_fingerprint=fingerprint_payload("other"))
    _reject(case._replace(observed=replace(case.observed, projection=altered)))


def test_A11_whole_attachment_wire_boundary(monkeypatch: pytest.MonkeyPatch) -> None:
    original = _sample(monkeypatch)
    seed = _with_graph(original, body=("x", "loaded"))
    projection = seed.observed.projection
    assert projection is not None
    graph = select_claim_neighborhood(
        projection, claim_ref="C2", context_ref=CONTEXT, time_scope="T1"
    )
    attachment = build_ocw_evidence_attachment(
        graph, expected_invocation=seed.expected.invocation, observed=seed.observed.evidence
    )
    # Body hashes and all other encoded fields have a fixed width for loaded ASCII.
    length = 1 + 65_536 - validate_ocw_wire_size(attachment, pretty=False)
    exact = _with_graph(original, body=("x" * length, "loaded"))
    complete = build_ocw_evidence_attachment(
        graph, expected_invocation=exact.expected.invocation, observed=exact.observed.evidence
    )
    assert validate_ocw_wire_size(complete, pretty=False) == 65_536
    _clean(exact)
    _reject(_with_graph(original, body=("x" * (length + 1), "loaded")))


def test_A12_reference_comparison(monkeypatch: pytest.MonkeyPatch) -> None:
    samples = tuple(
        _sample(monkeypatch, name, step=step, changes=changes)
        for (step, name), changes in zip(
            REFERENCE_STEPS, ((), PAUSE, ("goal_status", "no_intervention_reason")), strict=True
        )
    )
    report = _clean(*samples)
    a, b, c = (sample.reference for sample in samples)
    assert _run(*samples, baseline=(c, b, a)).encoded == report.encoded
    wrong = replace(b, values={**b.values, "no_intervention_reason": MARKER})
    also_wrong = replace(c, changed_fields=())
    encoded = _run(*samples, baseline=(also_wrong, wrong, a)).encoded
    assert MARKER.encode() not in encoded
    data = json.loads(encoded)
    first = data["first_difference"]
    assert (first["step"], first["field"]) == FIRST_DIFFERENCE
    assert data["differences"] == [
        {"step": 2, "field": "no_intervention_reason", "code": "different_value"},
        {"step": 3, "field": "changed_fields", "code": "different_value"},
    ]
    assert len(data["steps"]) == 3
    missing = _run(*samples[:2], baseline=(a, b, c))
    extra = _run(*samples, baseline=(a, b))
    for result, expected in ((missing, MISSING_LAST), (extra, EXTRA_LAST)):
        first = json.loads(result.encoded)["first_difference"]
        assert (first["step"], first["field"], first["code"]) == expected


def test_A12_report_excludes_open_text(monkeypatch: pytest.MonkeyPatch) -> None:
    case = _with_graph(_sample(monkeypatch), body=(MARKER, "loaded"))
    state = case.observed.result.coaching_state
    profile = state.profile.model_copy(update={"degrade_reasons": (MARKER,)})
    updated = UserCoachingStateV1.model_validate({**state.model_dump(), "profile": profile})
    result = case.observed.result.model_copy(update={"coaching_state": updated})
    digest = fingerprint_payload(result.model_dump(mode="json"))
    modified = case._replace(
        expected=replace(case.expected, result_fingerprint=digest),
        observed=replace(case.observed, result=result),
    )
    report = _clean(modified)
    assert MARKER not in repr(report.transitions)
    reference = replace(case.reference, values={**case.reference.values, MARKER: "unknown"})
    _reject(modified._replace(reference=reference), "reference_invalid")
    for invalid in ((), (case.reference, case.reference)):
        with pytest.raises(ValueError, match="^reference_invalid$"):
            _run(modified, baseline=invalid)


@pytest.mark.parametrize(
    ("field", "bad"),
    (
        ("plan_reasons", []),
        ("degrade_reasons", (None,)),
        ("evidence.body_fingerprints", ((MARKER,),)),
        ("evidence.content_statuses", (object(),)),
        ("goal_status", object()),
        ("goal_source", {MARKER: {"nested": True}}),
        ("goal_revision", True),
        ("goal_active", 0),
        ("planner_confidence", float("inf")),
        pytest.param("planner_confidence", 1.1, id="A11-planner-above-one"),
        pytest.param("adherence_confidence", -0.01, id="A11-adherence-below-zero"),
        pytest.param("daily_incomplete_probability", 2.0, id="A11-daily-above-one"),
        pytest.param("observation_count", -1, id="A11-negative-observations"),
        pytest.param("evidence.current_invalidated", -1, id="A11-negative-current-count"),
        pytest.param("evidence.historical_contradicted", -1, id="A11-negative-history-count"),
        pytest.param("goal_revision", 0, id="A11-zero-revision"),
        pytest.param("goal_revision", -1, id="A11-negative-revision"),
        ("source_status", STAMP),
    ),
)
def test_A12_reference_shape_before_alignment(
    field: str, bad: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = _sample(monkeypatch, "A02-cold")
    _clean(first)
    baseline = first.reference
    values: dict[str, JsonValue] = {**baseline.values, field: cast(JsonValue, bad)}
    invalid = replace(baseline, values=values)
    _reject(first._replace(reference=invalid), "reference_invalid")
    # The second step is absent from the observation. Its input must still be admitted.
    with pytest.raises(ValueError) as error:
        _run(first, baseline=(baseline, replace(invalid, step=2)))
    assert error.value.args == ("reference_invalid",)
    assert error.value.__context__ is None


def test_A11_signed_zero_matches_the_empty_plan(monkeypatch: pytest.MonkeyPatch) -> None:
    case = _sample(monkeypatch, "A05-empty")
    positive = _clean(case)
    values: dict[str, JsonValue] = {**case.reference.values, "planner_confidence": -0.0}
    negative = _clean(case._replace(reference=replace(case.reference, values=values)))
    assert positive.encoded == negative.encoded


def test_A12_valid_scalar_mismatch_is_a_difference(monkeypatch: pytest.MonkeyPatch) -> None:
    case = _sample(monkeypatch, "A02-cold")
    values: dict[str, JsonValue] = {**case.reference.values, "observation_count": 1}
    baseline = (replace(case.reference, values=values),)
    data = json.loads(_run(case, baseline=baseline).encoded)
    assert data["differences"] == [
        {"step": 1, "field": "observation_count", "code": "different_value"}
    ]


def test_A11_malformed_inputs_expose_only_codes(monkeypatch: pytest.MonkeyPatch) -> None:
    case = _sample(monkeypatch)
    _clean(case)
    row, binding = case.observed, case.expected.binding
    for bad in (
        replace(binding, step=True),
        replace(binding, step=cast(int, MARKER)),
        replace(binding, subject=True),
        replace(binding, allowed_scenarios=cast(tuple[FitChefCoachingScenario, ...], (MARKER,))),
    ):
        _reject(case._replace(observed=replace(row, binding=bad)))
    _reject(case._replace(observed=replace(row, previous_step=cast(int, MARKER))), "step_type")
    _reject(case._replace(observed=cast(ocw.Observed, MARKER)))
    invalid_result = cast(MarkovCoachingOrchestrationResultV1, {})
    _reject(case._replace(observed=replace(row, result=invalid_result)))
    _reject(case._replace(expected=cast(ocw.Expected, MARKER)), "expected_binding")
    for bad_reference in (
        replace(case.reference, step=True),
        replace(case.reference, changed_fields=(MARKER,)),
        replace(case.reference, values={}),
        replace(case.reference, values={**case.reference.values, "source_status": float("nan")}),
    ):
        _reject(case._replace(reference=bad_reference), "reference_invalid")


def test_A11_one_scope_and_one_control_per_observation(monkeypatch: pytest.MonkeyPatch) -> None:
    one = _sample(monkeypatch)
    two = _sample(monkeypatch, step=2)
    _clean(one, two)
    for binding in (
        replace(two.expected.binding, subject=SUBJECT + 1),
        replace(two.expected.binding, scope="other"),
    ):
        other = replace(two.expected, binding=binding)
        with pytest.raises(ValueError, match="^expected_binding$"):
            _run(one, two._replace(expected=other))
    for expected in ((), (one.expected, two.expected)):
        with pytest.raises(ValueError, match="^expected_binding$"):
            ocw.replay_fitchef(
                enabled=True,
                expected=expected,
                observed=(one.observed,),
                reference=(one.reference,),
            )
