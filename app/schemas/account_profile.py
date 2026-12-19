"""Account profile inputs. No command accepts an identity or confirmation evidence."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    model_validator,
)
from pydantic.json_schema import SkipJsonSchema

from app.schemas.premium_contracts import Activity, DietFlag, Goal, Sex
from app.schemas.user_coaching_state import OpaqueGoalRef
from core.dietary_constraints import normalize_diet_flags_detailed


class _Contract(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True, hide_input_in_errors=True)


def _calendar_day(value: object) -> date:
    """Accept the same calendar date in decoded bodies, raw JSON and internal snapshots."""
    if type(value) is date:
        return value
    if type(value) is str and len(value) == 10:
        try:
            parsed = date.fromisoformat(value)
        except ValueError:
            raise ValueError("expected YYYY-MM-DD") from None
        if parsed.isoformat() == value:
            return parsed
    raise ValueError("expected YYYY-MM-DD")


def _measurement(value: object) -> object:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("expected a number")
    if isinstance(value, int) and value.bit_length() > 53:
        raise ValueError("measurement too large")
    if value != round(value, 3):
        raise ValueError("at most three decimal places")
    return value


def _flags(values: tuple[DietFlag, ...]) -> tuple[DietFlag, ...]:
    explicit: set[str] = set(values)
    if len(explicit) != len(values):
        raise ValueError("duplicate diet flag")
    if normalize_diet_flags_detailed(explicit).overridden_flags:
        raise ValueError("incompatible diet flags")
    return values  # Do not persist implications as the user's own choices.


CalendarDay = Annotated[date, BeforeValidator(_calendar_day)]
Revision = Annotated[int, Field(ge=0, le=2**63 - 1)]
Age = Annotated[int, Field(ge=18, le=100)]
Height = Annotated[float, Field(gt=100, lt=250, allow_inf_nan=False), BeforeValidator(_measurement)]
Weight = Annotated[float, Field(gt=30, lt=300, allow_inf_nan=False), BeforeValidator(_measurement)]
Units = Literal["metric", "imperial"]
DietFlags = Annotated[
    tuple[DietFlag, ...],
    Field(max_length=10),
    BeforeValidator(lambda value: tuple(value) if type(value) is list else value),
    AfterValidator(_flags),
]


class NutritionProfile(_Contract):
    """Adult Apple profile compatible with the current Plate daily request."""

    age: Age
    age_observed_on: CalendarDay
    sex: Sex
    height_cm: Height
    weight_kg: Weight
    activity: Activity
    goal: Goal
    units: Units
    diet_flags: DietFlags | None = None


class ProfileEdit(_Contract):
    """Patch semantics: only dietary preferences can be explicitly cleared."""

    # Omission preserves the stored value. Only diet_flags admits explicit JSON null.
    age: Age | SkipJsonSchema[None] = Field(default_factory=lambda: None)
    age_observed_on: CalendarDay | SkipJsonSchema[None] = Field(default_factory=lambda: None)
    sex: Sex | SkipJsonSchema[None] = Field(default_factory=lambda: None)
    height_cm: Height | SkipJsonSchema[None] = Field(default_factory=lambda: None)
    weight_kg: Weight | SkipJsonSchema[None] = Field(default_factory=lambda: None)
    activity: Activity | SkipJsonSchema[None] = Field(default_factory=lambda: None)
    goal: Goal | SkipJsonSchema[None] = Field(default_factory=lambda: None)
    units: Units | SkipJsonSchema[None] = Field(default_factory=lambda: None)
    diet_flags: DietFlags | None = None

    @model_validator(mode="after")
    def _validate_changes(self) -> ProfileEdit:
        if not self.model_fields_set:
            raise ValueError("empty profile edit")
        if any(getattr(self, key) is None for key in self.model_fields_set - {"diet_flags"}):
            raise ValueError("cannot clear required profile fields")
        if (self.age is None) != (self.age_observed_on is None):
            raise ValueError("age and observation date must be provided together")
        return self


class CoachingGoal(_Contract):
    code: Literal["meal_planning"]
    starts_on: CalendarDay
    ends_before: CalendarDay

    @model_validator(mode="after")
    def _validate_period(self) -> CoachingGoal:
        if self.starts_on >= self.ends_before:
            raise ValueError("empty coaching period")
        return self


class PreviewRequest(_Contract):
    base_revision: Revision
    profile: ProfileEdit | None = None
    new_goal: CoachingGoal | None = None
    resume: bool = Field(default_factory=bool)
    grant: Literal["planning_prompts"] | None = None

    @model_validator(mode="after")
    def _validate_action(self) -> PreviewRequest:
        if self.resume and self.new_goal is not None:
            raise ValueError("cannot replace and resume together")
        if not (self.profile or self.new_goal or self.resume or self.grant):
            raise ValueError("no changes requested")
        return self


class ConfirmRequest(_Contract):
    preview_ref: OpaqueGoalRef
    operation_id: OpaqueGoalRef


class RestrictRequest(_Contract):
    base_revision: Revision
    action: Literal["pause", "withdraw", "revoke_permission"]
    goal_version_ref: OpaqueGoalRef
    permission_ref: OpaqueGoalRef | None = None

    @model_validator(mode="after")
    def _validate_target(self) -> RestrictRequest:
        if (self.action == "revoke_permission") != (self.permission_ref is not None):
            raise ValueError("target a permission only when revoking it")
        return self


class PlanningPermission(_Contract):
    permission_ref: OpaqueGoalRef
    notice_version: OpaqueGoalRef
    purpose: Literal["planning_prompts"]


class GoalVersion(_Contract):
    version_ref: OpaqueGoalRef
    goal: CoachingGoal
    status: Literal["active", "paused", "withdrawn"]
    permission: PlanningPermission | None = None

    @model_validator(mode="after")
    def _check_withdrawal(self) -> GoalVersion:
        if self.status == "withdrawn" and self.permission is not None:
            raise ValueError("withdrawn goal cannot retain permission")
        return self

    def planning_block(
        self, *, now: datetime, notice_version: str
    ) -> Literal["inactive", "outside_period", "no_permission"] | None:
        """A local veto, never sufficient to authorize FitChef or establish ownership."""
        today = profile_day(now)
        if self.status != "active":
            return "inactive"
        if not self.goal.starts_on <= today < self.goal.ends_before:
            return "outside_period"
        if self.permission is None or self.permission.notice_version != notice_version:
            return "no_permission"
        return None


class ProfileState(_Contract):
    revision: Revision = Field(gt=0)
    profile: NutritionProfile
    coaching: GoalVersion | None = None


class ProfilePreview(_Contract):
    preview_ref: OpaqueGoalRef
    expires_at: AwareDatetime
    base_revision: Revision
    prior_goal_version: OpaqueGoalRef | None
    profile: NutritionProfile
    new_goal: CoachingGoal | None
    resume: bool
    grant: Literal["planning_prompts"] | None
    notice_version: OpaqueGoalRef


def profile_day(now: datetime) -> date:
    if now.utcoffset() is None:
        raise ValueError("server time must be timezone-aware")
    return now.astimezone(timezone.utc).date()


class ProfileRead(_Contract):
    status: Literal["empty", "confirmed"]
    state: ProfileState | None
    writes_enabled: bool


class ProfileConfirmation(_Contract):
    """The receipt is historical. The state always reflects the latest owner snapshot."""

    operation_id: OpaqueGoalRef
    accepted_revision: Revision
    current: ProfileState
