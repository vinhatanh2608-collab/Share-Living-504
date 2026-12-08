"""Store personal expense idempotency keys."""

from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "personal_expense_requests",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("key", sa.String(36), primary_key=True),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("result_id", sa.Integer(), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_personal_expense_requests_expires_at", "personal_expense_requests", ["expires_at"])


def downgrade():
    op.drop_index("ix_personal_expense_requests_expires_at", table_name="personal_expense_requests")
    op.drop_table("personal_expense_requests")
