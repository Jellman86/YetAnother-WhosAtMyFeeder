- **The old diagnostics workspace routes are deprecated.** `GET /api/diagnostics/workspace`,
  `POST /api/diagnostics/clear`, `POST /api/diagnostics/dismissals` and
  `POST /api/diagnostics/dismissals/restore` keep working for now and are marked deprecated in
  [docs/api.md](docs/api.md). Use `/api/diagnostics/errors` and `/health` instead.
