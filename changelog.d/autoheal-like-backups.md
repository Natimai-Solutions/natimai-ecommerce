### Changed

- Unhealthy-container restart (`scripts/ops/restart-unhealthy.sh`): installed
  like the nightly backup, one line in the repository owner's crontab
  (`scripts/ops/ecommerce-autoheal.cron` now shows that line, no more
  `/etc/cron.d` file), logging to `logs/autoheal.log` and counting under
  `logs/`. `ALERT_WEBHOOK_URL` and `COMPOSE_PROJECT_NAME` are read from the
  root `.env` when the environment does not set them (only those keys; the
  file is never executed), so the webhook is configured once. The nightly
  backup reads `ALERT_WEBHOOK_URL` the same way (`scripts/lib/dotenv.sh`).

### Fixed

- Unhealthy-container restart: past `MAX_RESTARTS_PER_HOUR`, the
  « intervention nécessaire » alert is posted once per container and hour,
  not every 5 minutes. The former `/etc/cron.d` line logged to
  `/var/log/ecommerce-autoheal.log`, which the deploy user cannot create:
  cron failed before running the script, without any alert.
