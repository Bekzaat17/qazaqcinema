"""Очередь тегов и проверенные на Mac копии. Хеш привязан к каналу и исходнику."""

import json

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "f26b908ad523"
down_revision = "a4e1c7d93b20"
branch_labels = None
depends_on = None

# track_id, исходный пост, проверенная копия, размер, SHA-256 привязки (TagWorker).
_COPIES = (
    (768, 776, 777, 4305519,
     "fb967414a35b4d1f57395793399396d400682a122f66b48fec08319ca547e107"),
    (726, 733, 778, 7341595,
     "d22525b8f44bcdb67e608f95752b7f2559518a5c5189303e77a55e22b744bff9"),
    (605, 611, 779, 7211235,
     "a9c9728b0de6cd5b9dce31b45db34fa78ba7a9a948000ee26194480a4671bd93"),
    (433, 439, 783, 8329842,
     "52a472e378199b9a36fe2dc7f812e20a97c569116bd9c0d4e74ec21007ba61f1"),
    (303, 309, 780, 10223166,
     "3277f3a0884a34560c5374250efa9028be28b7c6d1dad5443ded5d0e8b296504"),
    (296, 302, 781, 7911601,
     "4ebf556626b0af4643bcf2ae230fb109e187d4e3391c5f5cea8b32e26f59f84d"),
    (212, 218, 782, 5001928,
     "e1a0cee1bbc7d505168ccccd954fb8733e1583f08159e8d012cae91c83e6ab32"),
)


def upgrade() -> None:
    op.create_table(
        "music_audio_tags",
        sa.Column("track_id", sa.Integer(), sa.ForeignKey("tracks.id", ondelete="CASCADE"),
                  primary_key=True, autoincrement=False),
        sa.Column("due", sa.DateTime(timezone=True)),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("staged", JSONB()),
        sa.Column("delivery_id", sa.String(64), unique=True),
    )
    op.create_index("ix_music_audio_tags_due", "music_audio_tags", ["due"])
    for track, original, post, size, key in _COPIES:
        op.get_bind().execute(sa.text("""
            INSERT INTO music_audio_tags (track_id, due, staged)
            SELECT id, now(), CAST(:payload AS jsonb) FROM tracks
            WHERE id = :track AND archive_message_id = :original AND NOT is_hidden
        """), {
            "track": track, "original": original,
            "payload": json.dumps({"post": post, "size": size, "key": key}),
        })


def downgrade() -> None:
    op.drop_table("music_audio_tags")
