### Fixed

- `scripts/deploy/edge.sh`: the direct path's certificate check failed on a
  server whose `date` is BusyBox's (Alpine Linux), which cannot read the date
  `openssl x509 -enddate` gives: the certificate was reported as expiring in
  a negative number of days and the direct path as down. The 21-day threshold
  is now tested by `openssl x509 -checkend`, and the days left come from the
  ISO form of the date (`-dateopt iso_8601`) when `date` refuses the other;
  the expiry date is shown as is.
