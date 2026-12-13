# services/realtime

Python 3.12 / arm64 Lambda package `realtime` (Powertools logger, tracer, metrics) for the realtime layer
(architecture §14, contracts §9–§10, ADR-016). One zip, five handlers:

| Function (`uc15-<env>-rt-…`) | Handler | Trigger |
|---|---|---|
| `ws-connect` | `realtime.ws_connect.handler` | WebSocket `$connect` — validates `topic=firehose` or `topic=image:<uuid>`, stores the connection (TTL 2 h) |
| `ws-disconnect` | `realtime.ws_disconnect.handler` | WebSocket `$disconnect` |
| `broadcast` | `realtime.broadcast.handler` | images table stream (batch 100, window 1 s, `ReportBatchItemFailures`) → `image` messages to `image:<id>`, one `batch` message per invocation to `firehose` |
| `events-relay` | `realtime.events_relay.handler` | EventBridge: ECS Task State Change, ECS Service Action, CloudWatch Alarm State Change → `task` / `service` / `alarm` |
| `stats` | `realtime.stats.handler` | HTTP API `GET /v1/stats` — 1 s in-memory cache, `Cache-Control: max-age=2` |

`schemas/` holds one JSON Schema (draft 2020-12) per message type plus the stats response; the web app imports
them and the tests validate every builder against them. Stale connections are deleted on `GoneException`.

```bash
uv sync                                   # dev environment
uv run ruff check src tests && uv run ruff format --check src tests
uv run mypy --strict src
uv run pytest --cov --cov-fail-under=85
./build.sh                                # dist/realtime.zip (linux arm64, python3.12; boto3 comes from the runtime)
```

Environment variables (set by `infra/modules/realtime`, names of resources only — no secrets):
`CONNECTIONS_TABLE`, `CONNECTION_TTL_S`, `WS_ENDPOINT`, `LIVE_SERVICE_NAME`, `BACKFILL_SERVICE_NAME`, `CLUSTER_NAME`,
`LIVE_QUEUE_URL`, `LIVE_DLQ_URL`, `BACKFILL_QUEUE_URL`, `BACKFILL_DLQ_URL`, `SCALING_MODE`, `MALWARE_GATE`,
`STATS_CACHE_S`, plus the Powertools `POWERTOOLS_*` variables.
