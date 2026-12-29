# Logging and telemetry

Use logging in a command, migration or worker with the standard library.
The optional `logging` extra adds structlog support.

```python
import logging

from canon.integrations.logging import LogFormat, Logging
from canon.logging import log_context

logs = Logging(level=logging.INFO, format=LogFormat.JSON)

with logs.activate("migration"), log_context(run_id=42):
    logging.getLogger(__name__).info("migration.started")
```

## Application logging

```python
from canon import Application
from canon.integrations.telemetry import Telemetry

app = Application(
    Logging(exclude_success=[Health.ready, Health.live]),
    Telemetry(),
    Health,
    AgentRuns,
    name="browser-backend",
)
```

The last example assumes the features' dependencies are available. See the
[API composition](../examples/browserplane/api.py) for a complete application.
Logging emits a single outcome for a method or job. Successful calls log at INFO,
background work at DEBUG and denials at WARNING. Excluding a method by reference
still retains failures. Nested `log_context` blocks restore the outer values.

## Secrets

Keep sensitive data out of log arguments. Declare settings credentials as
`SecretStr` or `SecretBytes`. Register externally loaded secrets while logging is
active or provide a callable returning an iterable of secret objects.

```python
import re

from pydantic import SecretStr

from canon.integrations.logging import Redaction
from canon.logging import register_secrets

loaded: list[SecretStr] = []
logs = Logging(
    redaction=Redaction(
        secret_source=lambda: loaded,
        patterns=(re.compile(r"demo-token-[a-z0-9]+"),),
    )
)

with logs.activate("migration"):
    register_secrets(SecretStr("temporary-value"))
    logging.getLogger("migration").info("prepared")
```

The adapter masks sensitive keys and registered values. It omits application
arguments, request bodies and event payloads from operation records. Redaction
cannot discover arbitrary secrets embedded in unrelated text.

## OpenTelemetry

Install the `telemetry` extra and configure an OpenTelemetry SDK with the exporter
of your choice. `Telemetry()` uses the configured tracer and meter providers.
Pass explicit providers for tests or isolated applications.

```python
telemetry = Telemetry(tracer_provider=traces, meter_provider=metrics)
```

Application startup, shutdown, method and worker spans carry service, operation
and transport attributes. The database integration records `database.query`.
Register `HttpClient(base_url=...)` from `canon.integrations.httpx` and inject
`httpx.AsyncClient` to reuse a pool and record `http.client` spans. Spans omit
SQL text, parameter values and request URLs.
`canon.operations` counts outcomes. `canon.duration` records seconds.
Use native OpenTelemetry APIs for custom spans inside application services.
