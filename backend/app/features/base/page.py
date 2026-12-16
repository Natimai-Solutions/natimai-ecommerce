"""One page of a list: the rows asked for and how many match in all.

Every list envelope ``{data, count}`` subclasses :class:`Page` once per
resource, so its OpenAPI component keeps its own name::

    class AdminOrdersPage(Page[AdminOrderListItem]):
        pass  # its docstring becomes the schema's description

A bare ``Page[AdminOrderListItem]`` as a response model would be published
as ``Page_AdminOrderListItem_``, and the generated types would change name.
Extra fields (filters offered, counters) go on the subclass.
"""

from typing import Generic, TypeVar

from pydantic import BaseModel, ConfigDict

T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    """The rows of one page and the number of rows the filters match, all
    pages together. Both fields are required, in the request and in the
    response schema alike: the generated types never make them optional."""

    # ``{"data": [<ORM rows>], "count": n}`` validates as is.
    model_config = ConfigDict(from_attributes=True)

    data: list[T]
    count: int


__all__ = ["Page"]
