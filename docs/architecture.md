# Architecture and development

Canon exposes a class-based application API. The CLI, servers, checks and SDK
generators share the same method definitions. [Smelt](../smelt.yml) keeps the
libraries of the optional extras inside `canon.integrations`.

## Execution

1. A binding decorator attaches metadata to a Python method. `Application`
   collects explicit components. It follows references to gates and error
   contracts without scanning modules.
2. On first use, `Application.plan` validates signatures, transport combinations,
   access paths, the Dishka graph and worker schedules. This step supports
   offline contract export without reading settings or opening resources.
3. `app.open()` creates a fresh runtime. Integrations install observers and own
   resources. Startup and lifespan hooks enter in registration order. Cleanup
   runs in reverse order.
4. Adapters decode inputs and call the same execution layer. Observers track
   each operation. Request scope encloses checks, handlers and return validation.
   A stream releases the admission scope before reading events.
5. The supervisor bounds consumer concurrency, waits for shutdown and drains work.
   Applications own durable state, retry policy and external coordination.

| Package | Responsibility |
| --- | --- |
| `canon` | Public composition, injection, lifecycle and access declarations |
| `canon.methods` | Compile feature methods and gate expressions |
| `canon.di` | Validate lifetimes and construct Dishka containers |
| `canon.execution` | Admission, invocation, cancellation, deadlines and errors |
| `canon.workers` | Discover and supervise jobs |
| `canon.integrations` | Optional adapters and infrastructure |
| `canon.contracts` | Versioned public schemas and transport documents |
| `canon.generation` | Shared SDK plan and language emitters |
| `canon.checks` | Application-aware static diagnostics |
| `canon.cli` | Import targets, run processes and manage artifacts |

## Local checks

Use Python 3.14, Node 24, pnpm and uv. See [the working agreement](../AGENTS.md).

```console
uv sync --locked --all-extras
pnpm install --frozen-lockfile
uv run --frozen pre-commit install --config .pre-commit-config.yml
uv run --frozen smelt style sync --check --active
uv run --frozen smelt check
uv run --frozen ruff check
uv run --frozen ruff format --check
uv run --frozen ty check
uv run --frozen pyright
uv run --frozen pytest --cov
uv run --frozen canon check --require-complete
pnpm run format:check
pnpm test
uv build
```

`pnpm test` compiles the browser transports, runs Node tests and checks both
generated SDKs in a temporary directory. The consumer suite type-checks Python
usage with ty and Pyright and exercises a TypeScript client against a loopback
Uvicorn server. The pytest suites cover the Python client, independent application
lifetimes and protocol behavior.

Change generators and transport sources together. Use `canon generate --check`
to detect drift. Keep optional imports in the integration that owns them.
Check the installed wheel without any of the backend dependencies.

```console
uv run --frozen canon export api -o build/canon.json
uv run --isolated --no-project --with <wheel> python -I tests/installed.py build/canon.json
```
