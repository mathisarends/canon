# Browserplane in four processes

Run the following commands from the repository root in separate terminals after
`uv sync --locked --all-extras`.

| Process | Command | Responsibility |
| --- | --- | --- |
| [API](api.py) | `uv run --frozen canon serve api` | Submit, read, cancel and watch runs |
| [Runner](runner.py) | `uv run --frozen canon run runner` | Claim work, renew leases and record results |
| [Scheduler](scheduler.py) | `uv run --frozen canon run scheduler` | Return expired claims to the queue |
| [Browser](browser.py) | `uv run --frozen canon serve browser --port 8001` | Simulate browser work behind a separate HTTP service |

The API and runner suffice for the `echo` agent. The `browser` agent makes a real
HTTP call to the demo browser service. The service formats the submitted host and
instruction locally. It never navigates to the supplied URL or starts Chromium.

## Submit a run

Run this script with `uv run --frozen python demo.py` or use [the API docs](http://127.0.0.1:8000/docs).

```python
from uuid import uuid4

import httpx

owner = str(uuid4())
with httpx.Client(base_url="http://127.0.0.1:8000", timeout=60) as client:
    response = client.post(
        "/agent-runs",
        json={
            "owner_id": owner,
            "agent": "browser",
            "start_url": "https://example.org",
            "instruction": "title",
        },
    )
    response.raise_for_status()
    path = "/agent-runs/" + response.json()["run_id"]
    query = {"owner_id": owner}
    with client.stream("GET", path + "/events", params=query) as events:
        for line in events.iter_lines():
            if line.startswith("data:"):
                print(line)
    print(client.get(path, params=query).json())
```

Expect `queued`, `running` and `succeeded` followed by `example.org: title`.
Use `DELETE /agent-runs/{run_id}?owner_id=...` to cancel an active run.
Closing a subscription leaves the run alone. This public demo trusts the supplied
owner ID. Add authentication before accepting requests from other users.

## Inspect persistence

The processes share the SQLite file `browserplane.sqlite3`. Each owns its engine,
container and hooks. [Settings](settings.py) read environment variables at startup.
Use one `BROWSERPLANE_DATABASE_URL` across processes. Set
`BROWSERPLANE_MAX_CONCURRENT_RUNS`, `BROWSERPLANE_LEASE_DURATION` (for example
`PT30S`), `BROWSERPLANE_POLL_INTERVAL` and `BROWSERPLANE_BROWSER_URL` as needed.

Stop the runner, submit an `echo` run and restart the API. Read the pending run,
then start the runner. [The queue](queue.py) claims work atomically. Each claim has
an ID and deadline. Completion checks both, so a late worker cannot overwrite a
newer result. External actions still need application-level idempotency.

Supply `after` to the events endpoint to read changes after a stored event ID.
The example owns this cursor. See the [API tests](../../tests/test_browserplane_api.py)
and [competing worker tests](../../tests/test_browserplane_workers.py).
