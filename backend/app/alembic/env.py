import json
from logging.config import fileConfig

from alembic import context
import sqlalchemy as sa
from sqlalchemy import engine_from_config, pool

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# add your model's MetaData object here
# for 'autogenerate' support
# from myapp import mymodel
# target_metadata = mymodel.Base.metadata
# target_metadata = None

import importlib

from sqlmodel import SQLModel

# Every table on SQLModel.metadata, for autogenerate.
importlib.import_module("app.features.models")
importlib.import_module("app.outbox.models")

from app.core.config import settings  # noqa

target_metadata = SQLModel.metadata

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


#: Indexes the migrations create and the models do not declare: they need the
#: ``pg_trgm`` extension and the ``shop_unaccent`` function
#: (``app/features/product/search_sql.py``), which ``create_all`` has no way
#: to install before the tables.
SEARCH_INDEXES = frozenset({"ix_products_name_trgm", "ix_products_search_fts"})


def include_name(name, type_, parent_names):
    """What autogenerate and ``alembic check`` compare with the models.

    Left out: the bookkeeping tables of data migrations (``migration_*``, not
    declared in the models: dropping one would break the downgrade of the
    migration that created it) and the search indexes of the catalogue.
    """
    if type_ == "table" and name is not None and name.startswith("migration_"):
        return False
    if type_ == "index" and name in SEARCH_INDEXES:
        return False
    return True


def compare_server_default(
    context,
    inspected_column,
    metadata_column,
    inspected_default,
    metadata_default,
    rendered_metadata_default,
):
    """The server default of a JSON column, compared as JSON.

    Alembic compares two defaults by asking PostgreSQL ``<a> = <b>``, and the
    ``json`` type has no equality operator: the default comparison fails on
    these columns. ``None`` hands every other column back to Alembic.
    """
    if not isinstance(metadata_column.type, sa.JSON):
        return None
    if inspected_default is None or rendered_metadata_default is None:
        return inspected_default != rendered_metadata_default
    return _json_default(inspected_default) != _json_default(rendered_metadata_default)


def _json_default(rendered):
    """``'[]'::json`` (the database) or ``[]`` (the model) → ``[]``; the
    text itself when it is not a JSON literal."""
    text = rendered.strip()
    if text.startswith("(") and text.endswith(")"):
        text = text[1:-1].strip()
    literal = text.split("::", 1)[0].strip()
    if len(literal) >= 2 and literal[0] == literal[-1] == "'":
        literal = literal[1:-1].replace("''", "'")
    try:
        return json.loads(literal)
    except ValueError:
        return text


def get_url():
    return str(settings.SQLALCHEMY_DATABASE_URI)


def run_migrations_offline():
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = get_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        compare_type=True,
        compare_server_default=compare_server_default,
        include_name=include_name,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.

    """
    configuration = config.get_section(config.config_ini_section)
    configuration["sqlalchemy.url"] = get_url()
    connectable = engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            compare_server_default=compare_server_default,
            include_name=include_name,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
