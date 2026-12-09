"""Back-office team roles (chantier accueil et messagerie, lot ROLE).

A superuser does everything. A team member who is not one has a
``staff_role`` that opens a few screens, by an explicit allow-list (a route
that does not name the role refuses it):

==================  =========================================  ===========
Role                Messaging channels                         Other
==================  =========================================  ===========
customer_service    customer service, technical support        orders (read),
                                                               returns (decide)
sales               sales                                      orders (read),
                                                               quote requests
preparer            —                                          shipping, stock,
                                                               returns (receive)
accountant          —                                          payments,
                                                               invoices,
                                                               returns (read)
writer              —                                          blog articles
                                                               (own drafts)
editor              —                                          blog articles
                                                               (review, publish)
==================  =========================================  ===========

The two editorial roles (« Rédacteur », « Responsable éditorial », blog
« Conseils », lot 1) also read the media library and upload to it (blog and
page images only, never a delete) and search the products and configurations
an article cites; they never see an order.

No role ever sees costs, supplier prices or margins (only superusers reveal
the internal fields), refunds, settings or suppliers. A team member signs in
to the back-office like a superuser: two-factor authentication, admin
network, admin origin, audit of the sign-ins.
"""

from __future__ import annotations

from typing import Any

from app.features.messaging.models import CHANNELS

#: Every team role and the messaging channels it works on (none for the
#: roles that do not answer customers).
STAFF_ROLES: dict[str, tuple[str, ...]] = {
    "customer_service": ("customer_service", "technical"),
    "sales": ("sales",),
    # Rôles fins (§4 of the work plan, grid validated on 19/11/2026).
    "preparer": (),
    "accountant": (),
    # Blog « Conseils » (chantier blog, §8): « Rédacteur », « Responsable
    # éditorial ».
    "writer": (),
    "editor": (),
}
#: The roles that answer customers in the messaging.
MESSAGING_ROLES: tuple[str, ...] = ("customer_service", "sales")
#: The roles that read orders (every role but the editorial ones).
ORDER_READER_ROLES: tuple[str, ...] = (
    "customer_service",
    "sales",
    "preparer",
    "accountant",
)
#: The roles that read the returns (chantier « Retours », lot 3): the
#: customer service decides, the preparer receives, the accountant refunds.
RETURNS_READER_ROLES: tuple[str, ...] = ("customer_service", "preparer", "accountant")
#: The editorial roles of the blog.
EDITORIAL_ROLES: tuple[str, ...] = ("writer", "editor")


def is_back_office(user: Any) -> bool:
    """A superuser or a team member with a role."""
    return bool(getattr(user, "is_superuser", False)) or (
        getattr(user, "staff_role", None) in STAFF_ROLES
    )


def staff_channels(user: Any) -> tuple[str, ...]:
    """The messaging channels a back-office user works on."""
    if getattr(user, "is_superuser", False):
        return CHANNELS
    return STAFF_ROLES.get(getattr(user, "staff_role", None) or "", ())


def has_role(user: Any, *roles: str) -> bool:
    """A superuser, or a team member with one of ``roles``."""
    return bool(getattr(user, "is_superuser", False)) or (
        getattr(user, "staff_role", None) in roles
    )


__all__ = [
    "EDITORIAL_ROLES",
    "MESSAGING_ROLES",
    "ORDER_READER_ROLES",
    "RETURNS_READER_ROLES",
    "STAFF_ROLES",
    "has_role",
    "is_back_office",
    "staff_channels",
]
