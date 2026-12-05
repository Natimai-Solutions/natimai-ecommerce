### Fixed

- Outbox health checker: the container no longer turns « unhealthy » a few
  minutes after every start, restarted by the autoheal every 5 minutes. Its
  Docker healthcheck re-ran the outbox check, which always failed (it read
  an attribute arq's Redis client no longer has, and read queued jobs as
  hashes when arq stores strings). The check now finds outbox jobs by key
  name and closes its Redis connection after each run (it leaked one every
  5 minutes). The container's healthcheck only tells whether the scheduler
  loop is alive: a heartbeat file written after every cycle, read by a
  standard-library script (`app/outbox/heartbeat.py`) that no longer imports
  the whole application under the container's 0.2 CPU / 256 MB. An unwell
  outbox (Redis or database down) is still posted to `ALERT_WEBHOOK_URL` on
  every status change; restarting the container never fixed it.
- Outbox health checker: an event the poller has just marked RUNNING (being
  enqueued) is no longer put back to PENDING as a « missing job », which
  would have delivered it twice; only events RUNNING for longer than the
  poller's own stale window are, counted as an attempt and abandoned past
  the maximum like the poller does. A queued job retried long after its
  event is no longer reported as orphaned.
