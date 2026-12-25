"""A product's stock movements, newest first, from an index

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-20 10:00:00.000000

"""
from alembic import op


# revision identifiers, used by Alembic.
revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None


def upgrade():
    # GET api/products/{id}/stock-movements pages a product's movements by (created_at, id), newest first. Every sale
    # line adds one, so a product's history only grows: with this index a page is read in order instead of sorting
    # the product's whole history each time.
    op.create_index(
        'ix_stock_movements_product_created_at', 'stock_movements', ['product_id', 'created_at', 'id'], unique=False, schema='sales'
    )


def downgrade():
    op.drop_index('ix_stock_movements_product_created_at', table_name='stock_movements', schema='sales')
