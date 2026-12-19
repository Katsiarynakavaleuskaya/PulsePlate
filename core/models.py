"""Declarative models for the core application domain.

RU: Декларативные модели для основного домена приложения с CHECK-ограничениями.
EN: Declarative models for core application domain with CHECK constraints.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, cast

from sqlalchemy import (
    DDL,
    JSON,
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
    event,
    func,
    select,
    text,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.mutable import MutableDict, MutableList
from sqlalchemy.orm import Mapped, column_property, mapped_column

from .db import Base


class AccountOwner(Base):
    """Permanent account state for exactly one contact-free User."""

    __tablename__ = "account_owners"
    __table_args__ = (UniqueConstraint("account_ref", name="uq_account_owners_ref"),)

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    account_ref: Mapped[str] = mapped_column(String(43))
    account_status: Mapped[str] = mapped_column(String(24), server_default="active")
    session_generation: Mapped[int] = mapped_column(Integer, server_default="0")


class User(Base):
    """RU: Пользователь приложения. EN: Application user entity."""

    __tablename__ = "users"
    __table_args__ = (
        Index("ix_users_email", "email", unique=True),
        CheckConstraint(
            "(email IS NULL AND name IS NULL) OR (email IS NOT NULL AND name IS NOT NULL)",
            name="ck_users_contact_origin",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    email: Mapped[str | None] = mapped_column(String(320))
    name: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    # One correlated PK lookup in the User statement, even for paginated reads.
    is_account_owner: Mapped[bool] = column_property(
        select(AccountOwner.user_id)
        .where(AccountOwner.user_id == id)
        .correlate_except(AccountOwner)
        .exists()
    )


class AccountIdentity(Base):
    """Verified provider binding. Multiple identities can belong to one User."""

    __tablename__ = "account_identities"

    subject_digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("account_owners.user_id"), index=True)
    status: Mapped[str] = mapped_column(String(24), server_default="active")
    # Every ORM update rotates the binding, including reactivation or a move
    # back to the original owner. Sessions never follow an identity change.
    binding_version: Mapped[int] = mapped_column(
        BigInteger, server_default="1", onupdate=text("binding_version + 1")
    )
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class AccountAttempt(Base):
    """One-time login challenge. Times are UTC Unix seconds."""

    __tablename__ = "account_attempts"

    state_digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    nonce: Mapped[str] = mapped_column(String(43))
    client_scope: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[int] = mapped_column(BigInteger, index=True)


class AccountSession(Base):
    """Opaque client credentials never enter the database."""

    __tablename__ = "account_sessions"

    token_digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_ref: Mapped[str] = mapped_column(String(43))
    subject_digest: Mapped[str] = mapped_column(
        ForeignKey("account_identities.subject_digest"), index=True
    )
    generation: Mapped[int] = mapped_column(Integer)
    binding_version: Mapped[int] = mapped_column(BigInteger)
    expires_at: Mapped[int] = mapped_column(BigInteger, index=True)
    idle_until: Mapped[int] = mapped_column(BigInteger)


class _AccountOwned:
    """An opaque permanent owner, independent of legacy numeric subjects."""

    account_ref: Mapped[str] = mapped_column(
        String(43),
        ForeignKey("account_owners.account_ref", ondelete="CASCADE"),
        primary_key=True,
        sort_order=-1,
    )


class AccountProfile(_AccountOwned, Base):
    __tablename__ = "account_profiles"

    revision: Mapped[int] = mapped_column(BigInteger)
    sex: Mapped[str] = mapped_column(String(8))
    age: Mapped[int] = mapped_column(Integer)
    age_observed_on: Mapped[date] = mapped_column(Date)
    height_cm: Mapped[float] = mapped_column(Float)
    weight_kg: Mapped[float] = mapped_column(Float)
    activity: Mapped[str] = mapped_column(String(16))
    goal: Mapped[str] = mapped_column(String(16))
    units: Mapped[str] = mapped_column(String(8))
    diet_flags: Mapped[list[str] | None] = mapped_column(JSON)
    updated_at: Mapped[int] = mapped_column(BigInteger)


class AccountProfileGoal(_AccountOwned, Base):
    __tablename__ = "account_profile_goals"
    __table_args__ = (
        Index(
            "uq_account_profile_current_goal",
            "account_ref",
            unique=True,
            postgresql_where=text("superseded_by IS NULL"),
            sqlite_where=text("superseded_by IS NULL"),
        ),
        CheckConstraint(
            "version_ref <> supersedes AND version_ref <> superseded_by",
            name="ck_account_goal_not_self",
        ),
    )

    version_ref: Mapped[str] = mapped_column(String(32), primary_key=True)
    goal_ref: Mapped[str] = mapped_column(String(32))
    supersedes: Mapped[str | None] = mapped_column(String(32))
    superseded_by: Mapped[str | None] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16))
    code: Mapped[str] = mapped_column(String(32))
    starts_on: Mapped[date] = mapped_column(Date)
    ends_before: Mapped[date] = mapped_column(Date)
    confirmed_at: Mapped[int] = mapped_column(BigInteger)
    permission_ref: Mapped[str | None] = mapped_column(String(32))
    permission_notice: Mapped[str | None] = mapped_column(String(64))
    granted_at: Mapped[int | None] = mapped_column(BigInteger)
    restricted_at: Mapped[int | None] = mapped_column(BigInteger)


class AccountProfilePreview(_AccountOwned, Base):
    __tablename__ = "account_profile_previews"

    preview_ref: Mapped[str] = mapped_column(String(32), primary_key=True)
    expires_at: Mapped[int] = mapped_column(BigInteger)
    reviewed: Mapped[dict[str, Any]] = mapped_column(JSON)


class AccountProfileReceipt(_AccountOwned, Base):
    __tablename__ = "account_profile_receipts"

    operation_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    preview_ref: Mapped[str] = mapped_column(String(32))
    revision: Mapped[int] = mapped_column(BigInteger)
    confirmed_at: Mapped[int] = mapped_column(BigInteger)


PROFILE_TABLES = (
    cast(Table, AccountProfile.__table__),
    cast(Table, AccountProfileGoal.__table__),
    cast(Table, AccountProfilePreview.__table__),
    cast(Table, AccountProfileReceipt.__table__),
)

# Standalone metadata.create_all() must afford the same isolation as Alembic.
_OWNER_CHECK = "account_ref = NULLIF(current_setting('app.current_account_ref', true), '')"
for _table in PROFILE_TABLES:
    # Managed PostgreSQL stores must run the revision before application startup.
    # This event runs only if create_all actually tries to create a missing table.
    event.listen(
        _table,
        "before_create",
        DDL("""
            DO $profile$
            BEGIN
                IF pg_catalog.to_regclass('public.alembic_version') IS NOT NULL THEN
                    RAISE EXCEPTION 'Run Alembic upgrade before creating account profile tables';
                END IF;
            END
            $profile$
            """).execute_if(dialect="postgresql"),
    )
    for _ddl in (
        "ALTER TABLE %(fullname)s ENABLE ROW LEVEL SECURITY",
        "ALTER TABLE %(fullname)s FORCE ROW LEVEL SECURITY",
        "CREATE POLICY profile_owner ON %(fullname)s "
        f"USING ({_OWNER_CHECK}) WITH CHECK ({_OWNER_CHECK})",
    ):
        event.listen(_table, "after_create", DDL(_ddl).execute_if(dialect="postgresql"))


class Recipe(Base):
    """RU: Рецепт с ингредиентами и нутриентами.
    EN: Recipe with ingredients and nutritional data.

    Stores validated recipe data with CHECK constraints to ensure data integrity.
    """

    __tablename__ = "recipes"
    __table_args__ = (
        CheckConstraint("kcal_per_serving >= 0", name="ck_recipe_kcal_positive"),
        CheckConstraint("kcal_per_serving <= 2000", name="ck_recipe_kcal_max"),
        CheckConstraint("protein_g >= 0", name="ck_recipe_protein_positive"),
        CheckConstraint("protein_g <= 150", name="ck_recipe_protein_max"),  # High-protein meals
        CheckConstraint("fat_g >= 0", name="ck_recipe_fat_positive"),
        CheckConstraint("fat_g <= 100", name="ck_recipe_fat_max"),  # High-fat meals
        CheckConstraint("carbs_g >= 0", name="ck_recipe_carbs_positive"),
        CheckConstraint("carbs_g <= 300", name="ck_recipe_carbs_max"),  # High-carb meals
        CheckConstraint("fiber_g >= 0", name="ck_recipe_fiber_positive"),
        CheckConstraint("fiber_g <= 50", name="ck_recipe_fiber_max"),  # High-fiber meals
        CheckConstraint("servings > 0", name="ck_recipe_servings_positive"),
        Index("ix_recipes_title", "title"),
        Index("ix_recipes_locale", "locale"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    recipe_id: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    locale: Mapped[str] = mapped_column(
        String(10), nullable=False, default="en", server_default=text("'en'")
    )

    # Nutritional data (per serving, validated by CHECK constraints)
    kcal_per_serving: Mapped[float] = mapped_column(Float, nullable=False)
    protein_g: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default=text("0.0")
    )
    fat_g: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default=text("0.0")
    )
    carbs_g: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default=text("0.0")
    )
    fiber_g: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default=text("0.0")
    )

    # Recipe metadata
    servings: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    ingredients: Mapped[dict[str, float]] = mapped_column(
        MutableDict.as_mutable(JSON),
        nullable=False,
        default=lambda: {},
        server_default=text("'{}'"),
    )  # {food_id: grams}
    tags: Mapped[list[str]] = mapped_column(
        MutableList.as_mutable(JSON),
        nullable=False,
        default=lambda: [],
        server_default=text("'[]'"),
    )  # App-layer default: []
    allergens: Mapped[list[str]] = mapped_column(
        MutableList.as_mutable(JSON),
        nullable=False,
        default=lambda: [],
        server_default=text("'[]'"),
    )  # App-layer default: []

    # Source tracking
    source: Mapped[str] = mapped_column(String(255), nullable=False)
    version_date: Mapped[str] = mapped_column(String(20), nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class Meal(Base):
    """RU: Приём пищи (meal) с валидированными макронутриентами.
    EN: Meal with validated macronutrients.

    Stores meal data with CHECK constraints for nutrition safety.
    """

    __tablename__ = "meals"
    __table_args__ = (
        CheckConstraint("kcal >= 0", name="ck_meal_kcal_positive"),
        CheckConstraint("kcal <= 3000", name="ck_meal_kcal_max"),  # Large/athletic meals
        CheckConstraint("protein_g >= 0", name="ck_meal_protein_positive"),
        CheckConstraint("protein_g <= 200", name="ck_meal_protein_max"),  # Bodybuilding meals
        CheckConstraint("fat_g >= 0", name="ck_meal_fat_positive"),
        CheckConstraint("fat_g <= 150", name="ck_meal_fat_max"),  # Keto/high-fat diets
        CheckConstraint("carbs_g >= 0", name="ck_meal_carbs_positive"),
        CheckConstraint("carbs_g <= 400", name="ck_meal_carbs_max"),  # Endurance athlete meals
        CheckConstraint("fiber_g >= 0", name="ck_meal_fiber_positive"),
        CheckConstraint("fiber_g <= 80", name="ck_meal_fiber_max"),  # Very high-fiber diets
        Index("ix_meals_user_id", "user_id"),
        Index("ix_meals_recipe_id", "recipe_id"),
        Index("ix_meals_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    recipe_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("recipes.id", ondelete="SET NULL"), nullable=True
    )

    title: Mapped[str] = mapped_column(String(500), nullable=False)
    title_translated: Mapped[str] = mapped_column(String(500), nullable=True)

    # Nutritional data (validated by CHECK constraints)
    kcal: Mapped[float] = mapped_column(Float, nullable=False)
    protein_g: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default=text("0.0")
    )
    fat_g: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default=text("0.0")
    )
    carbs_g: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default=text("0.0")
    )
    fiber_g: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default=text("0.0")
    )

    # Ingredient details
    grams_data: Mapped[dict[str, float]] = mapped_column(
        MutableDict.as_mutable(JSON),
        nullable=False,
        default=lambda: {},
        server_default=text("'{}'"),
    )  # {food_id: grams}
    micros_data: Mapped[dict[str, Any] | None] = mapped_column(
        MutableDict.as_mutable(JSON), nullable=True
    )  # Micronutrients

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class FoodItem(Base):
    """RU: Продукт питания с нутриентами и прослеживаемостью источника.
    EN: Food item with nutrients and source provenance.

    Stores food data from external sources (USDA, OpenFoodFacts) with validation.
    """

    __tablename__ = "food_items"
    __table_args__ = (
        CheckConstraint("kcal_per_100g >= 0", name="ck_food_kcal_positive"),
        CheckConstraint("kcal_per_100g <= 1000", name="ck_food_kcal_max"),
        CheckConstraint("protein_g_per_100g >= 0", name="ck_food_protein_positive"),
        CheckConstraint("protein_g_per_100g <= 100", name="ck_food_protein_max"),
        CheckConstraint("fat_g_per_100g >= 0", name="ck_food_fat_positive"),
        CheckConstraint("fat_g_per_100g <= 100", name="ck_food_fat_max"),
        CheckConstraint("carbs_g_per_100g >= 0", name="ck_food_carbs_positive"),
        CheckConstraint("carbs_g_per_100g <= 100", name="ck_food_carbs_max"),
        CheckConstraint("fiber_g_per_100g >= 0", name="ck_food_fiber_positive"),
        CheckConstraint("fiber_g_per_100g <= 100", name="ck_food_fiber_max"),
        # Index on canonical_name for food search optimization
        Index("ix_food_items_canonical_name", "canonical_name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    food_id: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    canonical_name: Mapped[str] = mapped_column(String(500), nullable=False)
    food_group: Mapped[str] = mapped_column(String(100), nullable=False)

    # Nutritional data per 100g (validated by CHECK constraints)
    kcal_per_100g: Mapped[float] = mapped_column(Float, nullable=False)
    protein_g_per_100g: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default=text("0.0")
    )
    fat_g_per_100g: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default=text("0.0")
    )
    carbs_g_per_100g: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default=text("0.0")
    )
    fiber_g_per_100g: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default=text("0.0")
    )

    # Micronutrients
    micros_data: Mapped[dict[str, Any] | None] = mapped_column(
        MutableDict.as_mutable(JSON), nullable=True
    )

    # Metadata (app-layer defaults via Pydantic, not DB-level)
    flags: Mapped[list[str]] = mapped_column(
        MutableList.as_mutable(JSON),
        nullable=False,
        default=lambda: [],
        server_default=text("'[]'"),
    )  # VEG, GF, etc.
    brand: Mapped[str] = mapped_column(String(255), nullable=True)

    # Source tracking
    source: Mapped[str] = mapped_column(String(255), nullable=False)
    source_id: Mapped[str] = mapped_column(String(255), nullable=True)
    version_date: Mapped[str] = mapped_column(String(20), nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class ContextEntry(Base):
    """RU: Контекстные записи для RAG/диагностики. EN: Context entries for RAG/diagnostics."""

    __tablename__ = "context"
    __table_args__ = (Index("ix_context_locale", "locale"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slug: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    locale: Mapped[str] = mapped_column(
        String(10), nullable=False, default="en", server_default=text("'en'")
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        MutableDict.as_mutable(JSON),
        nullable=False,
        default=lambda: {},
        server_default=text("'{}'"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class AnalyzerStateModel(Base):
    """RU: Состояние байес-анализатора (source of truth для Postgres/SQLite).
    EN: Bayesian analyzer state storage with versioning and optimistic locking.

    Stores analyzer state with JSON payload (JSONB on Postgres) for flexibility.
    Unique constraint on (user_id, analyzer_key) ensures one state per user-analyzer pair.
    state_version enables optimistic concurrency control for safe multi-worker updates.
    """

    __tablename__ = "analyzer_state"
    __table_args__ = (
        Index("ix_analyzer_state_user_id", "user_id"),
        Index("ix_analyzer_state_analyzer_key", "analyzer_key"),
        UniqueConstraint("user_id", "analyzer_key", name="uq_analyzer_state_user_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    user_id: Mapped[int] = mapped_column(Integer, nullable=False)
    analyzer_key: Mapped[str] = mapped_column(String(64), nullable=False)

    state_schema_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    state_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )

    # JSON on SQLite, JSONB on Postgres via with_variant
    payload: Mapped[dict[str, Any]] = mapped_column(
        MutableDict.as_mutable(
            JSON().with_variant(postgresql.JSONB(astext_type=Text()), "postgresql")
        ),
        nullable=False,
        default=lambda: {},
        server_default=text("'{}'"),
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


__all__: list[str] = [
    "AccountIdentity",
    "AccountOwner",
    "AccountAttempt",
    "AccountSession",
    "User",
    "Recipe",
    "Meal",
    "FoodItem",
    "ContextEntry",
    "AnalyzerStateModel",
]
