# web: Thumbflow UI

React + Vite + TypeScript (strict), pnpm, D3 modules for charts, hand-written SVG for the map, plain CSS custom
properties. No component library, no Tailwind. Visual language: `docs/04-ui-spec.md`. Data formats: `docs/02-contracts.md`
sections 9 to 12.

| Command | What |
|---|---|
| `pnpm dev` | dev server; runs in fixture mode (`.env.development`), so it works offline |
| `pnpm lint` / `pnpm typecheck` / `pnpm test` | eslint (zero warnings), `tsc -b`, Vitest |
| `pnpm build` | production bundle in `dist/` (no fixtures, no `config.json`, no `build.json`) |
| `pnpm e2e` | Playwright smoke tests against `vite preview` of a fixture build (`dist-fixture/`) |
| `pnpm screenshots` | the same fixture build, writes PNGs to `docs/evidence/phase-5/ui/` |
| `pnpm fixture` | regenerates the synthetic run in `src/fixtures/site/` (seeded, deterministic) |

## Sources

`PipelineSource` has two adapters. `ReplaySource` plays `runs/<run_id>/timeline.json` (+ `images.csv`) on a clock
(1x, 4x, 10x, 30x). `LiveSource` polls `GET /api/v1/stats` every 2 s and subscribes to the WebSocket `firehose` topic
(URLs from `/config.json`). Every screen reads a `PipelineState` and cannot tell which one feeds it.

## URL parameters

`?replay=<run_id>` play a recorded run, `?speed=10`, `?present=1` presentation mode (dark, larger type),
`?run=<run_id>` on `/upload` tags audience uploads with a run id (what the QR code encodes).

## Fixture

`fixture-e2-burst` is synthetic and says so everywhere it appears (config `env: fixture`, `params.fixture: true`, a
banner on its Lab page). It is served at the site root only in dev and in `--mode fixture` builds, never in production.

## Deployed files

The site bucket holds the bundle (this workflow: `.github/workflows/web.yml`), `config.json` (Terraform) and
`build.json` (`deploy-worker.yml`). `/runs/*` comes from the runs bucket, `/api/*` from API Gateway, both same-origin.
