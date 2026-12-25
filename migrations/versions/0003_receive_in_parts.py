"""Retailer invoices received in parts: invoice status, and each line's received and closed quantities

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-11 20:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('received_purchase_invoices', schema='sales') as batch_op:
        batch_op.add_column(sa.Column('status', sa.String(length=20), nullable=True))
        batch_op.add_column(sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True))
    # Invoices received before this revision were received in one go, and the lines left out then were never to be
    # received: they are finished. Their line quantities weren't recorded, so they get no received_purchase_lines.
    op.execute("UPDATE sales.received_purchase_invoices SET status = 'Received', completed_at = received_at")
    with op.batch_alter_table('received_purchase_invoices', schema='sales') as batch_op:
        batch_op.alter_column('status', existing_type=sa.String(length=20), nullable=False)

    op.create_table('received_purchase_lines',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('received_invoice_id', sa.Integer(), nullable=False),
    sa.Column('supplier_line_id', sa.Integer(), nullable=False),
    sa.Column('received_quantity', sa.Integer(), nullable=False),
    sa.Column('closed_quantity', sa.Integer(), nullable=False),
    sa.Column('close_reason', sa.String(length=30), nullable=True),
    sa.Column('close_note', sa.String(length=200), nullable=True),
    sa.Column('closed_by_id', sa.Integer(), nullable=True),
    sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['closed_by_id'], ['sales.users.id'], ),
    sa.ForeignKeyConstraint(['received_invoice_id'], ['sales.received_purchase_invoices.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('supplier_line_id', name='uq_received_purchase_lines_line'),
    schema='sales'
    )
    op.create_index(op.f('ix_sales_received_purchase_lines_received_invoice_id'), 'received_purchase_lines', ['received_invoice_id'], unique=False, schema='sales')


def downgrade():
    # Partly received invoices can't be told apart afterwards: before this revision an invoice was received once.
    op.drop_index(op.f('ix_sales_received_purchase_lines_received_invoice_id'), table_name='received_purchase_lines', schema='sales')
    op.drop_table('received_purchase_lines', schema='sales')
    with op.batch_alter_table('received_purchase_invoices', schema='sales') as batch_op:
        batch_op.drop_column('completed_at')
        batch_op.drop_column('status')
