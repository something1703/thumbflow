# Plan-only tests with a mocked provider: alarm semantics, the auto-healing filter and the saved queries.
mock_provider "aws" {
  mock_data "aws_iam_policy_document" {
    defaults = { json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}" }
  }
  mock_resource "aws_sns_topic" {
    override_during = plan
    defaults        = { arn = "arn:aws:sns:ap-south-1:123456789012:uc15-test-alerts" }
  }
  mock_resource "aws_cloudwatch_metric_alarm" {
    override_during = plan
    defaults        = { arn = "arn:aws:cloudwatch:ap-south-1:123456789012:alarm:mock" }
  }
}

variables {
  name_prefix     = "uc15-test"
  account_id      = "123456789012"
  kms_key_arn     = "arn:aws:kms:ap-south-1:123456789012:key/00000000-0000-0000-0000-000000000000"
  alert_email     = "alerts@example.com"
  dlq_names       = { live = "uc15-test-live-dlq", backfill = "uc15-test-backfill-dlq" }
  live_queue_name = "uc15-test-live"
  queue_names     = { live = "uc15-test-live", backfill = "uc15-test-backfill" }
  region          = "ap-south-1"
  cluster_name    = "uc15-test"
  cluster_arn     = "arn:aws:ecs:ap-south-1:123456789012:cluster/uc15-test"
  runbook_url     = "https://github.com/OWNER/REPO/blob/main/docs/06-runbook.md"
  worker_services = {
    live     = { service_name = "uc15-test-worker-live", log_group_name = "/uc15/test/worker-live", error_rate_alarm_arn = "arn:aws:cloudwatch:ap-south-1:123456789012:alarm:uc15-test-worker-live-error-rate" }
    backfill = { service_name = "uc15-test-worker-backfill", log_group_name = "/uc15/test/worker-backfill", error_rate_alarm_arn = "arn:aws:cloudwatch:ap-south-1:123456789012:alarm:uc15-test-worker-backfill-error-rate" }
  }
}

run "slo_alarm_is_quiet_when_idle" {
  command = plan

  assert {
    condition     = aws_cloudwatch_metric_alarm.slo_latency.extended_statistic == "p95" && aws_cloudwatch_metric_alarm.slo_latency.threshold == 10000 && aws_cloudwatch_metric_alarm.slo_latency.evaluation_periods == 5 && aws_cloudwatch_metric_alarm.slo_latency.treat_missing_data == "notBreaching"
    error_message = "slo-latency: p95 EndToEndMs > 10000 for 5 of 5 minutes, missing data notBreaching"
  }
}

run "task_replaced_ignores_scale_in_and_deploys" {
  command = plan

  assert {
    condition     = jsondecode(aws_cloudwatch_event_rule.task_replaced.event_pattern).detail.stoppedReason == [{ "anything-but" = { prefix = "Scaling activity initiated by" } }]
    error_message = "scale-in and deployment stops (\"Scaling activity initiated by ...\") must not alert"
  }

  assert {
    condition     = jsondecode(aws_cloudwatch_event_rule.task_replaced.event_pattern).detail.clusterArn == ["arn:aws:ecs:ap-south-1:123456789012:cluster/uc15-test"] && jsondecode(aws_cloudwatch_event_rule.task_replaced.event_pattern).detail.lastStatus == ["STOPPED"]
    error_message = "only stopped tasks of the project cluster"
  }

  assert {
    condition     = startswith(aws_cloudwatch_event_target.task_replaced.input_transformer[0].input_template, "\"task replaced: <reason>")
    error_message = "the notification starts with \"task replaced: <reason>\""
  }
}

run "dashboard_and_queries" {
  command = plan

  assert {
    condition     = aws_cloudwatch_dashboard.pipeline.dashboard_name == "uc15-test-pipeline" && length(jsondecode(aws_cloudwatch_dashboard.pipeline.dashboard_body).widgets) == 12
    error_message = "dashboard: text + alarm widget + 5 widgets per lane"
  }

  assert {
    condition     = toset(keys(aws_cloudwatch_query_definition.this)) == toset(["trace-one-image", "slowest-20-images", "rejections-by-reason", "drain-events", "duplicates-per-minute"])
    error_message = "the five saved queries from Phase 3.6"
  }

  assert {
    condition     = toset(aws_cloudwatch_query_definition.this["drain-events"].log_group_names) == toset(["/uc15/test/worker-live", "/uc15/test/worker-backfill"])
    error_message = "queries search both worker log groups"
  }
}
