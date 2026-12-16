### Removed

- Backend image: FastAPI's `standard` extra is no longer installed; the
  backend declares what it uses of it (`uvicorn[standard]`, which the
  entrypoint runs with uvloop and httptools, python-multipart,
  email-validator, jinja2, pydantic-settings). Gone from the image, none of
  them used: `httpx` 0.x and httpcore (the app, Anthropic's SDK and the test
  client use `httpx2`), fastapi-cli with typer and rich, pydantic-extra-types,
  the OpenTelemetry SDK and OTLP exporter with protobuf and requests; 21
  packages in all.
