"""Restore two verified archive labels without touching files or library references."""

import sqlalchemy as sa
from alembic import op

revision = "d71c569fb803"
down_revision = "b51c2d3e4f60"
branch_labels = None
depends_on = None

# Require agreement with the archive before updating a production-specific row.
# The keys are frozen outputs of track_key at the time of this migration.
_REPAIRS = (
    (303, 309, 255, 10211831,
     ("ARO", "Қимастық жыры"),
     ("Aaron Smith", "Dancing (Krono Remix)", "aron smith danking krono remix")),
    (296, 302, 197, 7902607,
     ("Төреғали Төралі", "Менің Толқыным"),
     ("Alessia Cara", "Here", "alesia kara here")),
)


def upgrade() -> None:
    db = op.get_bind()
    for tid, post, duration, size, old, new in _REPAIRS:
        db.execute(sa.text("""
            UPDATE tracks SET performer=:artist, title=:song, search_key=:key
            WHERE id=:tid AND archive_message_id=:post AND duration_sec=:duration
              AND (file_size IS NULL OR file_size=:size)
              AND performer=:old_artist AND title=:old_song AND NOT is_hidden
        """), dict(tid=tid, post=post, duration=duration, size=size,
                   old_artist=old[0], old_song=old[1], artist=new[0], song=new[1], key=new[2]))


def downgrade() -> None:
    # A rollback of the application must not reintroduce incorrect song labels.
    pass
