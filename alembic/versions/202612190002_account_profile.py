"""Owner-scoped nutrition profiles, coaching versions and reviewed operations."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "202612190002"
down_revision = "202612190001"
branch_labels = None
depends_on = None

_TABLES = (
    "account_profiles",
    "account_profile_goals",
    "account_profile_previews",
    "account_profile_receipts",
)


def _owner(schema: str | None) -> sa.Column[str]:
    target = "public.account_owners.account_ref" if schema else "account_owners.account_ref"
    return sa.Column(
        "account_ref", sa.String(43), sa.ForeignKey(target, ondelete="CASCADE"), primary_key=True
    )


def upgrade() -> None:
    schema = "public" if op.get_bind().dialect.name == "postgresql" else None
    op.create_table(
        "account_profiles",
        _owner(schema),
        sa.Column("revision", sa.BigInteger(), nullable=False),
        sa.Column("sex", sa.String(8), nullable=False),
        sa.Column("age", sa.Integer(), nullable=False),
        sa.Column("age_observed_on", sa.Date(), nullable=False),
        sa.Column("height_cm", sa.Float(), nullable=False),
        sa.Column("weight_kg", sa.Float(), nullable=False),
        sa.Column("activity", sa.String(16), nullable=False),
        sa.Column("goal", sa.String(16), nullable=False),
        sa.Column("units", sa.String(8), nullable=False),
        sa.Column("diet_flags", sa.JSON()),
        sa.Column("updated_at", sa.BigInteger(), nullable=False),
        schema=schema,
    )
    op.create_table(
        "account_profile_goals",
        _owner(schema),
        sa.Column("version_ref", sa.String(32), primary_key=True),
        sa.Column("goal_ref", sa.String(32), nullable=False),
        sa.Column("supersedes", sa.String(32)),
        sa.Column("superseded_by", sa.String(32)),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("code", sa.String(32), nullable=False),
        sa.Column("starts_on", sa.Date(), nullable=False),
        sa.Column("ends_before", sa.Date(), nullable=False),
        sa.Column("confirmed_at", sa.BigInteger(), nullable=False),
        sa.Column("permission_ref", sa.String(32)),
        sa.Column("permission_notice", sa.String(64)),
        sa.Column("granted_at", sa.BigInteger()),
        sa.Column("restricted_at", sa.BigInteger()),
        sa.CheckConstraint(
            "version_ref <> supersedes AND version_ref <> superseded_by",
            name="ck_account_goal_not_self",
        ),
        schema=schema,
    )
    op.create_index(
        "uq_account_profile_current_goal",
        "account_profile_goals",
        ["account_ref"],
        unique=True,
        schema=schema,
        postgresql_where=sa.text("superseded_by IS NULL"),
        sqlite_where=sa.text("superseded_by IS NULL"),
    )
    op.create_table(
        "account_profile_previews",
        _owner(schema),
        sa.Column("preview_ref", sa.String(32), primary_key=True),
        sa.Column("expires_at", sa.BigInteger(), nullable=False),
        sa.Column("reviewed", sa.JSON(), nullable=False),
        schema=schema,
    )
    op.create_table(
        "account_profile_receipts",
        _owner(schema),
        sa.Column("operation_id", sa.String(128), primary_key=True),
        sa.Column("preview_ref", sa.String(32), nullable=False),
        sa.Column("revision", sa.BigInteger(), nullable=False),
        sa.Column("confirmed_at", sa.BigInteger(), nullable=False),
        schema=schema,
    )
    if schema:
        for name in _TABLES:
            table = sa.Table(name, sa.MetaData(), schema=schema)
            for statement in (
                "ALTER TABLE %(fullname)s ENABLE ROW LEVEL SECURITY",
                "ALTER TABLE %(fullname)s FORCE ROW LEVEL SECURITY",
                "CREATE POLICY profile_owner ON %(fullname)s "
                "USING (account_ref = NULLIF(current_setting('app.current_account_ref', true), '')) "
                "WITH CHECK (account_ref = NULLIF(current_setting('app.current_account_ref', true), ''))",
            ):
                op.execute(sa.DDL(statement).against(table))


def downgrade() -> None:
    bind = op.get_bind()
    schema = "public" if bind.dialect.name == "postgresql" else None
    if schema:
        # Block concurrent writers before checking for retained data. A savepoint
        # restores FORCE on every table even if the caller catches the refusal.
        with bind.begin_nested():
            op.execute(
                "LOCK TABLE public.account_profiles, public.account_profile_goals, "
                "public.account_profile_previews, public.account_profile_receipts "
                "IN ACCESS EXCLUSIVE MODE"
            )
            for name in _TABLES:
                table = sa.Table(name, sa.MetaData(), schema=schema)
                op.execute(
                    sa.DDL("ALTER TABLE %(fullname)s NO FORCE ROW LEVEL SECURITY").against(table)
                )
            _drop_empty_tables(bind, schema)
        return
    _drop_empty_tables(bind, schema)


def _drop_empty_tables(bind: sa.Connection, schema: str | None) -> None:
    for name in _TABLES:
        table = sa.table(name, schema=schema)
        if bind.execute(sa.select(1).select_from(table).limit(1)).first():
            raise RuntimeError("Cannot discard account profile data")
    for name in reversed(_TABLES):
        op.drop_table(name, schema=schema)
