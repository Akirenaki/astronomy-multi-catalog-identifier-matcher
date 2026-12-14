"""track planet inventory completeness and archive provenance

Revision ID: d2e8c11a4f67
Revises: a1c9e2f7d0b3
Create Date: 2026-08-03

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d2e8c11a4f67"
down_revision: Union[str, Sequence[str], None] = "a1c9e2f7d0b3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("objects", sa.Column("planet_list_complete", sa.Boolean(), nullable=True))
    op.add_column("planets", sa.Column("archive_hostname", sa.String(), nullable=True))

    # Keep one existing copy before adding the constraint; legacy refreshes may
    # have inserted the same NASA planet once for each matching alias.
    op.execute(
        sa.text(
            "DELETE FROM planets "
            "WHERE id NOT IN ("
            "SELECT MIN(id) FROM planets GROUP BY object_id, pl_name"
            ")"
        )
    )
    with op.batch_alter_table("planets") as batch_op:
        batch_op.create_unique_constraint("uq_planet_object_name", ["object_id", "pl_name"])


def downgrade() -> None:
    with op.batch_alter_table("planets") as batch_op:
        batch_op.drop_constraint("uq_planet_object_name", type_="unique")
    op.drop_column("planets", "archive_hostname")
    op.drop_column("objects", "planet_list_complete")
