"""security fixes: clip sharing, re-queue counter, server-side session revocation

* clips.shared   - highlight clips are private unless their owner shares them (M4)
* clips.requeues - housekeeping re-enqueue counter (capped, no endless re-queues)
* session_versions - logout revokes every session cookie of the user

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-02 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = '0002'
down_revision: Union[str, Sequence[str], None] = '0001'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Idempotent: a database created by create_all from newer models (and then
    # stamped at the baseline) may already have these.
    insp = sa.inspect(op.get_bind())
    have = {c['name'] for c in insp.get_columns('clips')}
    missing = [c for c in ('shared', 'requeues') if c not in have]
    if missing:
        with op.batch_alter_table('clips') as b:
            if 'shared' in missing:
                b.add_column(sa.Column('shared', sa.Boolean(), server_default=sa.false(), nullable=False))
            if 'requeues' in missing:
                b.add_column(sa.Column('requeues', sa.Integer(), server_default='0', nullable=False))
    if 'session_versions' not in insp.get_table_names():
        op.create_table('session_versions',
        sa.Column('steamid', sa.String(length=32), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('steamid')
        )


def downgrade() -> None:
    op.drop_table('session_versions')
    with op.batch_alter_table('clips') as b:
        b.drop_column('requeues')
        b.drop_column('shared')
