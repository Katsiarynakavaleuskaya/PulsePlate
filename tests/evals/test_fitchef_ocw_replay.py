"""Synthetic FitChef replay controls frozen before OCW-1B implementation."""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple, cast
from unittest.mock import Mock

import pytest
from sqlalchemy.orm import Session

from app.schemas.user_coaching_state import (
    AdherenceSnapshot,
    CoachingGoalAuthoritySnapshotV1,
    CoachingGoalStatus,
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
from core.evidence.fingerprints import fingerprint_payload
from core.evidence.relations import parse_snapshot
from scripts.orchestration.qoder_dispatch_bridge import build_ocw_evidence_attachment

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


def _capture(name: str, monkeypatch: pytest.MonkeyPatch) -> MarkovCoachingOrchestrationResultV1:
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
        goal=_goal(name),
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
