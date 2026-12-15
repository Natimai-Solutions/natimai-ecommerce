### Changed

- Backend error monitoring: `sentry-sdk` 3.1 (was 2.75), without the
  `fastapi` extra, which 3.x drops (the FastAPI, Starlette, SQLAlchemy, Redis,
  ARQ, httpx2, aiohttp, boto3 and Anthropic integrations still enable
  themselves). 3.x removes `send_default_pii` and `include_local_variables`
  and collects personal data by default; the backend now turns each category
  off through `data_collection`: no user or IP, no cookies, no incoming or
  outgoing HTTP body (3.x newly records the bodies of outgoing calls), no AI
  prompt or answer, no SQL or Redis parameters, no job arguments, no local
  variables; the client-address headers and query parameters stay filtered.
  The standard logging integration, no longer on by default, is listed so a
  record logged at ERROR still becomes an event (INFO and WARNING records stay
  breadcrumbs); 3.x's Sentry Logs are not sent. A test checks what an event
  carries.
