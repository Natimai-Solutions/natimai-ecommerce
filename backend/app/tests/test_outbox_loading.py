"""Outbox: the handlers are found at start-up, and the key that makes a
handler run once per event is stable."""

from app.features.order.services.status import EVENT_ORDER_STATUS_CHANGED
from app.outbox.consumer import build_outbox_consumer_key
from app.outbox.loader import load_handlers
from app.outbox.registry import outbox_registry


def test_the_consumer_key_is_the_same_for_the_same_event_and_handler() -> None:
    first = build_outbox_consumer_key("evt-1", "app.handlers.order:send_email")
    again = build_outbox_consumer_key("evt-1", "app.handlers.order:send_email")

    assert first == again
    assert first == "outbox:consumer:processed:evt-1:app.handlers.order:send_email"
    assert first != build_outbox_consumer_key("evt-2", "app.handlers.order:send_email")


def test_loading_registers_the_handlers_of_app_handlers() -> None:
    load_handlers()

    handlers = outbox_registry.get_handlers(EVENT_ORDER_STATUS_CHANGED)
    assert any(h.__module__ == "app.handlers.order" for h in handlers)
    # Loading again (the API and the worker both do) registers nothing twice.
    load_handlers()
    assert outbox_registry.get_handlers(EVENT_ORDER_STATUS_CHANGED) == handlers
