### Fixed

- Proxy and API no longer disagree on idle connections: Uvicorn closed them
  after 5 s while Caddy kept them pooled for 2 min, so a request with a body
  (an upload to the media library) sent on a connection closed at that moment
  could end as a `502` the API never logged. Uvicorn now keeps them 75 s
  (`KEEP_ALIVE_TIMEOUT`) and Caddy 30 s.
