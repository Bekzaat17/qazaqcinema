"""Журнал фильмов дня: чтобы бесплатные фильмы не повторялись.

Историю восстанавливаем из событий `daily_play` (meta — id фильма): за сутки берём самый
просматриваемый, на случай дней, когда фильм меняли закрепом. Сегодняшний фильм попадает
сюда же, поэтому выкатка посреди дня не подменяет бесплатное кино у зрителя.
"""

import sqlalchemy as sa
from alembic import op

revision = "e8c4a1f69d57"
down_revision = "d5f1b8c27e36"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "daily_movies",
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column(
            "movie_id",
            sa.Integer(),
            sa.ForeignKey("movies.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    op.execute(
        """
        INSERT INTO daily_movies (day, movie_id)
        SELECT DISTINCT ON (day) day, movie_id
        FROM (
            SELECT (e.created_at AT TIME ZONE 'Asia/Almaty')::date AS day,
                   m.id AS movie_id,
                   count(*) AS plays
            FROM user_events e
            JOIN movies m ON m.id::text = e.meta
            WHERE e.kind = 'daily_play'
            GROUP BY 1, 2
        ) AS history
        ORDER BY day, plays DESC, movie_id
        """
    )


def downgrade() -> None:
    op.drop_table("daily_movies")
