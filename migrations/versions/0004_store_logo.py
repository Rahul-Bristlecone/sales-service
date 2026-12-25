"""Store logo, uploaded at registration and shown on the app's sign-in page

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-12 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade():
    # Stores registered before this revision have no logo.
    op.add_column('stores', sa.Column('logo', sa.LargeBinary(), nullable=True), schema='sales')
    op.add_column('stores', sa.Column('logo_content_type', sa.String(length=20), nullable=True), schema='sales')


def downgrade():
    op.drop_column('stores', 'logo_content_type', schema='sales')
    op.drop_column('stores', 'logo', schema='sales')
