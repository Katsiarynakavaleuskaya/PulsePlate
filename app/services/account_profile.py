"""Account transactions and deterministic profile transitions.

The account transaction supplies locked rows, clock, opaque references, and current notice.
It must authenticate, check for a prior operation receipt, then persist a new transition and
its receipt atomically. A preview never constitutes a grant or a FitChef authority snapshot.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
import json
from typing import TYPE_CHECKING
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session

from app.schemas.account_profile import (
    ConfirmRequest,
    GoalVersion,
    NutritionProfile,
    PlanningPermission,
    ProfileConfirmation,
    ProfilePreview,
    ProfileRead,
    ProfileState,
    PreviewRequest,
    RestrictRequest,
    profile_day,
)
from app.schemas.user_coaching_state import (
    AccountPlanningContext,
    AccountPlanningGoal,
    CoachingGoalAuthoritySnapshotV1,
    PlanningUnavailable,
)
from app.security import account_session as sessions
from app.utils.feature_flags import is_explicit_truthy_env_var

if TYPE_CHECKING:
    from core.models import AccountProfileGoal

NOTICE_VERSION = "planning-v1"
PREVIEW_SECONDS = 300
RECEIPT_SECONDS = 7 * 86400
MAX_OWNER_RECEIPTS = 1000
# Reserve the last three exact JavaScript integers for pause, revoke and withdraw.
MAX_CONFIRM_REVISION = (2**53 - 1) - 3


class ProfileConflict(ValueError):
    """The caller must reload the current snapshot before retrying the change."""


def _check_action(
    action: PreviewRequest | ProfilePreview,
    state: ProfileState | None,
    profile: NutritionProfile,
    notice_version: str,
    today: date,
) -> None:
    if action.base_revision >= MAX_CONFIRM_REVISION:
        raise sessions.AccountUnavailable
    if action.new_goal is not None:
        if action.new_goal.ends_before <= today:
            if isinstance(action, ProfilePreview):
                raise ProfileConflict("reviewed goal expired")
            raise ValueError("expired goal")
        return
    if not (action.resume or action.grant):
        return
    if state is None or state.coaching is None or state.coaching.status == "withdrawn":
        raise ProfileConflict("no current goal")
    current = state.coaching
    if action.resume and current.status != "paused":
        raise ProfileConflict("goal is not paused")
    if today >= current.goal.ends_before or (action.resume and today < current.goal.starts_on):
        raise ProfileConflict("goal outside permitted period")
    if action.resume:
        if state.profile.goal != profile.goal:
            raise ProfileConflict("review nutrition change before resuming")
        if not action.grant and (
            current.permission is None or current.permission.notice_version != notice_version
        ):
            raise ProfileConflict("current permission required")


def prepare_profile(
    state: ProfileState | None,
    request: PreviewRequest,
    *,
    now: datetime,
    expires_at: datetime,
    preview_ref: str,
    notice_version: str,
) -> ProfilePreview:
    """Merge explicit fields and validate the complete proposed nutrition profile."""
    today = profile_day(now)
    if expires_at.utcoffset() is None or expires_at <= now:
        raise ValueError("invalid preview expiry")
    if request.base_revision != (state.revision if state else 0):
        raise ProfileConflict("stale revision")
    values = state.profile.model_dump() if state else {}
    if request.profile:
        values.update(request.profile.model_dump(exclude_unset=True))
    profile = NutritionProfile.model_validate(values)
    if profile.age_observed_on > today:
        raise ValueError("future age observation")
    current = state.coaching if state else None
    _check_action(request, state, profile, notice_version, today)
    return ProfilePreview(
        preview_ref=preview_ref,
        expires_at=expires_at,
        base_revision=request.base_revision,
        prior_goal_version=current.version_ref if current else None,
        profile=profile,
        new_goal=request.new_goal,
        resume=request.resume,
        grant=request.grant,
        notice_version=notice_version,
    )


def confirm_profile(
    state: ProfileState | None,
    request: ConfirmRequest,
    *,
    preview: ProfilePreview | None,
    now: datetime,
    notice_version: str,
    new_goal_ref: str | None = None,
    new_permission_ref: str | None = None,
) -> ProfileState:
    """Compute a first application after the transaction has ruled out a replay."""
    today = profile_day(now)
    if preview is None or preview.preview_ref != request.preview_ref or now >= preview.expires_at:
        raise ProfileConflict("preview unavailable")
    current = state.coaching if state else None
    if (
        preview.base_revision != (state.revision if state else 0)
        or preview.prior_goal_version != (current.version_ref if current else None)
        or preview.notice_version != notice_version
    ):
        raise ProfileConflict("stale preview")
    _check_action(preview, state, preview.profile, notice_version, today)
    prior_permission = current.permission if current is not None else None
    if preview.new_goal is not None:
        if new_goal_ref is None or new_goal_ref == preview.prior_goal_version:
            raise ValueError("fresh goal version required")
        current = GoalVersion(version_ref=new_goal_ref, goal=preview.new_goal, status="active")
    if current is not None:
        permission = current.permission
        if preview.grant:
            if new_permission_ref is None or (
                prior_permission and new_permission_ref == prior_permission.permission_ref
            ):
                raise ValueError("fresh permission version required")
            permission = PlanningPermission(
                permission_ref=new_permission_ref,
                notice_version=notice_version,
                purpose=preview.grant,
            )
        status = current.status
        if preview.resume:
            status = "active"
        elif state and state.profile.goal != preview.profile.goal and not preview.new_goal:
            # A previous coaching decision cannot silently follow a new nutrition goal.
            if status == "active":
                status = "paused"
        current = GoalVersion(
            version_ref=current.version_ref, goal=current.goal, status=status, permission=permission
        )
    return ProfileState(
        revision=preview.base_revision + 1, profile=preview.profile, coaching=current
    )


def restrict_profile(state: ProfileState, request: RestrictRequest) -> ProfileState:
    """Allow a no-op retry, but never change a newer decision from a stale screen."""
    current = state.coaching
    if current is None or current.version_ref != request.goal_version_ref:
        raise ProfileConflict("goal unavailable")
    status, permission = current.status, current.permission
    if request.action == "withdraw":
        status, permission = "withdrawn", None
    elif request.action == "pause":
        if status == "active":
            status = "paused"
    elif permission:
        if request.permission_ref != permission.permission_ref:
            raise ProfileConflict("permission unavailable")
        permission = None
    if status == current.status and permission == current.permission:
        return state
    if request.base_revision != state.revision:
        raise ProfileConflict("stale restriction")
    return ProfileState(
        revision=state.revision + 1,
        profile=state.profile,
        coaching=GoalVersion(
            version_ref=current.version_ref, goal=current.goal, status=status, permission=permission
        ),
    )


def _writes_enabled() -> bool:
    return is_explicit_truthy_env_var("FEATURE_ACCOUNT_PROFILE") is True


def _set_owner(session: Session, owner: str) -> None:
    """Require the dedicated policy on every resolved table under a non-owner role."""
    if session.get_bind().dialect.name != "postgresql":
        return  # SEC-AUTH only admits SQLite outside production.

    from core.models import PROFILE_TABLES

    tables = [table.name for table in PROFILE_TABLES]
    protected = session.scalar(
        text("""
            SELECT count(*) FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_roles r ON r.rolname = current_user
            JOIN pg_policy p ON p.polrelid = c.oid
            WHERE n.nspname = 'public' AND c.relname::text = ANY(:tables)
              AND pg_table_is_visible(c.oid) AND c.relkind = 'r'
              AND c.relowner <> r.oid AND NOT r.rolsuper AND NOT r.rolbypassrls
              AND c.relforcerowsecurity AND row_security_active(c.oid)
              AND p.polname = 'profile_owner' AND p.polcmd = '*'
              AND p.polpermissive AND p.polroles = ARRAY[0::oid]
              AND pg_get_expr(p.polqual, c.oid) = :predicate
              AND pg_get_expr(p.polwithcheck, c.oid) = :predicate
              AND NOT EXISTS (
                  SELECT 1 FROM pg_policy other
                  WHERE other.polrelid = c.oid AND other.oid <> p.oid
              )
            """),
        {
            "tables": tables,
            "predicate": "((account_ref)::text = "
            "NULLIF(current_setting('app.current_account_ref'::text, true), ''::text))",
        },
    )
    if protected != len(tables):
        raise sessions.AccountUnavailable
    session.execute(
        text("SELECT set_config('app.current_account_ref', :owner, true)"), {"owner": owner}
    )


def _profile_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


@contextmanager
def _profile_transaction(token: str) -> Iterator[tuple[Session, str, datetime]]:
    from core.models import AccountProfilePreview, AccountProfileReceipt

    with sessions.authenticated_transaction(token) as (session, principal):
        owner = principal.account_ref
        _set_owner(session, owner)
        now = _profile_now()
        session.execute(
            delete(AccountProfilePreview).where(
                AccountProfilePreview.account_ref == owner,
                AccountProfilePreview.expires_at <= int(now.timestamp()),
            )
        )
        # The original proposal was consumed when the receipt was created.
        # Expiring a receipt can never make its proposal usable again.
        session.execute(
            delete(AccountProfileReceipt).where(
                AccountProfileReceipt.account_ref == owner,
                AccountProfileReceipt.confirmed_at <= int(now.timestamp()) - RECEIPT_SECONDS,
            )
        )
        yield session, owner, now


def _load(session: Session, owner: str) -> tuple[ProfileState | None, AccountProfileGoal | None]:
    from core.models import AccountProfile, AccountProfileGoal

    profile = session.get(AccountProfile, owner)
    goal = session.scalars(
        select(AccountProfileGoal).where(
            AccountProfileGoal.account_ref == owner, AccountProfileGoal.superseded_by.is_(None)
        )
    ).one_or_none()
    if profile is None:
        if goal is not None:
            raise sessions.AccountUnavailable
        return None, None

    try:
        coaching = None
        if goal is not None:
            permission = None
            if goal.permission_ref is not None:
                if goal.permission_notice is None:
                    raise sessions.AccountUnavailable
                permission = PlanningPermission(
                    permission_ref=goal.permission_ref,
                    notice_version=goal.permission_notice,
                    purpose="planning_prompts",
                )
            coaching = GoalVersion.model_validate(
                {
                    "version_ref": goal.version_ref,
                    "goal": {
                        "code": goal.code,
                        "starts_on": goal.starts_on,
                        "ends_before": goal.ends_before,
                    },
                    "status": goal.status,
                    "permission": permission,
                }
            )
        return (
            ProfileState(
                revision=profile.revision,
                profile=NutritionProfile.model_validate(profile, from_attributes=True),
                coaching=coaching,
            ),
            goal,
        )
    except ValidationError:
        raise sessions.AccountUnavailable from None


def _store(
    session: Session,
    owner: str,
    state: ProfileState,
    previous: AccountProfileGoal | None,
    timestamp: int,
) -> None:
    from core.models import AccountProfile, AccountProfileGoal

    row = session.get(AccountProfile, owner)
    if row is None:
        row = AccountProfile(account_ref=owner)
        session.add(row)
    row.revision = state.revision
    row.updated_at = timestamp
    for key, value in state.profile.model_dump().items():
        setattr(row, key, value)
    current = state.coaching
    if current is None:
        return
    if previous is None or previous.version_ref != current.version_ref:
        if previous:
            previous.superseded_by = current.version_ref
            if previous.status != "withdrawn":
                previous.status = "superseded"
                previous.restricted_at = timestamp
            previous.permission_ref = previous.permission_notice = None
            session.flush()  # Release the partial unique index before inserting its successor.
        goal = AccountProfileGoal(
            account_ref=owner,
            version_ref=current.version_ref,
            goal_ref=previous.goal_ref if previous else uuid4().hex,
            supersedes=previous.version_ref if previous else None,
            confirmed_at=timestamp,
            **current.goal.model_dump(),
        )
        session.add(goal)
    else:
        goal = previous
        if (goal.status != current.status and current.status != "active") or (
            goal.permission_ref and not current.permission
        ):
            goal.restricted_at = timestamp
    goal.status = current.status
    if current.permission:
        if goal.permission_ref != current.permission.permission_ref:
            goal.granted_at = timestamp
        goal.permission_ref = current.permission.permission_ref
        goal.permission_notice = current.permission.notice_version
    else:
        goal.permission_ref = goal.permission_notice = None


def read(token: str) -> ProfileRead:
    with _profile_transaction(token) as (session, owner, _):
        state, _goal = _load(session, owner)
        return ProfileRead(
            status="confirmed" if state else "empty", state=state, writes_enabled=_writes_enabled()
        )


def read_planning_context(*, token: str) -> AccountPlanningContext:
    """Project only the locked owner's current goal, never a preview or historical receipt."""
    with _profile_transaction(token) as (session, owner, now):
        if not _writes_enabled():
            return PlanningUnavailable(reason="disabled")
        state, row = _load(session, owner)
        if state is None or state.coaching is None:
            return PlanningUnavailable(reason="no_goal")
        current = state.coaching
        if row is None or row.account_ref != owner or row.version_ref != current.version_ref:
            raise sessions.AccountUnavailable
        block = current.planning_block(now=now, notice_version=NOTICE_VERSION)
        if block == "inactive":
            return PlanningUnavailable(
                reason="paused" if current.status == "paused" else "withdrawn"
            )
        if block is not None:
            return PlanningUnavailable(reason=block)
        grant = current.permission
        if (
            grant is None
            or grant.permission_ref != row.permission_ref
            or row.granted_at is None
            or not row.confirmed_at <= row.granted_at <= int(now.timestamp())
        ):
            raise sessions.AccountUnavailable
        try:
            return AccountPlanningGoal(
                revision=state.revision,
                goal=CoachingGoalAuthoritySnapshotV1(
                    status="active",
                    source="user_confirmed",
                    data_status="confirmed",
                    goal_ref=row.goal_ref,
                    goal_version_ref=current.version_ref,
                ),
                code=current.goal.code,
                starts_on=current.goal.starts_on,
                ends_before=current.goal.ends_before,
                permission_ref=grant.permission_ref,
                notice_version=grant.notice_version,
                purpose=grant.purpose,
            )
        except ValidationError:
            raise sessions.AccountUnavailable from None


def preview(token: str, request: PreviewRequest) -> ProfilePreview:
    from core.models import AccountProfilePreview

    with _profile_transaction(token) as (session, owner, now):
        if not _writes_enabled():
            raise sessions.AccountDisabled
        state, _ = _load(session, owner)
        review = prepare_profile(
            state,
            request,
            now=now,
            expires_at=now + timedelta(seconds=PREVIEW_SECONDS),
            preview_ref=uuid4().hex,
            notice_version=NOTICE_VERSION,
        )
        session.add(
            AccountProfilePreview(
                account_ref=owner,
                preview_ref=review.preview_ref,
                expires_at=int(review.expires_at.timestamp()),
                reviewed=review.model_dump(mode="json"),
            )
        )
        return review


def confirm(token: str, request: ConfirmRequest) -> ProfileConfirmation:
    from core.models import AccountProfilePreview, AccountProfileReceipt

    with _profile_transaction(token) as (session, owner, now):
        if not _writes_enabled():
            raise sessions.AccountDisabled
        state, previous = _load(session, owner)
        receipt = session.get(AccountProfileReceipt, (owner, request.operation_id))
        if receipt is not None:
            if receipt.preview_ref != request.preview_ref or state is None:
                raise ProfileConflict("operation conflict")
            return ProfileConfirmation(
                operation_id=request.operation_id, accepted_revision=receipt.revision, current=state
            )
        record = session.get(AccountProfilePreview, (owner, request.preview_ref))
        if record is None:
            raise ProfileConflict("preview unavailable")
        # The account lock serializes admission. Preserve every unexpired receipt
        # rather than evicting one to make room, and never gate restrictive actions.
        retained = session.scalar(
            select(func.count())
            .select_from(AccountProfileReceipt)
            .where(AccountProfileReceipt.account_ref == owner)
        )
        if retained is None or retained >= MAX_OWNER_RECEIPTS:
            raise sessions.AccountUnavailable
        review = ProfilePreview.model_validate_json(json.dumps(record.reviewed))
        state = confirm_profile(
            state,
            request,
            preview=review,
            now=now,
            notice_version=NOTICE_VERSION,
            new_goal_ref=uuid4().hex,
            new_permission_ref=uuid4().hex,
        )
        timestamp = int(now.timestamp())
        _store(session, owner, state, previous, timestamp)
        session.delete(record)
        session.add(
            AccountProfileReceipt(
                account_ref=owner,
                operation_id=request.operation_id,
                preview_ref=review.preview_ref,
                revision=state.revision,
                confirmed_at=timestamp,
            )
        )
        return ProfileConfirmation(
            operation_id=request.operation_id, accepted_revision=state.revision, current=state
        )


def restrict(token: str, request: RestrictRequest) -> ProfileState:
    with _profile_transaction(token) as (session, owner, now):
        state, goal = _load(session, owner)
        if state is None:
            raise ProfileConflict("goal unavailable")
        updated = restrict_profile(state, request)
        if updated is not state:
            _store(session, owner, updated, goal, int(now.timestamp()))
        return updated


def export_profile(token: str) -> dict[str, object]:
    """Internal owner export. Exclude credentials and actionable preview handles."""
    from core.models import PROFILE_TABLES

    with _profile_transaction(token) as (session, owner, _):
        result: dict[str, object] = {}
        for table in PROFILE_TABLES:
            rows = session.execute(select(table).where(table.c.account_ref == owner)).mappings()
            records = []
            for row in rows:
                data = dict(row)
                data.pop("account_ref")
                data.pop("preview_ref", None)
                if "reviewed" in data:
                    data["reviewed"].pop("preview_ref", None)
                records.append(
                    {k: v.isoformat() if isinstance(v, date) else v for k, v in data.items()}
                )
            result[table.name] = records
        return result


def purge_profile(token: str) -> None:
    """Remove only the authenticated owner's profile, temporary records and history."""
    from core.models import PROFILE_TABLES

    with _profile_transaction(token) as (session, owner, _):
        for table in PROFILE_TABLES:
            session.execute(delete(table).where(table.c.account_ref == owner))


def invalidate_restored_profiles(session: Session, *, issued_revision_bound: int) -> None:
    """Offline only. Supply an independently verified upper bound across all timelines."""
    from core.models import (
        AccountAttempt,
        AccountProfile,
        AccountProfileGoal,
        AccountProfilePreview,
        AccountProfileReceipt,
        AccountSession,
    )

    if is_explicit_truthy_env_var("FEATURE_ACCOUNT_APPLE_SIGN_IN") or _writes_enabled():
        raise sessions.AccountUnavailable
    if (
        type(issued_revision_bound) is not int
        or not 0 <= issued_revision_bound < MAX_CONFIRM_REVISION
    ):
        raise ValueError("invalid issued revision bound")
    if session.get_bind().dialect.name == "postgresql":
        # Fail instead of silently updating a subset under an application role.
        session.execute(text("SET LOCAL row_security = off"))
    for revision in (AccountProfile.revision, AccountProfileReceipt.revision):
        highest = session.scalar(select(func.max(revision)))
        if highest is not None and highest > issued_revision_bound:
            raise ValueError("issued revision bound below restored data")
    for table in (AccountAttempt, AccountSession, AccountProfilePreview):
        session.execute(delete(table))
    session.execute(update(AccountProfile).values(revision=issued_revision_bound + 1))
    session.execute(
        update(AccountProfileGoal)
        .where(AccountProfileGoal.status == "active")
        .values(status="paused")
    )
    session.execute(update(AccountProfileGoal).values(permission_ref=None, permission_notice=None))
