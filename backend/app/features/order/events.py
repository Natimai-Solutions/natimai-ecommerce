"""Outbox events the order feature publishes."""

#: Published by the checkout once the order is written (``place_order``);
#: app/handlers/order.py sends the « Commande reçue » e-mail from it.
EVENT_ORDER_CREATED = "order.created"
