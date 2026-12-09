### Fixed

- Production: uploads to the media library regularly ended as a `502` (shown
  as a CORS error by the browser). Each API container ran 4 Uvicorn workers of
  about 230 MB in a 1 GB limit, and encoding one image added up to 460 MB, so
  the kernel killed a worker — with every request it was serving. Now:
  - the image is decoded once: a JPEG straight at the largest size produced
    (1/2, 1/4 or 1/8), rotated in place, each width made from the previous
    one — the peak for a 40-megapixel JPEG drops from 458 MB to about 30 MB
    (80 MB when rotated), 506 MB to 350 MB for a PNG;
  - one image is encoded at a time per worker;
  - the production compose file runs 2 workers per replica (`API_WORKERS`,
    2 replicas, 1 CPU each) and gives each replica 1.5 GB.
- Proxy and API agree on idle connections: Uvicorn closed them after 5 s
  while Caddy kept them pooled for 2 min, a window in which a request with a
  body could be sent on a closed connection and not replayed. Uvicorn now
  keeps them 75 s (`KEEP_ALIVE_TIMEOUT`) and Caddy 30 s.
