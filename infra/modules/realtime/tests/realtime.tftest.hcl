# Plan-only tests with a mocked provider: table shape, stream mapping, Lambda settings, rule patterns, route toggle.
mock_provider "aws" {
  mock_data "aws_iam_policy_document" {
    defaults = { json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}" }
  }
  mock_data "aws_partition" {
    defaults = { partition = "aws", dns_suffix = "amazonaws.com" }
  }
}

variables {
  name_prefix       = "uc15-test"
  region            = "ap-south-1"
  account_id        = "123456789012"
  stage_name        = "test"
  kms_key_arn       = "arn:aws:kms:ap-south-1:123456789012:key/00000000-0000-0000-0000-000000000000"
  images_stream_arn = "arn:aws:dynamodb:ap-south-1:123456789012:table/uc15-test-images/stream/2026-01-01T00:00:00.000"
  cluster_name      = "uc15-test"
  cluster_arn       = "arn:aws:ecs:ap-south-1:123456789012:cluster/uc15-test"
  worker_service_names = {
    live     = "uc15-test-worker-live"
    backfill = "uc15-test-worker-backfill"
  }
  queues = {
    live         = { url = "https://sqs.ap-south-1.amazonaws.com/123456789012/uc15-test-live", arn = "arn:aws:sqs:ap-south-1:123456789012:uc15-test-live" }
    live_dlq     = { url = "https://sqs.ap-south-1.amazonaws.com/123456789012/uc15-test-live-dlq", arn = "arn:aws:sqs:ap-south-1:123456789012:uc15-test-live-dlq" }
    backfill     = { url = "https://sqs.ap-south-1.amazonaws.com/123456789012/uc15-test-backfill", arn = "arn:aws:sqs:ap-south-1:123456789012:uc15-test-backfill" }
    backfill_dlq = { url = "https://sqs.ap-south-1.amazonaws.com/123456789012/uc15-test-backfill-dlq", arn = "arn:aws:sqs:ap-south-1:123456789012:uc15-test-backfill-dlq" }
  }
  package_path     = "../../../services/realtime/dist/realtime.zip"
  log_group_prefix = "/uc15/test"
}

run "connections_table_matches_architecture" {
  command = plan

  assert {
    condition     = aws_dynamodb_table.connections.billing_mode == "PAY_PER_REQUEST" && aws_dynamodb_table.connections.hash_key == "connection_id" && aws_dynamodb_table.connections.name == "uc15-test-connections"
    error_message = "connections table: on-demand, PK connection_id"
  }
  assert {
    condition     = one(aws_dynamodb_table.connections.ttl).attribute_name == "expires_at" && one(aws_dynamodb_table.connections.ttl).enabled
    error_message = "connection items expire through the expires_at TTL"
  }
  assert {
    condition     = one(aws_dynamodb_table.connections.point_in_time_recovery).enabled && one(aws_dynamodb_table.connections.server_side_encryption).enabled && one(aws_dynamodb_table.connections.server_side_encryption).kms_key_arn == var.kms_key_arn
    error_message = "PITR on, encrypted with the project key"
  }
  assert {
    condition     = length(aws_dynamodb_table.connections.global_secondary_index) == 1 && one(aws_dynamodb_table.connections.global_secondary_index).name == "by_topic" && one(aws_dynamodb_table.connections.global_secondary_index).projection_type == "KEYS_ONLY"
    error_message = "one GSI by_topic (PK topic), keys only"
  }
}

run "broadcast_stream_mapping_follows_the_brief" {
  command = plan

  assert {
    condition     = aws_lambda_event_source_mapping.broadcast.batch_size == 100 && aws_lambda_event_source_mapping.broadcast.maximum_batching_window_in_seconds == 1 && aws_lambda_event_source_mapping.broadcast.starting_position == "LATEST"
    error_message = "stream mapping: batch 100, window 1 s, LATEST"
  }
  assert {
    condition     = contains(aws_lambda_event_source_mapping.broadcast.function_response_types, "ReportBatchItemFailures") && aws_lambda_event_source_mapping.broadcast.bisect_batch_on_function_error
    error_message = "ReportBatchItemFailures and bisect on error"
  }
  assert {
    condition     = aws_lambda_event_source_mapping.broadcast.maximum_retry_attempts >= 0 && aws_lambda_event_source_mapping.broadcast.maximum_retry_attempts <= 5 && aws_lambda_event_source_mapping.broadcast.maximum_record_age_in_seconds > 0
    error_message = "retries must be bounded (no infinite poison-record loop)"
  }
  assert {
    condition     = aws_lambda_event_source_mapping.broadcast.event_source_arn == var.images_stream_arn
    error_message = "the mapping reads the images table stream"
  }
}

run "lambdas_are_arm64_python312_with_short_logs" {
  command = plan

  assert {
    condition     = alltrue([for f in aws_lambda_function.this : f.runtime == "python3.12" && contains(f.architectures, "arm64")])
    error_message = "all functions python3.12 on arm64 (CLAUDE.md §7)"
  }
  assert {
    condition     = toset(keys(aws_lambda_function.this)) == toset(["ws_connect", "ws_disconnect", "broadcast", "events_relay", "stats"])
    error_message = "exactly the five realtime functions"
  }
  assert {
    condition     = aws_lambda_function.this["broadcast"].handler == "realtime.broadcast.handler" && aws_lambda_function.this["stats"].function_name == "uc15-test-rt-stats"
    error_message = "handler path and naming convention"
  }
  assert {
    condition     = alltrue([for g in aws_cloudwatch_log_group.function : g.retention_in_days == 14]) && aws_cloudwatch_log_group.ws_access.retention_in_days == 14
    error_message = "14-day log retention everywhere (CLAUDE.md §6)"
  }
  assert {
    condition     = alltrue([for f in aws_lambda_function.this : one(f.tracing_config).mode == "Active"])
    error_message = "X-Ray tracing on"
  }
  assert {
    condition     = aws_lambda_function.this["stats"].environment[0].variables["STATS_CACHE_S"] == "1" && aws_lambda_function.this["stats"].environment[0].variables["LIVE_DLQ_URL"] == var.queues["live_dlq"].url
    error_message = "stats Lambda gets queue URLs and the 1 s cache from the module inputs"
  }
}

run "websocket_stage_is_throttled_and_logged" {
  command = plan

  assert {
    condition     = aws_apigatewayv2_api.ws.protocol_type == "WEBSOCKET" && aws_apigatewayv2_route.connect.route_key == "$connect" && aws_apigatewayv2_route.disconnect.route_key == "$disconnect"
    error_message = "WebSocket API with $connect and $disconnect"
  }
  assert {
    condition     = one(aws_apigatewayv2_stage.ws.default_route_settings).throttling_rate_limit == 50 && one(aws_apigatewayv2_stage.ws.default_route_settings).throttling_burst_limit == 100 && aws_apigatewayv2_stage.ws.name == "test"
    error_message = "stage throttling and name"
  }
  assert {
    condition     = length(aws_apigatewayv2_stage.ws.access_log_settings) == 0
    error_message = "stage access logs stay off unless the account-level API Gateway logging role exists (ADR-036)"
  }
}

run "relay_rules_match_only_project_events" {
  command = plan

  assert {
    condition     = jsondecode(aws_cloudwatch_event_rule.relay["ecs-task"].event_pattern).detail.clusterArn == ["arn:aws:ecs:ap-south-1:123456789012:cluster/uc15-test"] && jsondecode(aws_cloudwatch_event_rule.relay["ecs-task"].event_pattern)["detail-type"] == ["ECS Task State Change"]
    error_message = "task rule: only ECS Task State Change of the project cluster"
  }
  assert {
    condition     = jsondecode(aws_cloudwatch_event_rule.relay["ecs-service"].event_pattern).resources == [{ prefix = "arn:aws:ecs:ap-south-1:123456789012:service/uc15-test/" }]
    error_message = "service rule: only services of the project cluster"
  }
  assert {
    condition     = jsondecode(aws_cloudwatch_event_rule.relay["alarm"].event_pattern).detail.alarmName == [{ prefix = "uc15-test-" }] && jsondecode(aws_cloudwatch_event_rule.relay["alarm"].event_pattern).source == ["aws.cloudwatch"]
    error_message = "alarm rule: only alarms named uc15-test-*"
  }
  assert {
    condition     = alltrue([for t in aws_cloudwatch_event_target.relay : one(t.retry_policy).maximum_retry_attempts <= 5])
    error_message = "bounded target retries"
  }
}

run "least_privilege_policies" {
  command = plan

  assert {
    condition     = toset(flatten([for s in data.aws_iam_policy_document.fanout.statement : s.actions if s.sid == "PostToConnectionsOfThisApi"])) == toset(["execute-api:ManageConnections"])
    error_message = "fan-out roles may only manage connections"
  }
  assert {
    condition     = toset(flatten([for s in data.aws_iam_policy_document.broadcast.statement : s.resources if s.sid == "ReadImagesStream"])) == toset([var.images_stream_arn])
    error_message = "stream read is limited to the images table stream"
  }
  assert {
    condition     = toset(flatten([for s in data.aws_iam_policy_document.stats.statement : s.resources if s.sid == "DescribeWorkerServices"])) == toset(["arn:aws:ecs:ap-south-1:123456789012:service/uc15-test/uc15-test-worker-live", "arn:aws:ecs:ap-south-1:123456789012:service/uc15-test/uc15-test-worker-backfill"])
    error_message = "stats may describe the two worker services only"
  }
  assert {
    condition     = toset(flatten([for s in data.aws_iam_policy_document.stats.statement : s.actions if s.sid == "ReadQueueDepths"])) == toset(["sqs:GetQueueAttributes"])
    error_message = "stats reads queue attributes only"
  }
  assert {
    condition     = alltrue([for s in data.aws_iam_policy_document.table_key.statement : length(s.condition) == 1 && one(s.condition).variable == "kms:ViaService"])
    error_message = "the project key is usable only through DynamoDB"
  }
}

run "stats_route_is_off_by_default" {
  command = plan

  assert {
    condition     = length(aws_apigatewayv2_route.stats) == 0 && length(aws_apigatewayv2_integration.stats) == 0 && length(aws_lambda_permission.stats) == 0
    error_message = "no route on the HTTP API unless enable_stats_route"
  }
}

run "stats_route_added_to_http_api_when_enabled" {
  command = plan

  variables {
    http_api_id        = "abc123def4"
    enable_stats_route = true
  }

  assert {
    condition     = aws_apigatewayv2_route.stats[0].route_key == "GET /v1/stats" && aws_apigatewayv2_route.stats[0].api_id == "abc123def4"
    error_message = "GET /v1/stats on the given HTTP API"
  }
  assert {
    condition     = aws_apigatewayv2_integration.stats[0].payload_format_version == "2.0" && aws_apigatewayv2_integration.stats[0].integration_type == "AWS_PROXY"
    error_message = "payload format 2.0 proxy integration"
  }
  assert {
    condition     = aws_lambda_permission.stats[0].source_arn == "arn:aws:execute-api:ap-south-1:123456789012:abc123def4/*/GET/v1/stats"
    error_message = "invoke permission scoped to the one route"
  }
}

run "enabling_the_route_without_an_api_is_rejected" {
  command = plan

  variables {
    enable_stats_route = true
  }

  expect_failures = [var.enable_stats_route]
}

run "unknown_queue_keys_are_rejected" {
  command = plan

  variables {
    queues = {
      live = { url = "u", arn = "a" }
    }
  }

  expect_failures = [var.queues]
}

run "invalid_scaling_mode_is_rejected" {
  command = plan

  variables {
    scaling_mode = "magic"
  }

  expect_failures = [var.scaling_mode]
}
