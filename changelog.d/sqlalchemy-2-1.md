### Changed

- Backend: SQLAlchemy 2.1 (was 2.0), still declared with its `asyncio` extra,
  the only one that brings greenlet from 2.1 on, and capped below 2.2 (the cap
  sqlmodel declares). The storefront search's DISTINCT ON (grouped offers,
  brand name keys) goes through `postgresql.distinct_on`, the form 2.1 keeps;
  the former `select().distinct(<expression>)` is deprecated.
