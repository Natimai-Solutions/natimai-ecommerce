import dataclasses
import sys
from collections.abc import AsyncGenerator, Generator
from typing import Any

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.db import engine
from app.main import app
from app.tests.utils.fake_arq import FakeArqRedis
from app.tests.utils.user import authentication_token_from_email
from app.tests.utils.utils import get_superuser_token_headers


@pytest.fixture(scope="session")
def anyio_backend() -> str:
    """The event loop of the ``@pytest.mark.anyio`` tests: asyncio only (the
    application's database driver and Redis client run on it)."""
    return "asyncio"


@pytest.fixture
def no_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """No rate limit: every hit is under its limit, without Redis.

    Patches ``hit_rate_limit`` where the limiter looks it up
    (``rate_limited`` routes) and in every module that imported it by name.
    """
    from app.core import rate_limit

    original = rate_limit.hit_rate_limit

    async def never(*_args: Any, **_kwargs: Any) -> bool:
        return False

    for name, module in list(sys.modules.items()):
        if (
            name.startswith("app.")
            and getattr(module, "hit_rate_limit", None) is original
        ):
            monkeypatch.setattr(module, "hit_rate_limit", never)


@pytest.fixture(scope="session", autouse=True)
def _generous_login_throttle() -> Generator[None, None, None]:
    """The per-IP login throttle (Redis) would count every login the suite
    makes from the test client's single address. The tests of the throttle
    use their own keys or mock it; everything else logs in freely."""
    previous = settings.LOGIN_RATE_LIMIT_ATTEMPTS
    settings.LOGIN_RATE_LIMIT_ATTEMPTS = 100_000
    yield
    settings.LOGIN_RATE_LIMIT_ATTEMPTS = previous


@pytest.fixture(autouse=True)
def arq_queue(monkeypatch: pytest.MonkeyPatch) -> FakeArqRedis:
    """Every job enqueued through ``enqueue_with_dedup`` lands here, not in Redis.

    Admin routes schedule a storefront price refresh after a rate or margin
    change; without this the suite would need a Redis server (or wait for the
    connection retries of the best-effort trigger).
    """
    fake = FakeArqRedis()

    async def _pool() -> FakeArqRedis:
        return fake

    monkeypatch.setattr("app.core.arq_pool.get_redis_pool", _pool)
    return fake


@pytest.fixture(autouse=True)
def _fresh_module_switches(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> Generator[None, None, None]:
    """Module switches are cached per process: never carry one across tests.

    Outside the integration suite the database is usually a stand-in (a mock
    session, a namespace): every module reads as on there, as in a full shop.
    The integration tests read the real switches.
    """
    from app.features.system import modules

    modules.invalidate_cache()
    if "/integration/" not in str(request.node.path).replace("\\", "/"):

        async def _all_on(_session: object) -> dict[str, bool]:
            return {spec.key: True for spec in modules.MODULES}

        monkeypatch.setattr(modules, "stored_switches", _all_on)
    yield
    modules.invalidate_cache()


@pytest.fixture(autouse=True)
def _fresh_runtime_settings(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> Generator[None, None, None]:
    """Runtime settings: no snapshot carried across tests, no Redis.

    Outside the integration suite the database is a stand-in: no row is
    stored, every setting reads its environment value or default (so
    ``monkeypatch.setattr(settings, …)`` keeps working). The integration
    tests read the real table, without cache (a row a test inserts is seen
    at once).
    """
    from app.core import runtime_settings

    async def _no_redis() -> None:
        return None

    monkeypatch.setattr(runtime_settings, "_remote_version", _no_redis)
    monkeypatch.setattr(runtime_settings, "bump_version", _no_redis)
    monkeypatch.setattr(runtime_settings, "CACHE_TTL_SECONDS", 0.0)
    runtime_settings.invalidate_cache()
    if "/integration/" not in str(request.node.path).replace("\\", "/"):

        async def _no_rows(_session: object) -> dict[str, str]:
            return {}

        monkeypatch.setattr(runtime_settings, "_load_rows", _no_rows)
    yield
    runtime_settings.invalidate_cache()


@pytest.fixture(autouse=True)
def _price_rounding_off_by_default(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rounding of computed prices: off unless a test says otherwise.

    The shop ships with ``pricing_rounding_step`` = 100 (rounded up). The
    price-formula tests assert exact amounts (163 754 F, not 163 800 F), so
    for them the setting's *default* is "0": the spec in the registry is
    swapped, which covers unit tests (no row, the default applies) and
    integration tests reading the real table (no row, same default; a row a
    test stores still wins). The rounding itself is tested in
    ``test_price_rounding.py`` (unit and integration), which stores the step
    it needs or opts out with ``@pytest.mark.shipped_price_rounding`` to get
    the shipped default.
    """
    if request.node.get_closest_marker("shipped_price_rounding"):
        return
    from app.core import runtime_settings
    from app.features.product.services.pricing_parameters import ROUNDING_STEP_KEY

    spec = runtime_settings.require_spec(ROUNDING_STEP_KEY)
    monkeypatch.setitem(
        runtime_settings._REGISTRY,
        ROUNDING_STEP_KEY,
        dataclasses.replace(spec, default="0"),
    )


# Long-lived fixtures run on a loop of their own scope (the suite's default
# loop scope is "function").
@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSession(engine) as session:
        yield session
        await session.rollback()


@pytest.fixture(scope="module")
def client() -> Generator[TestClient, None, None]:
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def superuser_token_headers(client: TestClient) -> dict[str, str]:
    return get_superuser_token_headers(client)


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def normal_user_token_headers(
    client: TestClient, db: AsyncSession
) -> dict[str, str]:
    return await authentication_token_from_email(
        client=client, email=settings.EMAIL_TEST_USER, db=db
    )
