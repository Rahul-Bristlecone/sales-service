"""Privacy consent at registration: stores.privacy_policy_version, privacy_policy_accepted_at and marketing_opt_in

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-23 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None


def upgrade():
    # DESIGN.md 3.7. Stores registered before this revision accepted no privacy policy version and aren't opted in to
    # promotional offers; registering from now on records both.
    op.add_column('stores', sa.Column('privacy_policy_version', sa.String(length=32), nullable=True), schema='sales')
    op.add_column('stores', sa.Column('privacy_policy_accepted_at', sa.DateTime(timezone=True), nullable=True), schema='sales')
    op.add_column('stores', sa.Column('marketing_opt_in', sa.Boolean(), server_default=sa.false(), nullable=False), schema='sales')


def downgrade():
    # The consent recorded at registration is forgotten; nothing else changes.
    op.drop_column('stores', 'marketing_opt_in', schema='sales')
    op.drop_column('stores', 'privacy_policy_accepted_at', schema='sales')
    op.drop_column('stores', 'privacy_policy_version', schema='sales')
