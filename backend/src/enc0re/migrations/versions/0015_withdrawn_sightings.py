"""Withdrawn sightings (docs/scope/withdrawn-sightings.md).

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-04 20:00:00
"""

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

OLD_KINDS = "kind IN ('created', 'renewed', 'extended', 'canceled', 'expired', 'completed')"
# 'edited' (a member or manager changed a claim's variant or season) came
# before the first release, so it rides along here.
NEW_KINDS = (
    "kind IN ('created', 'renewed', 'extended', 'canceled', 'expired', 'completed', 'withdrawn',"
    " 'edited')"
)


def upgrade() -> None:
    op.add_column("sighting", sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True))
    # A source's live items, in the order GET /items pages them; also counts
    # them for the mass-withdrawal guard.
    op.create_index(
        "ix_sighting_live",
        "sighting",
        ["source_id", "id"],
        postgresql_where=sa.text("withdrawn_at IS NULL"),
    )
    # Few rows: lets "does this release still count" skip releases with none.
    op.create_index(
        "ix_sighting_withdrawn_release",
        "sighting",
        ["release_id"],
        postgresql_where=sa.text("withdrawn_at IS NOT NULL"),
    )
    op.drop_constraint(op.f("ck_claim_event_kind"), "claim_event", type_="check")
    op.create_check_constraint(op.f("ck_claim_event_kind"), "claim_event", NEW_KINDS)


def downgrade() -> None:
    op.execute("DELETE FROM claim_event WHERE kind IN ('withdrawn', 'edited')")
    op.drop_constraint(op.f("ck_claim_event_kind"), "claim_event", type_="check")
    op.create_check_constraint(op.f("ck_claim_event_kind"), "claim_event", OLD_KINDS)
    op.drop_index("ix_sighting_withdrawn_release", table_name="sighting")
    op.drop_index("ix_sighting_live", table_name="sighting")
    op.drop_column("sighting", "withdrawn_at")
