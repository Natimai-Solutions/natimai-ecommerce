### Fixed

- Outbox health checker: the container never started. Its compose command
  (`python -m app.outbox.health_scheduler`) was handed to the image's
  entrypoint, which rejected it (« Unknown command: python ») and exited;
  the container crash-looped, Docker reported it unhealthy while it
  restarted, and the autoheal restarted it again every 5 minutes. The
  command now goes through the entrypoint's `run` (unprivileged user), in
  `docker-compose.prod.yml` and `docker-compose.health.yml`; a test checks
  that every backend service's compose command is one the entrypoint knows.
- Outbox health checker: the container's healthcheck only tells whether the
  scheduler loop is alive: a heartbeat file written after every cycle,
  read by a standard-library script (`app/outbox/heartbeat.py`) instead of
  re-running the whole outbox check, with the application imported, under
  the container's 0.2 CPU / 256 MB. An unwell outbox (Redis or database
  down) is still posted to `ALERT_WEBHOOK_URL` on every status change;
  restarting the container would not fix it.
- Outbox health check: it no longer always answers « error ». It read an
  attribute arq's Redis client no longer has, and read queued jobs as
  hashes when arq stores strings; it now finds outbox jobs by key name, and
  closes its Redis connection after each run (it leaked one every 5
  minutes).
- Outbox health check: an event the poller has just marked RUNNING (being
  enqueued) is no longer put back to PENDING as a « missing job », which
  would have delivered it twice; only events RUNNING for longer than the
  poller's own stale window are, counted as an attempt and abandoned past
  the maximum like the poller does. A queued job retried long after its
  event is no longer reported as orphaned.
