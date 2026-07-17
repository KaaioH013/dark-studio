"""Marco 2 PR fix: durable LLM result payload on cost_events

Revision ID: 003
Revises: 002
Create Date: 2026-07-17
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "003"
down_revision: Union[str, None] = "002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("cost_events") as batch_op:
        batch_op.add_column(sa.Column("result_json", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("cost_events") as batch_op:
        batch_op.drop_column("result_json")
