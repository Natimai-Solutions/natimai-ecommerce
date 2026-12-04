### Fixed

- Image builds: the cached « apt/apk upgrade » layer is renewed every hour
  (`SECURITY_UPDATES_DATE` is now the UTC hour), not once a day. A Debian
  OpenSSL fix published during the day stayed out of the API image until the
  next day — the morning's layer was reused — and Trivy failed every PR in the
  meantime.
