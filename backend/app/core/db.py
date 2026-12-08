import logging
from collections.abc import AsyncGenerator, Iterator
from contextlib import contextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import AsyncAdaptedQueuePool
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings

# make sure all SQLModel models are imported (app.models) before initializing DB
# otherwise, SQLModel might fail to initialize relationships properly
# for more details: https://github.com/fastapi/full-stack-fastapi-template/issues/28
from app.features.models import *  # noqa

logger = logging.getLogger(__name__)

#: Session settings of every connection the application opens.
#:
#: ``jit=off``: PostgreSQL's JIT compiles a statement whose *estimated* cost
#: passes ``jit_above_cost``, again on every execution (nothing is cached).
#: The storefront search (filters, ``DISTINCT ON`` grouping, count, facets)
#: and the brand page's product count are estimated far above it on a large
#: catalogue, so each visit paid the compilation: the count of a brand of
#: 10,000 products took 5.5 s with JIT and 26 ms without. These short OLTP
#: queries never gain from JIT. Shared with the integration tests' engine so
#: they run what production runs (see docs/DEPLOYMENT.md for ad-hoc sessions).
SESSION_OPTIONS = "-c jit=off"


def connect_args() -> dict[str, str]:
    """psycopg arguments of every application connection."""
    return {"sslmode": settings.POSTGRES_SSL_MODE, "options": SESSION_OPTIONS}


def make_engine(url: str) -> AsyncEngine:
    """The application's engine on ``url``: every connection without JIT.

    The only way the application builds an engine, so the integration test
    that checks ``SHOW jit`` checks what production runs.
    """
    return create_async_engine(
        url,
        echo=False,
        poolclass=AsyncAdaptedQueuePool,
        connect_args=connect_args(),
    )


engine = make_engine(str(settings.SQLALCHEMY_DATABASE_URI))


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """Get db."""
    async with AsyncSession(engine) as session:
        yield session


@contextmanager
def read_only(session: AsyncSession) -> Iterator[None]:
    """A storefront read: the session never flushes on its own.

    A storefront read sets display values (runtime price, availability) on
    loaded rows as committed state (``set_committed_value``), never as
    changes. Should a change slip in anyway, autoflush would turn it into an
    ``UPDATE`` holding row locks until the request ends; here it is never
    flushed, is discarded when the request's session closes, and is logged so
    it gets fixed.
    """
    with session.no_autoflush:
        yield
    pending = [type(row).__name__ for row in (*session.new, *session.deleted)] + [
        type(row).__name__ for row in session.dirty if session.is_modified(row)
    ]
    if pending:
        logger.warning(
            "Storefront read left unflushed changes (discarded): %s",
            ", ".join(sorted(set(pending))),
        )


async def test_connection() -> bool:
    """
    Test database connection.

    Returns:
        True if connection is successful, raises exception otherwise
    """
    try:
        async with AsyncSession(engine) as session:
            # Simple query to test connection
            await session.execute(text("SELECT 1"))
            return True
    except Exception as e:
        raise Exception(f"Database connection failed: {e}")
