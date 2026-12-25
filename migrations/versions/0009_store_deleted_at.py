"""Delete My Data: stores.deleted_at, when the owner closed the store for good

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-23 14:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None


def upgrade():
    # DESIGN.md 3.7. Every existing store is open: NULL. The owner's Delete My Data sets it.
    op.add_column('stores', sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True), schema='sales')


def downgrade():
    # Closed stores then look open again, but stay closed in effect: their users were made former users (no email,
    # password or PIN anyone can sign in with), and their personal data stays erased.
    op.drop_column('stores', 'deleted_at', schema='sales')
