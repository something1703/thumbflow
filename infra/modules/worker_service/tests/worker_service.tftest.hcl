# Plan-only tests with a mocked provider: scaling boundaries (phase 2 pitfall), container hardening, rolling deploys.
mock_provider "aws" {
  mock_data "aws_iam_policy_document" {
    defaults = { json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}" }
  }
}

variables {
  name_prefix  = "uc15-test"
  lane         = "live"
  region       = "ap-south-1"
  account_id   = "123456789012"
  cluster_name = "uc15-test"
  cluster_arn  = "arn:aws:ecs:ap-south-1:123456789012:cluster/uc15-test"
  image_uri    = "123456789012.dkr.ecr.ap-south-1.amazonaws.com/uc15-test/worker:sha-53386394afae"
  capacity_strategy = [
    { capacity_provider = "FARGATE_SPOT", weight = 3 },
    { capacity_provider = "FARGATE", weight = 1 },
  ]
  max_tasks             = 10
  queue_name            = "uc15-test-live"
  queue_arn             = "arn:aws:sqs:ap-south-1:123456789012:uc15-test-live"
  secrets               = { QUEUE_URL = "arn:aws:ssm:ap-south-1:123456789012:parameter/uc15/test/worker/live/QUEUE_URL", MAX_BYTES = "arn:aws:ssm:ap-south-1:123456789012:parameter/uc15/test/worker/MAX_BYTES" }
  parameter_path_arn    = "arn:aws:ssm:ap-south-1:123456789012:parameter/uc15/test/worker/*"
  kms_key_arn           = "arn:aws:kms:ap-south-1:123456789012:key/00000000-0000-0000-0000-000000000000"
  originals_bucket_arn  = "arn:aws:s3:::uc15-test-originals"
  thumbnails_bucket_arn = "arn:aws:s3:::uc15-test-thumbnails"
  table_arn             = "arn:aws:dynamodb:ap-south-1:123456789012:table/uc15-test-images"
  subnet_ids            = ["subnet-a", "subnet-b"]
  security_group_ids    = ["sg-1"]
  assign_public_ip      = true
  log_group_prefix      = "/uc15/test"
  alarm_topic_arn       = "arn:aws:sns:ap-south-1:123456789012:uc15-test-alerts"
}

run "scale_out_steps_match_architecture" {
  command = plan

  assert {
    condition     = toset([for s in aws_appautoscaling_policy.scale_out[0].step_scaling_policy_configuration[0].step_adjustment : "${s.metric_interval_lower_bound}..${s.metric_interval_upper_bound == null ? "inf" : s.metric_interval_upper_bound}:${s.scaling_adjustment}"]) == toset(["0..50:1", "50..200:2", "200..1000:4", "1000..inf:8"])
    error_message = "scale-out steps must be [0,50)+1 [50,200)+2 [200,1000)+4 [1000,inf)+8 relative to threshold 0"
  }
  assert {
    condition     = aws_appautoscaling_policy.scale_out[0].step_scaling_policy_configuration[0].adjustment_type == "ChangeInCapacity" && aws_appautoscaling_policy.scale_out[0].step_scaling_policy_configuration[0].cooldown == 60
    error_message = "scale-out must be ChangeInCapacity with a 60 s cooldown"
  }
  assert {
    condition     = aws_cloudwatch_metric_alarm.visible[0].metric_name == "ApproximateNumberOfMessagesVisible" && aws_cloudwatch_metric_alarm.visible[0].comparison_operator == "GreaterThanThreshold" && aws_cloudwatch_metric_alarm.visible[0].threshold == 0 && aws_cloudwatch_metric_alarm.visible[0].statistic == "Maximum" && aws_cloudwatch_metric_alarm.visible[0].period == 60
    error_message = "scale-out alarm: Maximum of ApproximateNumberOfMessagesVisible > 0 over 60 s"
  }
}

run "scale_in_to_zero_on_drained_backlog" {
  command = plan

  assert {
    condition     = aws_appautoscaling_policy.scale_in[0].step_scaling_policy_configuration[0].adjustment_type == "ExactCapacity" && alltrue([for st in aws_appautoscaling_policy.scale_in[0].step_scaling_policy_configuration[0].step_adjustment : st.scaling_adjustment == 0])
    error_message = "scale-in must set ExactCapacity 0"
  }
  assert {
    condition     = toset([for st in aws_appautoscaling_policy.scale_in[0].step_scaling_policy_configuration[0].step_adjustment : "${st.metric_interval_lower_bound == null ? "-inf" : st.metric_interval_lower_bound}..${st.metric_interval_upper_bound == null ? "inf" : st.metric_interval_upper_bound}"]) == toset(["-inf..1", "1..inf"])
    error_message = "scale-in steps must cover the whole line so a difference of exactly 0 (backlog 0) matches"
  }
  assert {
    condition     = aws_cloudwatch_metric_alarm.drained[0].evaluation_periods == 3 && aws_cloudwatch_metric_alarm.drained[0].datapoints_to_alarm == 3 && aws_cloudwatch_metric_alarm.drained[0].comparison_operator == "LessThanOrEqualToThreshold"
    error_message = "scale-in alarm: 3 of 3 minutes at <= 0"
  }
  assert {
    condition     = one([for q in aws_cloudwatch_metric_alarm.drained[0].metric_query : q.expression if q.return_data == true]) == "visible + in_flight + FILL(sent, 0)"
    error_message = "scale-in must watch visible + in-flight + sent, not visible alone (ADR-034)"
  }
  assert {
    condition     = aws_appautoscaling_target.this.min_capacity == 0 && aws_appautoscaling_target.this.max_capacity == 10
    error_message = "scalable target must be 0..max_tasks"
  }
}

run "task_definition_hardening" {
  command = plan

  assert {
    condition     = jsondecode(aws_ecs_task_definition.this.container_definitions)[0].readonlyRootFilesystem == true && jsondecode(aws_ecs_task_definition.this.container_definitions)[0].linuxParameters.initProcessEnabled == true
    error_message = "read-only root filesystem and init process are required"
  }
  assert {
    condition     = jsondecode(aws_ecs_task_definition.this.container_definitions)[0].stopTimeout == 110 && aws_ecs_task_definition.this.runtime_platform[0].cpu_architecture == "ARM64"
    error_message = "stopTimeout 110 on ARM64"
  }
  assert {
    condition     = toset([for e in jsondecode(aws_ecs_task_definition.this.container_definitions)[0].environment : e.name]) == toset(["AWS_REGION", "LANE"])
    error_message = "only LANE and AWS_REGION may be plain environment variables (ADR-025)"
  }
  assert {
    condition     = alltrue([for s in jsondecode(aws_ecs_task_definition.this.container_definitions)[0].secrets : startswith(s.valueFrom, "arn:aws:ssm:")])
    error_message = "every other setting must come from Parameter Store"
  }
}

run "rolling_deployment_and_ownership" {
  command = plan

  assert {
    condition     = aws_ecs_service.this.deployment_minimum_healthy_percent == 100 && aws_ecs_service.this.deployment_maximum_percent == 200
    error_message = "rolling 100/200 (ADR-026)"
  }
  assert {
    condition     = aws_ecs_service.this.deployment_circuit_breaker[0].enable && aws_ecs_service.this.deployment_circuit_breaker[0].rollback
    error_message = "circuit breaker with rollback"
  }
  assert {
    condition     = aws_ecs_service.this.desired_count == 0 && aws_ecs_service.this.enable_execute_command == false
    error_message = "start at zero; ECS Exec off with a read-only root (ADR-031)"
  }
}

run "latest_tag_refused" {
  command = plan
  variables {
    image_uri = "123456789012.dkr.ecr.ap-south-1.amazonaws.com/uc15-test/worker:latest"
  }
  expect_failures = [var.image_uri]
}

run "step_mode_has_no_backlog_resources" {
  command = plan

  assert {
    condition     = length(aws_appautoscaling_policy.backlog_per_task) == 0 && length(aws_appautoscaling_policy.scale_from_zero) == 0 && length(aws_cloudwatch_metric_alarm.from_zero) == 0
    error_message = "step_visible must not create backlog_per_task policies or alarms"
  }
  assert {
    condition     = output.scaling_alarm_names == { out = "uc15-test-live-visible", in = "uc15-test-live-drained" } && toset(output.scaling_policy_names) == toset(["uc15-test-worker-live-scale-out", "uc15-test-worker-live-scale-in"])
    error_message = "step_visible outputs: visible / drained alarms and the two step policies"
  }
}

run "backlog_mode_target_tracking" {
  command = plan
  variables {
    scaling_mode = "backlog_per_task"
  }

  assert {
    condition     = length(aws_appautoscaling_policy.scale_out) == 0 && length(aws_appautoscaling_policy.scale_in) == 0 && length(aws_cloudwatch_metric_alarm.visible) == 0 && length(aws_cloudwatch_metric_alarm.drained) == 0
    error_message = "backlog_per_task must not keep any step_visible policy or alarm (no orphans after a switch)"
  }
  assert {
    condition     = aws_appautoscaling_policy.backlog_per_task[0].policy_type == "TargetTrackingScaling" && aws_appautoscaling_policy.backlog_per_task[0].target_tracking_scaling_policy_configuration[0].target_value == 120
    error_message = "target tracking with the default target of 120 messages per task"
  }
  assert {
    condition     = one([for m in aws_appautoscaling_policy.backlog_per_task[0].target_tracking_scaling_policy_configuration[0].customized_metric_specification[0].metrics : m.expression if m.return_data]) == "m1 / m2"
    error_message = "only e1 = m1 / m2 returns data"
  }
  assert {
    condition     = one([for m in aws_appautoscaling_policy.backlog_per_task[0].target_tracking_scaling_policy_configuration[0].customized_metric_specification[0].metrics : m.metric_stat[0].metric[0].metric_name if m.id == "m1"]) == "ApproximateNumberOfMessagesVisible"
    error_message = "m1 must be the queue's visible messages"
  }
  assert {
    condition     = one([for m in aws_appautoscaling_policy.backlog_per_task[0].target_tracking_scaling_policy_configuration[0].customized_metric_specification[0].metrics : "${m.metric_stat[0].metric[0].namespace}/${m.metric_stat[0].metric[0].metric_name}" if m.id == "m2"]) == "ECS/ContainerInsights/RunningTaskCount"
    error_message = "m2 must be Container Insights RunningTaskCount"
  }
  assert {
    condition     = toset([for d in one([for m in aws_appautoscaling_policy.backlog_per_task[0].target_tracking_scaling_policy_configuration[0].customized_metric_specification[0].metrics : m.metric_stat[0].metric[0].dimensions if m.id == "m2"]) : "${d.name}=${d.value}"]) == toset(["ClusterName=uc15-test", "ServiceName=uc15-test-worker-live"])
    error_message = "m2 dimensions: this cluster and this service"
  }
}

run "backlog_mode_leaves_zero_with_one_step" {
  command = plan
  variables {
    scaling_mode = "backlog_per_task"
  }

  assert {
    condition     = aws_appautoscaling_policy.scale_from_zero[0].step_scaling_policy_configuration[0].adjustment_type == "ExactCapacity" && length(aws_appautoscaling_policy.scale_from_zero[0].step_scaling_policy_configuration[0].step_adjustment) == 1
    error_message = "0 -> 1 is a single ExactCapacity step"
  }
  assert {
    condition     = alltrue([for st in aws_appautoscaling_policy.scale_from_zero[0].step_scaling_policy_configuration[0].step_adjustment : st.metric_interval_lower_bound == "0" && st.metric_interval_upper_bound == null && st.scaling_adjustment == 1])
    error_message = "single step [0, inf) -> ExactCapacity 1"
  }
  assert {
    condition     = aws_cloudwatch_metric_alarm.from_zero[0].alarm_name == "uc15-test-live-from-zero" && aws_cloudwatch_metric_alarm.from_zero[0].comparison_operator == "GreaterThanThreshold" && aws_cloudwatch_metric_alarm.from_zero[0].threshold == 0
    error_message = "0 -> 1 alarm fires when the guard expression is > 0"
  }
  assert {
    condition     = one([for q in aws_cloudwatch_metric_alarm.from_zero[0].metric_query : q.expression if q.return_data == true]) == "IF(visible > 0 AND FILL(running, 0) == 0, 1, 0)"
    error_message = "0 -> 1 alarm must only breach with a backlog and no running task (else ExactCapacity 1 fights target tracking)"
  }
  assert {
    condition     = output.scaling_alarm_names.out == "uc15-test-live-from-zero" && toset(output.scaling_policy_names) == toset(["uc15-test-worker-live-backlog-per-task", "uc15-test-worker-live-scale-from-zero"])
    error_message = "backlog_per_task outputs: the 0 -> 1 alarm and exactly two policies"
  }
  assert {
    condition     = aws_appautoscaling_target.this.min_capacity == 0 && aws_appautoscaling_target.this.max_capacity == 10
    error_message = "the scalable target is shared by both modes"
  }
}

run "backlog_target_configurable" {
  command = plan
  variables {
    scaling_mode   = "backlog_per_task"
    backlog_target = 300
  }

  assert {
    condition     = aws_appautoscaling_policy.backlog_per_task[0].target_tracking_scaling_policy_configuration[0].target_value == 300
    error_message = "backlog_target feeds the target value"
  }
}

run "backlog_target_validated" {
  command = plan
  variables {
    backlog_target = 0
  }
  expect_failures = [var.backlog_target]
}

run "unknown_scaling_mode_refused" {
  command = plan
  variables {
    scaling_mode = "target_cpu"
  }
  expect_failures = [var.scaling_mode]
}

run "error_rate_alarm_rolls_back_deploys" {
  command = plan

  assert {
    condition     = one(aws_ecs_service.this.alarms).rollback && one(aws_ecs_service.this.alarms).enable && toset(one(aws_ecs_service.this.alarms).alarm_names) == toset(["uc15-test-worker-live-error-rate"])
    error_message = "the service must roll back on its own error-rate alarm"
  }

  assert {
    condition     = aws_cloudwatch_metric_alarm.error_rate.threshold == 20 && aws_cloudwatch_metric_alarm.error_rate.evaluation_periods == 2 && aws_cloudwatch_metric_alarm.error_rate.datapoints_to_alarm == 2 && aws_cloudwatch_metric_alarm.error_rate.treat_missing_data == "notBreaching"
    error_message = "error-rate alarm: > 20 %, 2 of 2 minutes, missing = notBreaching (an idle lane must never block a deploy)"
  }

  assert {
    condition     = toset([for q in aws_cloudwatch_metric_alarm.error_rate.metric_query : q.id if q.return_data == true]) == toset(["rate"])
    error_message = "only the rate expression returns data"
  }

  assert {
    condition     = one([for q in aws_cloudwatch_metric_alarm.error_rate.metric_query : q.metric[0].dimensions if q.id == "errors"]) == tomap({ Lane = "live", Outcome = "Error" })
    error_message = "errors must be Processed{Lane, Outcome=Error} (EMF dimension set from 02-contracts §8)"
  }
}
