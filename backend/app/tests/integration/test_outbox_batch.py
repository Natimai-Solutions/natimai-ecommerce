"""The one-shot poller delivers a whole batch, not only its first event."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.outbox.models import OutboxEvent
from app.outbox.poller import OutboxPoller


async def _handler(_payload: dict[str, object]) -> None:
    return None


@pytest.mark.asyncio
async def test_a_batch_delivers_every_due_event(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    due = datetime.now(UTC) - timedelta(seconds=1)
    events = [
        OutboxEvent(type="return.requested", payload={"n": n}, next_run_at=due)
        for n in range(3)
    ]
    db_session.add_all(events)
    ids = [event.id for event in events]
    await db_session.commit()

    pool = Mock(enqueue_job=AsyncMock(return_value=None))
    monkeypatch.setattr("app.outbox.poller.get_arq_pool", AsyncMock(return_value=pool))
    monkeypatch.setattr(
        "app.outbox.poller.outbox_registry.get_handlers",
        Mock(return_value=[_handler]),
    )

    processed = await OutboxPoller().process_pending_events(db_session)

    assert processed == 3
    assert pool.enqueue_job.await_count == 3
    db_session.expire_all()
    for event_id in ids:
        event = await db_session.get(OutboxEvent, event_id)
        assert event is not None and event.status == "DONE"
