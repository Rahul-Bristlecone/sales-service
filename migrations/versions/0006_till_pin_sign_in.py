"""PIN sign-in on a till: the users' PIN columns and the tills table

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-13 14:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade():
    # DESIGN.md 3.9. Users from before this revision have no PIN; nobody signs in with one until the owner sets it.
    op.add_column('users', sa.Column('pin_hash', sa.String(length=255), nullable=True), schema='sales')
    op.add_column('users', sa.Column('pin_failed_attempts', sa.Integer(), server_default='0', nullable=False), schema='sales')
    op.add_column('users', sa.Column('pin_locked_at', sa.DateTime(timezone=True), nullable=True), schema='sales')

    # PCs set up for PIN sign-in. Only the SHA-256 of each till key is kept; removing a till deletes its row.
    op.create_table('tills',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=60), nullable=False),
    sa.Column('key_hash', sa.String(length=64), nullable=False),
    sa.Column('created_by_id', sa.Integer(), nullable=False),
    sa.Column('last_used_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['created_by_id'], ['sales.users.id'], ),
    sa.ForeignKeyConstraint(['store_id'], ['sales.stores.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('key_hash', name='uq_tills_key_hash'),
    schema='sales'
    )
    op.create_index(op.f('ix_sales_tills_store_id'), 'tills', ['store_id'], unique=False, schema='sales')


def downgrade():
    # Every till stops working and every PIN is forgotten; email and password sign-in is unchanged.
    op.drop_index(op.f('ix_sales_tills_store_id'), table_name='tills', schema='sales')
    op.drop_table('tills', schema='sales')
    op.drop_column('users', 'pin_locked_at', schema='sales')
    op.drop_column('users', 'pin_failed_attempts', schema='sales')
    op.drop_column('users', 'pin_hash', schema='sales')
