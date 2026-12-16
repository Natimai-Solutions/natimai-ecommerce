### Changed

- Backend HTTP client: the app's outbound calls (OAuth, captcha, Mailgun,
  Slack, PayPal, PayZen, supplier file feeds, the SSRF-guarded transport) use
  `httpx2` instead of `httpx`, the client FastAPI's test client and the
  Anthropic SDK already use. TLS certificates are now checked against the
  system store (truststore), so the backend image installs `ca-certificates`
  explicitly; `SSL_CERT_FILE` / `SSL_CERT_DIR` still override it.
