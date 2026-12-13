# Realtime layer (architecture §14, ADR-016): connections table, five Lambdas, log groups, stream subscription.
# The WebSocket API is in websocket.tf, the IAM roles in iam.tf, the EventBridge rules in events.tf and the optional
# stats route on the HTTP API in stats_route.tf.

data "aws_partition" "current" {}

locals {
  partition = data.aws_partition.current.partition

  # https://{api-id}.execute-api.{region}.amazonaws.com/{stage}: where the Lambdas post to connections.
  ws_endpoint = "https://${aws_apigatewayv2_api.ws.id}.execute-api.${var.region}.${data.aws_partition.current.dns_suffix}/${var.stage_name}"

  service_arns = { for lane, name in var.worker_service_names : lane => "arn:${local.partition}:ecs:${var.region}:${var.account_id}:service/${var.cluster_name}/${name}" }

  common_env = {
    POWERTOOLS_SERVICE_NAME      = "realtime"
    POWERTOOLS_METRICS_NAMESPACE = "UC15/Pipeline"
    LOG_LEVEL                    = var.log_level
  }
  connection_env = {
    CONNECTIONS_TABLE = aws_dynamodb_table.connections.name
    CONNECTION_TTL_S  = tostring(var.connection_ttl_seconds)
  }
  fanout_env = merge(local.connection_env, {
    WS_ENDPOINT           = local.ws_endpoint
    CLUSTER_NAME          = var.cluster_name
    LIVE_SERVICE_NAME     = var.worker_service_names["live"]
    BACKFILL_SERVICE_NAME = var.worker_service_names["backfill"]
  })

  function_names = {
    ws_connect    = "${var.name_prefix}-rt-ws-connect"
    ws_disconnect = "${var.name_prefix}-rt-ws-disconnect"
    broadcast     = "${var.name_prefix}-rt-broadcast"
    events_relay  = "${var.name_prefix}-rt-events-relay"
    stats         = "${var.name_prefix}-rt-stats"
  }

  # key = function; the handler path is `realtime.<module>.handler` (services/realtime).
  functions = {
    ws_connect = {
      name        = "${var.name_prefix}-rt-ws-connect"
      handler     = "realtime.ws_connect.handler"
      timeout     = 5
      description = "WebSocket $connect: validate topic (firehose | image:<uuid>), store the connection."
      env         = local.connection_env
    }
    ws_disconnect = {
      name        = "${var.name_prefix}-rt-ws-disconnect"
      handler     = "realtime.ws_disconnect.handler"
      timeout     = 5
      description = "WebSocket $disconnect: forget the connection."
      env         = local.connection_env
    }
    broadcast = {
      name        = "${var.name_prefix}-rt-broadcast"
      handler     = "realtime.broadcast.handler"
      timeout     = 30
      description = "Images table stream -> image messages to image:<id>, one batch message per invocation to firehose."
      env         = local.fanout_env
    }
    events_relay = {
      name        = "${var.name_prefix}-rt-events-relay"
      handler     = "realtime.events_relay.handler"
      timeout     = 10
      description = "EventBridge (ECS task/service, CloudWatch alarm) -> firehose."
      env         = local.fanout_env
    }
    stats = {
      name        = "${var.name_prefix}-rt-stats"
      handler     = "realtime.stats.handler"
      timeout     = 10
      description = "GET /v1/stats: queue depths and service counts, 1 s in-memory cache."
      env = {
        CLUSTER_NAME          = var.cluster_name
        LIVE_SERVICE_NAME     = var.worker_service_names["live"]
        BACKFILL_SERVICE_NAME = var.worker_service_names["backfill"]
        LIVE_QUEUE_URL        = var.queues["live"].url
        LIVE_DLQ_URL          = var.queues["live_dlq"].url
        BACKFILL_QUEUE_URL    = var.queues["backfill"].url
        BACKFILL_DLQ_URL      = var.queues["backfill_dlq"].url
        SCALING_MODE          = var.scaling_mode
        MALWARE_GATE          = tostring(var.malware_gate)
        STATS_CACHE_S         = tostring(var.stats_cache_seconds)
      }
    }
  }
}

# ---------------------------------------------------------------- connections table (architecture §6)
resource "aws_dynamodb_table" "connections" {
  name         = "${var.name_prefix}-connections"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "connection_id"

  attribute {
    name = "connection_id"
    type = "S"
  }

  attribute {
    name = "topic"
    type = "S"
  }

  # Subscribers of a topic: broadcast and events_relay only need the connection IDs.
  global_secondary_index {
    name            = "by_topic"
    projection_type = "KEYS_ONLY"

    key_schema {
      attribute_name = "topic"
      key_type       = "HASH"
    }
  }

  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }

  point_in_time_recovery {
    enabled = true
  }

  server_side_encryption {
    enabled     = true
    kms_key_arn = var.kms_key_arn
  }
}

# ---------------------------------------------------------------- Lambdas
resource "aws_cloudwatch_log_group" "function" {
  #checkov:skip=CKV_AWS_338: 14-day retention is a deliberate cost choice for a dev/evaluation project (CLAUDE.md §6).
  for_each = local.functions

  name              = "${var.log_group_prefix}/rt-${replace(each.key, "_", "-")}"
  retention_in_days = var.log_retention_days
  kms_key_id        = var.kms_key_arn
}

resource "aws_lambda_function" "this" {
  #checkov:skip=CKV_AWS_115: No reserved concurrency: new accounts have a 10-execution unreserved floor, and reserving would block account-level capacity for the upload API. Stage throttling bounds connects; the stream mapping is serial per shard.
  #checkov:skip=CKV_AWS_116: Best-effort realtime messages: events_relay is retried by the EventBridge target policy, the stream mapping has bounded retries, and the ledger (not the UI) is the source of truth. A DLQ would only collect stale display events.
  #checkov:skip=CKV_AWS_117: Calls only public AWS endpoints (API Gateway management API, DynamoDB, SQS, ECS) over TLS; a VPC would need a NAT gateway or interface endpoints (CLAUDE.md §6) for no isolation benefit.
  #checkov:skip=CKV_AWS_173: Environment holds resource names and URLs only, never secrets; the CMK key policy does not list Lambda as a via-service, so a CMK on the environment would break invocations.
  #checkov:skip=CKV_AWS_272: Code signing needs AWS Signer profiles and a pipeline stage; not part of the design (ADR-025 threat model: CI deploys from main via OIDC).
  for_each = local.functions

  function_name = each.value.name
  description   = each.value.description
  role          = aws_iam_role.function[each.key].arn
  runtime       = "python3.12"
  architectures = ["arm64"]
  handler       = each.value.handler
  memory_size   = 256
  timeout       = each.value.timeout
  filename      = var.package_path

  environment {
    variables = merge(local.common_env, each.value.env)
  }

  tracing_config {
    mode = "Active"
  }

  logging_config {
    log_format = "JSON"
    log_group  = aws_cloudwatch_log_group.function[each.key].name
  }

  # CI (deploy-lambdas.yml) owns the code after the first apply, like the ECS task definition (ADR-007).
  lifecycle {
    ignore_changes = [filename, source_code_hash]
  }

  depends_on = [aws_iam_role_policy.function]
}

# ---------------------------------------------------------------- images stream -> broadcast
resource "aws_lambda_event_source_mapping" "broadcast" {
  event_source_arn  = var.images_stream_arn
  function_name     = aws_lambda_function.this["broadcast"].arn
  starting_position = "LATEST"

  batch_size                         = 100
  maximum_batching_window_in_seconds = 1
  parallelization_factor             = 1
  function_response_types            = ["ReportBatchItemFailures"]
  bisect_batch_on_function_error     = true
  maximum_retry_attempts             = 3
  maximum_record_age_in_seconds      = 120 # a display update older than 2 minutes is not worth delivering

  # TTL deletions of never-uploaded items (REMOVE) carry nothing a viewer needs.
  filter_criteria {
    filter {
      pattern = jsonencode({ eventName = ["INSERT", "MODIFY"] })
    }
  }

  depends_on = [aws_iam_role_policy.function]
}
