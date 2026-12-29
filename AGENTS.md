# Working on Canon

Read [architecture](docs/architecture.md) and the [Smelt skill](.agents/skills/smelt/SKILL.md).
Install the locked environment with `uv sync --locked --all-extras`.

- Keep the core usable by headless workers. Put optional framework imports in their integration.
- Follow the pinned house policy. Inspect a file with `uv run --frozen smelt context PATH`.
  Run `uv run --frozen smelt check --changed` after edits and `--staged` before committing.
  Run a full check after policy changes. Fix findings without weakening rules.
- Run Ruff check and format, ty, strict Pyright and the affected pytest suites.
- Change generators and their templates together. Test generated clients as independent consumers.
- Keep the Smelt CLI, shared policy and repository skill at the same version. Verify with
  `uv run --frozen smelt policy check --active`. Refresh the base with `smelt policy sync`
  and the bundled skill with `smelt skill install --force` through the locked environment.
