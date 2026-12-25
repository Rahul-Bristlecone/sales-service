"""Sales schema: stores, users, products, stock, customers, carts, invoices, purchase imports

Revision ID: 0001
Revises:
Create Date: 2026-11-11 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '0001'
down_revision = None
branch_labels = None
depends_on = None


def _timestamps(updated=True):
    columns = [sa.Column('created_at', sa.DateTime(timezone=True), nullable=False)]
    if updated:
        columns.append(sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False))
    return columns


def upgrade():
    op.create_table('stores',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_code', sa.String(length=16), nullable=True),
    sa.Column('business_name', sa.String(length=120), nullable=False),
    sa.Column('contact_person', sa.String(length=120), nullable=False),
    sa.Column('email', sa.String(length=254), nullable=False),
    sa.Column('phone', sa.String(length=20), nullable=False),
    sa.Column('address', sa.String(length=500), nullable=False),
    sa.Column('city', sa.String(length=100), nullable=False),
    sa.Column('state', sa.String(length=100), nullable=False),
    sa.Column('country', sa.String(length=100), nullable=False),
    sa.Column('postal_code', sa.String(length=10), nullable=False),
    sa.Column('gst_number', sa.String(length=15), nullable=True),
    sa.Column('receipt_footer', sa.String(length=500), server_default='', nullable=False),
    sa.Column('cashier_max_discount_percent', sa.Numeric(precision=5, scale=2), server_default='10', nullable=False),
    sa.Column('retailer_id', sa.Integer(), nullable=True),
    sa.Column('retailer_code', sa.String(length=16), nullable=True),
    sa.Column('retailer_business_name', sa.String(length=120), nullable=True),
    sa.Column('retailer_linked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_invoice_number', sa.Integer(), server_default='0', nullable=False),
    *_timestamps(),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('store_code'),
    schema='sales'
    )
    op.create_table('users',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('email', sa.String(length=254), nullable=False),
    sa.Column('password_hash', sa.String(length=255), nullable=False),
    sa.Column('display_name', sa.String(length=120), nullable=False),
    sa.Column('role', sa.String(length=16), nullable=False),
    sa.Column('is_active', sa.Boolean(), server_default=sa.true(), nullable=False),
    sa.Column('token_version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('last_sign_in_at', sa.DateTime(timezone=True), nullable=True),
    *_timestamps(),
    sa.ForeignKeyConstraint(['store_id'], ['sales.stores.id'], ),
    sa.PrimaryKeyConstraint('id'),
    schema='sales'
    )
    op.create_index(op.f('ix_sales_users_store_id'), 'users', ['store_id'], unique=False, schema='sales')
    # Written by hand: autogenerate skips expression indexes.
    op.create_index('ux_users_email_lower', 'users', [sa.text('lower(email)')], unique=True, schema='sales')
    op.create_table('customers',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('phone', sa.String(length=20), nullable=True),
    sa.Column('email', sa.String(length=254), nullable=True),
    sa.Column('gst_number', sa.String(length=15), nullable=True),
    sa.Column('address', sa.String(length=500), nullable=True),
    *_timestamps(),
    sa.ForeignKeyConstraint(['store_id'], ['sales.stores.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('store_id', 'phone', name='uq_customers_store_phone'),
    schema='sales'
    )
    op.create_table('products',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('sku', sa.String(length=64), nullable=False),
    sa.Column('barcode', sa.String(length=64), nullable=True),
    sa.Column('hsn_code', sa.String(length=8), server_default='', nullable=False),
    sa.Column('gst_rate', sa.Numeric(precision=5, scale=2), nullable=False),
    sa.Column('selling_price', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('cost_price', sa.Numeric(precision=12, scale=2), nullable=True),
    sa.Column('unit', sa.String(length=16), server_default='pcs', nullable=False),
    sa.Column('reorder_level', sa.Integer(), server_default='0', nullable=False),
    sa.Column('stock_on_hand', sa.Integer(), server_default='0', nullable=False),
    sa.Column('is_active', sa.Boolean(), server_default=sa.true(), nullable=False),
    *_timestamps(),
    sa.ForeignKeyConstraint(['store_id'], ['sales.stores.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('store_id', 'barcode', name='uq_products_store_barcode'),
    schema='sales'
    )
    # Written by hand: autogenerate skips expression indexes.
    op.create_index('ux_products_store_sku_lower', 'products', ['store_id', sa.text('lower(sku)')], unique=True, schema='sales')
    op.create_table('carts',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('customer_id', sa.Integer(), nullable=True),
    sa.Column('label', sa.String(length=100), nullable=True),
    sa.Column('bill_discount_type', sa.String(length=16), nullable=True),
    sa.Column('bill_discount_value', sa.Numeric(precision=12, scale=2), nullable=True),
    sa.Column('created_by_id', sa.Integer(), nullable=False),
    sa.Column('updated_by_id', sa.Integer(), nullable=False),
    sa.Column('held_at', sa.DateTime(timezone=True), nullable=True),
    *_timestamps(),
    sa.ForeignKeyConstraint(['created_by_id'], ['sales.users.id'], ),
    sa.ForeignKeyConstraint(['customer_id'], ['sales.customers.id'], ),
    sa.ForeignKeyConstraint(['store_id'], ['sales.stores.id'], ),
    sa.ForeignKeyConstraint(['updated_by_id'], ['sales.users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    schema='sales'
    )
    op.create_index('ix_carts_store_status', 'carts', ['store_id', 'status'], unique=False, schema='sales')
    op.create_table('stock_movements',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('product_id', sa.Integer(), nullable=False),
    sa.Column('kind', sa.String(length=24), nullable=False),
    sa.Column('quantity_change', sa.Integer(), nullable=False),
    sa.Column('balance_after', sa.Integer(), nullable=False),
    sa.Column('reference', sa.String(length=64), server_default='', nullable=False),
    sa.Column('note', sa.String(length=200), nullable=True),
    sa.Column('user_id', sa.Integer(), nullable=False),
    *_timestamps(updated=False),
    sa.ForeignKeyConstraint(['product_id'], ['sales.products.id'], ),
    sa.ForeignKeyConstraint(['store_id'], ['sales.stores.id'], ),
    sa.ForeignKeyConstraint(['user_id'], ['sales.users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    schema='sales'
    )
    op.create_index(op.f('ix_sales_stock_movements_product_id'), 'stock_movements', ['product_id'], unique=False, schema='sales')
    op.create_table('supplier_product_links',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('supplier_product_id', sa.Integer(), nullable=False),
    sa.Column('product_id', sa.Integer(), nullable=False),
    *_timestamps(),
    sa.ForeignKeyConstraint(['product_id'], ['sales.products.id'], ),
    sa.ForeignKeyConstraint(['store_id'], ['sales.stores.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('store_id', 'supplier_product_id', name='uq_supplier_product_links_store_product'),
    schema='sales'
    )
    op.create_index(op.f('ix_sales_supplier_product_links_product_id'), 'supplier_product_links', ['product_id'], unique=False, schema='sales')
    op.create_table('received_purchase_invoices',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('supplier_invoice_id', sa.Integer(), nullable=False),
    sa.Column('invoice_number', sa.String(length=64), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('received_at', sa.DateTime(timezone=True), nullable=False),
    *_timestamps(),
    sa.ForeignKeyConstraint(['store_id'], ['sales.stores.id'], ),
    sa.ForeignKeyConstraint(['user_id'], ['sales.users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('store_id', 'supplier_invoice_id', name='uq_received_purchase_invoices_store_invoice'),
    schema='sales'
    )
    op.create_table('cart_lines',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('cart_id', sa.Integer(), nullable=False),
    sa.Column('product_id', sa.Integer(), nullable=False),
    sa.Column('quantity', sa.Integer(), nullable=False),
    sa.Column('unit_price', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('discount_type', sa.String(length=16), nullable=True),
    sa.Column('discount_value', sa.Numeric(precision=12, scale=2), nullable=True),
    sa.Column('position', sa.Integer(), nullable=False),
    *_timestamps(),
    sa.ForeignKeyConstraint(['cart_id'], ['sales.carts.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['product_id'], ['sales.products.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('cart_id', 'product_id', name='uq_cart_lines_cart_product'),
    schema='sales'
    )
    op.create_index(op.f('ix_sales_cart_lines_cart_id'), 'cart_lines', ['cart_id'], unique=False, schema='sales')
    op.create_table('invoices',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('invoice_number', sa.String(length=16), nullable=False),
    sa.Column('cart_id', sa.Integer(), nullable=False),
    sa.Column('customer_id', sa.Integer(), nullable=True),
    sa.Column('customer_name', sa.String(length=120), nullable=True),
    sa.Column('customer_phone', sa.String(length=20), nullable=True),
    sa.Column('customer_gst_number', sa.String(length=15), nullable=True),
    sa.Column('customer_address', sa.String(length=500), nullable=True),
    sa.Column('store_business_name', sa.String(length=120), nullable=False),
    sa.Column('store_gst_number', sa.String(length=15), nullable=True),
    sa.Column('store_address', sa.String(length=500), nullable=False),
    sa.Column('store_city', sa.String(length=100), nullable=False),
    sa.Column('store_state', sa.String(length=100), nullable=False),
    sa.Column('store_postal_code', sa.String(length=10), nullable=False),
    sa.Column('store_phone', sa.String(length=20), nullable=False),
    sa.Column('store_email', sa.String(length=254), nullable=False),
    sa.Column('store_receipt_footer', sa.String(length=500), nullable=False),
    sa.Column('cashier_id', sa.Integer(), nullable=False),
    sa.Column('cashier_name', sa.String(length=120), nullable=False),
    sa.Column('subtotal', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('discount_total', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('taxable_total', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('cgst_total', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('sgst_total', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('grand_total', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('paid_total', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('change_due', sa.Numeric(precision=12, scale=2), nullable=False),
    *_timestamps(updated=False),
    sa.ForeignKeyConstraint(['cart_id'], ['sales.carts.id'], ),
    sa.ForeignKeyConstraint(['cashier_id'], ['sales.users.id'], ),
    sa.ForeignKeyConstraint(['customer_id'], ['sales.customers.id'], ),
    sa.ForeignKeyConstraint(['store_id'], ['sales.stores.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('cart_id'),
    sa.UniqueConstraint('store_id', 'invoice_number', name='uq_invoices_store_number'),
    schema='sales'
    )
    op.create_index(op.f('ix_sales_invoices_customer_id'), 'invoices', ['customer_id'], unique=False, schema='sales')
    op.create_index('ix_invoices_store_created_at', 'invoices', ['store_id', 'created_at'], unique=False, schema='sales')
    op.create_table('invoice_lines',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('invoice_id', sa.Integer(), nullable=False),
    sa.Column('product_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('sku', sa.String(length=64), nullable=False),
    sa.Column('hsn_code', sa.String(length=8), nullable=False),
    sa.Column('unit', sa.String(length=16), nullable=False),
    sa.Column('quantity', sa.Integer(), nullable=False),
    sa.Column('unit_price', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('discount_amount', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('gst_rate', sa.Numeric(precision=5, scale=2), nullable=False),
    sa.Column('taxable_value', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('cgst', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('sgst', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('line_total', sa.Numeric(precision=12, scale=2), nullable=False),
    *_timestamps(),
    sa.ForeignKeyConstraint(['invoice_id'], ['sales.invoices.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['product_id'], ['sales.products.id'], ),
    sa.PrimaryKeyConstraint('id'),
    schema='sales'
    )
    op.create_index(op.f('ix_sales_invoice_lines_invoice_id'), 'invoice_lines', ['invoice_id'], unique=False, schema='sales')
    op.create_table('payments',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('invoice_id', sa.Integer(), nullable=False),
    sa.Column('method', sa.String(length=8), nullable=False),
    sa.Column('amount', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('reference', sa.String(length=100), nullable=True),
    *_timestamps(updated=False),
    sa.ForeignKeyConstraint(['invoice_id'], ['sales.invoices.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    schema='sales'
    )
    op.create_index(op.f('ix_sales_payments_invoice_id'), 'payments', ['invoice_id'], unique=False, schema='sales')


def downgrade():
    op.drop_index(op.f('ix_sales_payments_invoice_id'), table_name='payments', schema='sales')
    op.drop_table('payments', schema='sales')
    op.drop_index(op.f('ix_sales_invoice_lines_invoice_id'), table_name='invoice_lines', schema='sales')
    op.drop_table('invoice_lines', schema='sales')
    op.drop_index('ix_invoices_store_created_at', table_name='invoices', schema='sales')
    op.drop_index(op.f('ix_sales_invoices_customer_id'), table_name='invoices', schema='sales')
    op.drop_table('invoices', schema='sales')
    op.drop_index(op.f('ix_sales_cart_lines_cart_id'), table_name='cart_lines', schema='sales')
    op.drop_table('cart_lines', schema='sales')
    op.drop_table('received_purchase_invoices', schema='sales')
    op.drop_index(op.f('ix_sales_supplier_product_links_product_id'), table_name='supplier_product_links', schema='sales')
    op.drop_table('supplier_product_links', schema='sales')
    op.drop_index(op.f('ix_sales_stock_movements_product_id'), table_name='stock_movements', schema='sales')
    op.drop_table('stock_movements', schema='sales')
    op.drop_index('ix_carts_store_status', table_name='carts', schema='sales')
    op.drop_table('carts', schema='sales')
    op.drop_index('ux_products_store_sku_lower', table_name='products', schema='sales')
    op.drop_table('products', schema='sales')
    op.drop_table('customers', schema='sales')
    op.drop_index('ux_users_email_lower', table_name='users', schema='sales')
    op.drop_index(op.f('ix_sales_users_store_id'), table_name='users', schema='sales')
    op.drop_table('users', schema='sales')
    op.drop_table('stores', schema='sales')
