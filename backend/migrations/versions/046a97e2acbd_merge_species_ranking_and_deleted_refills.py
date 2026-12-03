"""Join the species-ranking and deleted-refill history revisions.

A database already upgraded along either branch must apply the other branch before
it reaches this head. This revision changes no schema or data itself.

Revision ID: 046a97e2acbd
Revises: f0aea0fcf63e, f7a3c2e9d184
"""

revision = "046a97e2acbd"
down_revision = ("f0aea0fcf63e", "f7a3c2e9d184")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
