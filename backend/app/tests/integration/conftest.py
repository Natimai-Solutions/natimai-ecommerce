"""Integration-test harness: a REAL Postgres session against a throwaway test
database, with the full schema created per test.

These tests catch issues unit tests (mocked sessions) cannot — notably the
"ORM attribute accessed after an internal commit" → MissingGreenlet class of
bugs, since they run against a real async engine.

Configure the DB via ``TEST_DATABASE_URL`` (defaults to a local ``…_test`` db).
Under pytest-xdist (``-n auto``) each worker gets its own database, the name
suffixed with the worker id (``…_test_gw0``), created on first use: workers
never drop each other's schema.
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import AsyncGenerator, Callable
from datetime import datetime

import pytest
import pytest_asyncio
from sqlalchemy.engine import make_url
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

# psycopg's async mode is incompatible with Windows' default ProactorEventLoop.
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

# Import every model so SQLModel.metadata is fully populated before create_all.
from app.core.db import SESSION_OPTIONS  # noqa: E402
from app.features.models import *  # noqa: E402,F401,F403
from app.features.product.search_sql import SEARCH_SQL_SETUP  # noqa: E402

_BASE_TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://postgres:postgres@localhost:5432/fastapi_ecommerce_test",
)
# Set by pytest-xdist in each worker ("gw0", "gw1"…); absent in a plain run.
_XDIST_WORKER = os.environ.get("PYTEST_XDIST_WORKER", "")


def _worker_database_url(base: str, worker: str) -> str:
    """The test database of this process: ``base`` itself in a plain run,
    ``<name>_<worker>`` under pytest-xdist."""
    if not worker:
        return base
    url = make_url(base)
    return url.set(database=f"{url.database}_{worker}").render_as_string(
        hide_password=False
    )


TEST_DATABASE_URL = _worker_database_url(_BASE_TEST_DATABASE_URL, _XDIST_WORKER)
# Databases this process already created (xdist: its own one at most).
_ready_databases: set[str] = set()


async def _ensure_worker_database() -> None:
    """Create this worker's database once per process (xdist only); the
    plain run keeps using the database the environment provides."""
    if not _XDIST_WORKER:
        return
    url = make_url(TEST_DATABASE_URL)
    if url.database in _ready_databases:
        return
    admin = create_async_engine(
        url.set(database="postgres"), isolation_level="AUTOCOMMIT"
    )
    try:
        async with admin.connect() as conn:
            exists = await conn.exec_driver_sql(
                "SELECT 1 FROM pg_database WHERE datname = %(name)s",
                {"name": url.database},
            )
            if exists.scalar() is None:
                await conn.exec_driver_sql(f'CREATE DATABASE "{url.database}"')
    finally:
        await admin.dispose()
    _ready_databases.add(str(url.database))


STRICT_INTEGRATION_DB = os.environ.get(
    "STRICT_INTEGRATION_DB", "0"
).strip().lower() in {"1", "true", "yes", "on"}


@pytest_asyncio.fixture
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    """A real async session on a freshly-created schema (clean slate per test)."""
    # The application's session settings (``jit=off``): the tests run the
    # statements as production runs them.
    engine = create_async_engine(
        TEST_DATABASE_URL, echo=False, connect_args={"options": SESSION_OPTIONS}
    )
    # DROP SCHEMA … CASCADE rather than metadata.drop_all: the models have a
    # circular FK (users ↔ price_groups) that drop_all cannot topologically sort.
    try:
        await _ensure_worker_database()
        # Autocommit: each statement commits and frees its locks. In a single
        # transaction the whole schema's locks were held at once, and several
        # xdist workers together ran out of the server's lock table
        # (max_locks_per_transaction).
        async with engine.connect() as raw:
            conn = await raw.execution_options(isolation_level="AUTOCOMMIT")
            await conn.exec_driver_sql("DROP SCHEMA public CASCADE")
            await conn.exec_driver_sql("CREATE SCHEMA public")
            await conn.run_sync(SQLModel.metadata.create_all)
            # Objects the migrations create beside the tables (search).
            for statement in SEARCH_SQL_SETUP:
                await conn.exec_driver_sql(statement)
    except (OperationalError, InterfaceError, OSError) as exc:
        # No reachable test database (e.g. a local run without the stack up).
        # Skip by default so the unit suite stays runnable everywhere.
        # In CI, enable STRICT_INTEGRATION_DB=1 to fail hard instead of skipping.
        await engine.dispose()
        if STRICT_INTEGRATION_DB:
            pytest.fail(f"integration test database unavailable: {exc}")
        pytest.skip(f"integration test database unavailable: {exc}")
    try:
        async with AsyncSession(engine) as session:
            yield session
    finally:
        await engine.dispose()


@pytest.fixture
def freeze_departure_clock(
    monkeypatch: pytest.MonkeyPatch,
) -> Callable[[datetime], None]:
    """Pin the clock of the grouped departures (``departure.crud.utcnow`` and
    every module that imported it by name) to a fixed instant.

    Tests written around a fixed date (cutoffs ``NOW + n days``) otherwise
    break once the real date passes them: the next open departure and the
    reminders still to come are decided against the real clock.
    """
    from app.api.routes import admin_grouped_departures
    from app.features.departure import crud, reception, services

    def freeze(now: datetime) -> None:
        for module in (crud, services, reception, admin_grouped_departures):
            monkeypatch.setattr(module, "utcnow", lambda: now)

    return freeze
