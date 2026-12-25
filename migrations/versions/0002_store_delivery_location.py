"""Store delivery location; each Retailer invoice received once in total

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-11 16:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None

_CHOSEN = 'retailer_location_type IS NOT NULL'


def upgrade():
    op.add_column('stores', sa.Column('retailer_location_type', sa.String(length=20), nullable=True), schema='sales')
    op.add_column('stores', sa.Column('retailer_location_id', sa.Integer(), nullable=True), schema='sales')
    op.add_column('stores', sa.Column('retailer_location_name', sa.String(length=120), nullable=True), schema='sales')
    # Written by hand: autogenerate skips expression indexes. One Sales Hub store per delivery location; Profile has no
    # location id, and coalesce makes it 0.
    op.create_index(
        'ux_stores_retailer_location', 'stores', ['retailer_id', sa.text('coalesce(retailer_location_id, 0)')],
        unique=True, schema='sales', postgresql_where=sa.text(_CHOSEN), sqlite_where=sa.text(_CHOSEN),
    )

    # Received once in total instead of once per store. Fails if two stores have already received the same invoice:
    # decide which receipt stands before upgrading. Batch mode, because SQLite can't drop a constraint in place.
    with op.batch_alter_table('received_purchase_invoices', schema='sales') as batch_op:
        batch_op.drop_constraint('uq_received_purchase_invoices_store_invoice', type_='unique')
        batch_op.create_unique_constraint('uq_received_purchase_invoices_invoice', ['supplier_invoice_id'])
        batch_op.create_index('ix_received_purchase_invoices_store_id', ['store_id'], unique=False)


def downgrade():
    with op.batch_alter_table('received_purchase_invoices', schema='sales') as batch_op:
        batch_op.drop_index('ix_received_purchase_invoices_store_id')
        batch_op.drop_constraint('uq_received_purchase_invoices_invoice', type_='unique')
        batch_op.create_unique_constraint('uq_received_purchase_invoices_store_invoice', ['store_id', 'supplier_invoice_id'])

    op.drop_index('ux_stores_retailer_location', table_name='stores', schema='sales')
    op.drop_column('stores', 'retailer_location_name', schema='sales')
    op.drop_column('stores', 'retailer_location_id', schema='sales')
    op.drop_column('stores', 'retailer_location_type', schema='sales')
