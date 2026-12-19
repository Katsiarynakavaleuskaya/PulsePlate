"""Add permanent owners, Apple bindings, one-use attempts and revocable sessions."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "202612190001"
down_revision = "202608290001"
branch_labels = None
depends_on = None


def _target_schema() -> str | None:
    # A single upgrade can inherit pg_catalog first from revision 202608290001.
    # Qualify both ends of each FK without altering any later migration's path.
    # SQLite batch rebuilds users by dropping the old table. With FK enforcement
    # enabled that would cascade-delete existing child rows. Never toggle it in a
    # live transaction (SQLite silently ignores such a toggle).
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        return "public"
    if bind.dialect.name == "sqlite" and bind.exec_driver_sql("PRAGMA foreign_keys").scalar():
        raise RuntimeError("Use a dedicated SQLite migration connection with foreign_keys off")
    return None


def upgrade() -> None:
    schema = _target_schema()
    with op.batch_alter_table("users", schema=schema) as batch:
        batch.alter_column("email", existing_type=sa.String(320), nullable=True)
        batch.alter_column("name", existing_type=sa.String(255), nullable=True)
        batch.add_column(sa.Column("account_ref", sa.String(43)))
        batch.add_column(
            sa.Column("account_status", sa.String(24), nullable=False, server_default="active")
        )
        batch.add_column(
            sa.Column("session_generation", sa.Integer(), nullable=False, server_default="0")
        )
        batch.create_unique_constraint("uq_users_account_ref", ["account_ref"])
        batch.create_check_constraint(
            "ck_users_contact_origin",
            "(account_ref IS NULL AND email IS NOT NULL AND name IS NOT NULL) OR "
            "(account_ref IS NOT NULL AND email IS NULL AND name IS NULL)",
        )

    prefix = f"{schema}." if schema else ""
    op.create_table(
        "account_identities",
        sa.Column("subject_digest", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey(f"{prefix}users.id"), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="active"),
        schema=schema,
    )
    op.create_table(
        "account_attempts",
        sa.Column("state_digest", sa.String(64), primary_key=True),
        sa.Column("nonce", sa.String(43), nullable=False),
        sa.Column("client_scope", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.BigInteger(), nullable=False),
        schema=schema,
    )
    op.create_table(
        "account_sessions",
        sa.Column("token_digest", sa.String(64), primary_key=True),
        sa.Column("account_ref", sa.String(43), nullable=False),
        sa.Column(
            "subject_digest",
            sa.String(64),
            sa.ForeignKey(f"{prefix}account_identities.subject_digest"),
            nullable=False,
        ),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.BigInteger(), nullable=False),
        sa.Column("idle_until", sa.BigInteger(), nullable=False),
        schema=schema,
    )
    for table, column in (
        ("account_identities", "user_id"),
        ("account_attempts", "expires_at"),
        ("account_sessions", "subject_digest"),
        ("account_sessions", "expires_at"),
    ):
        op.create_index(f"ix_{table}_{column}", table, [column], schema=schema)


def downgrade() -> None:
    schema = _target_schema()
    users = sa.table("users", sa.column("account_ref"), schema=schema)
    populated = sa.select(users.c.account_ref).where(users.c.account_ref.is_not(None)).limit(1)
    if op.get_bind().execute(populated).first():
        raise RuntimeError("Cannot downgrade after creation of a permanent account")
    op.drop_table("account_sessions", schema=schema)
    op.drop_table("account_attempts", schema=schema)
    op.drop_table("account_identities", schema=schema)
    with op.batch_alter_table("users", schema=schema) as batch:
        batch.drop_constraint("ck_users_contact_origin", type_="check")
        batch.drop_constraint("uq_users_account_ref", type_="unique")
        batch.drop_column("session_generation")
        batch.drop_column("account_status")
        batch.drop_column("account_ref")
        batch.alter_column("email", existing_type=sa.String(320), nullable=False)
        batch.alter_column("name", existing_type=sa.String(255), nullable=False)
