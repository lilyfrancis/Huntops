"""keep the uploaded CV, not only the text pulled out of it

An employer's form asks for a file. The product promised to apply on
somebody's behalf and had nothing to upload: the CV had been read, scored,
tailored against and discarded, leaving whoever filed the application to
reconstruct a document from extracted text.

Revision ID: 0041_keep_the_cv_file
Revises: 0040_concierge_claims
"""

import sqlalchemy as sa
from alembic import op

revision = "0041_keep_the_cv_file"
down_revision = "0040_concierge_claims"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("resumes", sa.Column("file_bytes", sa.LargeBinary(), nullable=True))
    op.add_column("resumes", sa.Column("content_type", sa.String(length=100), nullable=True))


def downgrade() -> None:
    op.drop_column("resumes", "content_type")
    op.drop_column("resumes", "file_bytes")
