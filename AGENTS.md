# Working on Canon

Read [architecture](docs/architecture.md) and the [Smelt skill](.agents/skills/smelt/SKILL.md).
Install dependencies with `uv sync --locked --all-extras` and `pnpm install --frozen-lockfile`.

- Keep the core usable by headless workers. Put optional framework imports in their integration.
- Follow the pinned House Style. Inspect a file with `uv run --frozen smelt context PATH`.
  Run `uv run --frozen smelt check --changed` after edits and `--staged` before committing.
  Fix findings without weakening rules.
- Run Ruff check and format, ty, strict Pyright and the affected pytest suites.
- Change generators and templates together. Use `pnpm test` to check generated consumers.
  Run `pnpm run format:check` for TypeScript changes.
- Keep the Smelt CLI, style, rule pack and skill at the same version. Verify with
  `uv run --frozen smelt style sync --check --active` and `smelt extensions check`. Refresh them
  in the locked environment with `smelt style sync`, `smelt extensions sync` and
  `smelt skill install --force`.
