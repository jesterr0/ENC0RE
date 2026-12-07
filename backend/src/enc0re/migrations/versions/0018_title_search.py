"""Title search over the catalog, and more catalog details for the title page.

Adds pg_trgm and unaccent, an immutable `enc0re_fold(text)` that turns a title
into its search key (enc0re.catalog.search), a generated `search_key` on
catalog_title with a trigram index, and three catalog columns: origin_country,
series_type, last_air_date.

Adding the generated column rewrites catalog_title once (about 20 seconds for
1.5 million titles, index included).

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-06 12:00:00
"""

import sqlalchemy as sa
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Both are trusted extensions: the database owner may create them.
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute("CREATE EXTENSION IF NOT EXISTS unaccent")
    # Lower-case, drop accents, "&" -> "and", then drop everything that is not a
    # letter or digit (spaces too, so "Spider-Man" = "spider man" = "spiderman").
    # pg_c_utf8 makes lower() and \W Unicode-aware whatever the database locale,
    # so CJK and Cyrillic titles keep their letters. (\W rather than [:alnum:]:
    # op.execute reads ":name" as a bind parameter.)
    op.execute(
        r"""
        CREATE FUNCTION enc0re_fold(t text) RETURNS text
        LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT
        RETURN regexp_replace(
            replace(lower(public.unaccent('public.unaccent'::regdictionary, t) COLLATE pg_c_utf8),
                    '&', 'and'),
            '[\W_]+', '', 'g')
        """
    )
    op.add_column("catalog_title", sa.Column("origin_country", sa.String(64)))
    op.add_column("catalog_title", sa.Column("series_type", sa.String(64)))
    op.add_column("catalog_title", sa.Column("last_air_date", sa.Date()))
    op.add_column(
        "catalog_title",
        sa.Column(
            "search_key",
            sa.Text(),
            sa.Computed(
                "coalesce(enc0re_fold(title), '') || '|' || coalesce(enc0re_fold(original_title), '')",
                persisted=True,
            ),
        ),
    )
    op.create_index(
        "ix_catalog_title_search_key",
        "catalog_title",
        ["search_key"],
        postgresql_using="gin",
        postgresql_ops={"search_key": "gin_trgm_ops"},
    )


def downgrade() -> None:
    op.drop_index("ix_catalog_title_search_key", table_name="catalog_title")
    op.drop_column("catalog_title", "search_key")
    op.drop_column("catalog_title", "last_air_date")
    op.drop_column("catalog_title", "series_type")
    op.drop_column("catalog_title", "origin_country")
    op.execute("DROP FUNCTION IF EXISTS enc0re_fold(text)")
    # The extensions stay: other objects in the database may use them.
