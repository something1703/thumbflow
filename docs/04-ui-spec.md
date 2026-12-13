# 04 — UI specification

The UI is part of the evidence, not decoration. It must (1) **explain** how the pipeline works and (2) **show** how it is doing, live or from a recorded run. It visualises the pipeline; it is not a product.

## 1. Design direction

References: **metro maps, aircraft instrument panels, printed engineering drawings, departure boards.** Not: SaaS dashboards, AI product landing pages.

### Never do this (looks templated or "AI-made")
Purple/blue gradients · glassmorphism/frosted panels · glow, neon, drop shadows · sparkle or robot icons · emoji · rounded "KPI card" grids as the main layout · stock 3D illustrations · marketing copy ("Powered by intelligent scaling") · default Tailwind/shadcn/MUI look · decorative animation · more than one accent colour.

### Do this
- **Paper and ink**: warm off-white background, near-black ink, hairline rules, strict grid.
- **One signal colour** (safety orange) that appears only for things needing attention: scaling activity, draining tasks, DLQ, alarms, the current image. If everything is coloured, nothing is.
- **Monospace, tabular numerals for every number**, so counters don't jitter.
- **Real units everywhere**: `ms`, `MB`, `tasks`, `msg/s`, `s`. Precise, plain copy: "1,204 waiting · oldest 38 s".
- **Motion only where something moves in the system**: dots travel because messages travel; slot fill changes because tasks change state. Speed is tied to real rates.
- **Respect `prefers-reduced-motion`**: replace travelling dots with counters that tick.
- **Colour is never the only signal**: dashed vs solid lines, filled vs outlined slots, labels.

### Tokens (CSS custom properties)

| Token | Light | Dark (projector) |
|---|---|---|
| `--paper` | `#F3F1EC` | `#0F0F0E` |
| `--ink` | `#121212` | `#ECEAE4` |
| `--ink-2` (secondary text) | `#5B5A56` | `#A3A09A` |
| `--rule` (hairlines) | `#D6D2C8` | `#2C2B28` |
| `--panel` (subtle fill) | `#E9E6DF` | `#181816` |
| `--signal` | `#E8590C` | `#FF6B1A` |
| `--ok` (used only in text, sparingly) | `#1E6B45` | `#5BC08A` |

Type: **IBM Plex Sans** (400/500) for labels, **IBM Plex Mono** (400/500) for numbers, IDs, timestamps (both OFL, self-host the font files). Sizes: 12 / 14 / 16 / 20 / 28 / 44 px. Grid: 8 px. Borders 1 px (`--rule`), radius 2 px max. No shadows.

## 2. Information architecture

Top bar (always): project name · region · `LIVE` or `REPLAY <run_id> ×speed` · clock (`T+03:12`) · navigation `1 Map · 2 Upload · 3 Timeline · 4 Lab · 5 Build`.

### Screen 1 — Map (default, `/`)
The architecture drawn as a metro line, left to right:
`Upload API → S3 originals → [GuardDuty] → SQS live → Workers → S3 thumbnails → DynamoDB`
- GuardDuty station appears only when `malware_gate` is on (from `config.json`).
- **DLQ** is a siding branching up from the SQS station, drawn in `--signal` when it has messages.
- **Backfill** is a second, thinner line entering the Workers station from below, with its own queue and DLQ stations.
- Each station shows a live counter beneath its label (`1,204 waiting`, `14 tasks`, `3,418 written`).
- **Travelling dots**: one dot = *k* images, where *k* = `ceil(rate / 20)` so there are never more than ~20 dots per second on screen; legend states *k*.
- **Station click** opens a right-side panel: what the component does (2–3 plain sentences), its **actual configuration** from `config.json` (e.g. visibility timeout 120 s, maxReceiveCount 3, steps +1/+2/+4/+8), and its live numbers. This is how the UI teaches the architecture.
- **AZ split**: the Workers station panel shows tasks per Availability Zone (from task events), so multi-AZ placement is visible.
- **Worker slot grid** under the map: one square per possible task (`max_tasks`): filled = RUNNING, dashed outline = PROVISIONING/PENDING, `--signal` fill = DEACTIVATING/STOPPING (draining), empty = unused. Small text per slot on hover: task short ID, Spot/On-Demand, AZ.
- **Ticker strip** (bottom, mono): last 6 events — scale-out, task started, alarm state changes, DLQ arrivals, deploys.

### Screen 2 — Upload (`/upload`)
- Drop zone (and file picker) + a QR code pointing to this page with `?run=<run_id>` for audience participation.
- After upload, a **journey receipt** (monospace, like a printed ticket) fills in live from WebSocket `image` messages:
  ```
  IMG_2041.jpg · 4.2 MB
  +0.00 s  accepted        presigned POST issued
  +1.84 s  uploaded        S3 originals, version 3f9…
  +2.41 s  scanned         NO_THREATS_FOUND          (gate on only)
  +2.43 s  queued          live lane
  +2.70 s  picked          task 7f3a · arm64 · Spot · ap-south-1b
  +2.89 s  written         6 files · 4.2 MB → 38 KB (−99.1 %)
  +2.91 s  done            end-to-end 1.07 s from upload
  ```
- Below: original vs `md.webp` side by side with dimensions and bytes; a line "Location data in original: yes · in thumbnails: removed" (from `had_gps`).
- Rejected files show the reason code and a plain explanation ("TOO_MANY_PIXELS — 400 MP image refused before decoding").

### Screen 3 — Timeline (`/timeline`, live or replay)
The scaling evidence, all charts sharing one time axis:
1. **Queue depth** — two lines: *real depth* (stats polled every 2 s, solid ink) and *what the autoscaler sees* (CloudWatch 1-min metric, stepped, dashed `--signal`). The gap between them is the scaling delay — label it.
2. **Tasks** — desired (stepped dashed) vs running (solid) vs pending (hatched area).
3. **Latency** — `EndToEndMs` p50/p95 per minute, SLO line.
4. **Outcomes** — stacked thin bars per 10 s: done / rejected / duplicate / error.
- **Event markers** across all charts: alarm → ALARM, scaling action (`+4 → 6 tasks`), task RUNNING, deploy, FIS start/stop. Hovering a marker shows its raw event.
- Replay controls: play/pause, 1× / 4× / 10× / 30×, scrubber, jump to markers. Keyboard: Space, ← →, `[` `]` for speed.

### Screen 4 — Lab (`/lab`)
One page per experiment (E1–E9), laid out like a printed lab report: **Question · Hypothesis · Setup (params table) · Result (the recorded chart) · Numbers (table from `summary.json`) · Conclusion · What we changed because of it**. Each has "Replay this run" → Timeline in replay mode. Content authored as Markdown in `web/src/content/lab/*.md` with front-matter referencing `run_id`s.

### Screen 5 — Build (`/build`)
Proof that what runs is what's in Git:
- Deployed commit SHA → image tag/digest → task definition revision → deployed at → workflow run link (from `build.json`).
- Terraform module diagram (static SVG generated in Phase 5), environment (`dev`/`staging`) and current flags (`scaling_mode`, `malware_gate`, `private_networking`).
- **Deployment strategies**: workers — rolling (last deploy: revision, duration, rollback yes/no); API — canary (last CodeDeploy deployment: version, traffic shift steps, outcome). Links to the E7/E7b replays.
- Cost of the last recorded runs (from `summary.json`): task-seconds, estimated USD, **cost per 1,000 thumbnails**. Explicitly labelled as estimates from published prices in `config.json` (Cost Explorer is not used: daily granularity and per-request cost).

## 3. Data sources (one abstraction, two implementations)

```ts
interface PipelineSource {
  subscribeStats(cb: (s: Stats) => void): Unsubscribe        // 2 s
  subscribeEvents(cb: (e: PipelineEvent) => void): Unsubscribe // image | batch | task | alarm | service
  subscribeImage(id: string, cb: (e: ImageEvent) => void): Unsubscribe
  clock(): { now: number; mode: 'live' | 'replay'; speed: number }
}
```
- `LiveSource`: `GET /api/v1/stats` every 2 s; WebSocket `firehose` + `image:<id>`; reconnect with exponential backoff and a visible "reconnecting" state.
- `ReplaySource`: loads `/runs/<run_id>/timeline.json` (+ `images.csv` lazily), drives the same callbacks from a virtual clock.
- Every component reads only from `PipelineSource`. Nothing calls AWS directly.
- State: a small store (Zustand or `useSyncExternalStore`), no global re-render on every message — batch updates per animation frame.

## 4. Presentation mode
- `?present=1`: type scale ×1.25, hides hover-only details, high-contrast dark theme by default.
- Keys: `1–5` screens, `R` replay picker, `Space` pause, `D` dark/light, `F` hide chrome.
- Works fully offline in replay mode if the run files are cached (service worker optional) — the venue Wi-Fi is not to be trusted.

## 5. Tech
React 19 + Vite + TypeScript (strict), pnpm, `d3-scale`, `d3-shape`, `d3-array`, `d3-time-format`, `qrcode` (QR generation), Zustand (optional). No component library, no CSS framework. Vitest for logic (source adapters, replay clock, dot sampling), Playwright smoke test that the five screens render with a fixture run.

## 6. UI acceptance checklist
- [ ] Every number uses Plex Mono with tabular numerals and a unit.
- [ ] `--signal` appears only on attention states (verify by screenshot review).
- [ ] Map counters and slot grid match `GET /api/v1/stats` within one refresh.
- [ ] Receipt fills in live for an uploaded image with correct stage order.
- [ ] Timeline shows both the 2 s real depth and the 1-min autoscaler line with event markers.
- [ ] Replay of a recorded run works at 10× with no network after load.
- [ ] Reduced-motion mode and both themes look intentional.
- [ ] Station panels show values read from `config.json`, not hard-coded.
- [ ] 60 simultaneous viewers do not raise origin calls to `/v1/stats` above ~1 per edge per 2 s (check CloudFront metrics during the QR demo rehearsal).
