### Fixed

- Production: uploads to the media library regularly ended as a `502` (shown
  as a CORS error by the browser). Each API container ran 4 Uvicorn workers of
  about 230 MB in a 1 GB limit, so encoding one image pushed it over and the
  kernel killed a worker — with every request it was serving. The production
  compose file now runs 2 workers per replica (`API_WORKERS`, 2 replicas).
- Proxy and API agree on idle connections: Uvicorn closed them after 5 s
  while Caddy kept them pooled for 2 min, a window in which a request with a
  body could be sent on a closed connection and not replayed. Uvicorn now
  keeps them 75 s (`KEEP_ALIVE_TIMEOUT`) and Caddy 30 s.
