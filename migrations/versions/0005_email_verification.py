"""Email verification and password reset: stores.email_verified_at and the email_codes table

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-13 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade():
    # NULL while a store's registration is pending (DESIGN.md 3.7). Stores registered before this revision count as
    # verified, from when they were created.
    op.add_column('stores', sa.Column('email_verified_at', sa.DateTime(timezone=True), nullable=True), schema='sales')
    op.execute("UPDATE sales.stores SET email_verified_at = COALESCE(created_at, CURRENT_TIMESTAMP)")

    # One live code per user and purpose (verify, reset), kept only as an HMAC.
    op.create_table('email_codes',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('purpose', sa.String(length=16), nullable=False),
    sa.Column('code_hash', sa.String(length=64), nullable=False),
    sa.Column('attempts', sa.Integer(), server_default='0', nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['sales.users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'purpose', name='uq_email_codes_user_purpose'),
    schema='sales'
    )


def downgrade():
    # Pending registrations become ordinary stores whose owner can sign in; codes already sent stop working.
    op.drop_table('email_codes', schema='sales')
    op.drop_column('stores', 'email_verified_at', schema='sales')
