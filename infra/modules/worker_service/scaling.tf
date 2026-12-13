# Autoscaling on queue depth (architecture §10, ADR-006). Two modes, selected by var.scaling_mode:
#   step_visible     (default, the brief): step scale-out on ApproximateNumberOfMessagesVisible, scale-in to zero on
#                    visible + in-flight + sent = 0 for 3 minutes (ADR-034).
#   backlog_per_task (Phase 4 comparison): target tracking on visible / RunningTaskCount, plus a single-step 0 -> 1.
# Every mode-specific resource is count-gated, so switching modes destroys the other mode's policies and alarms
# (target tracking deletes its own TargetTracking-* alarms with its policy): no orphans.
locals {
  step_mode    = var.scaling_mode == "step_visible"
  backlog_mode = var.scaling_mode == "backlog_per_task"
}

resource "aws_appautoscaling_target" "this" {
  service_namespace  = "ecs"
  scalable_dimension = "ecs:service:DesiredCount"
  resource_id        = "service/${var.cluster_name}/${aws_ecs_service.this.name}"
  min_capacity       = var.min_tasks
  max_capacity       = var.max_tasks
}

# The step_visible resources existed before scaling_mode had a second value; keep their state on upgrade.
moved {
  from = aws_appautoscaling_policy.scale_out
  to   = aws_appautoscaling_policy.scale_out[0]
}

moved {
  from = aws_cloudwatch_metric_alarm.visible
  to   = aws_cloudwatch_metric_alarm.visible[0]
}

moved {
  from = aws_appautoscaling_policy.scale_in
  to   = aws_appautoscaling_policy.scale_in[0]
}

moved {
  from = aws_cloudwatch_metric_alarm.drained
  to   = aws_cloudwatch_metric_alarm.drained[0]
}

# ---------------------------------------------------------------------------------------------------------------------
# Mode step_visible
# ---------------------------------------------------------------------------------------------------------------------

resource "aws_appautoscaling_policy" "scale_out" {
  count = local.step_mode ? 1 : 0

  name               = "${local.name}-scale-out"
  service_namespace  = aws_appautoscaling_target.this.service_namespace
  scalable_dimension = aws_appautoscaling_target.this.scalable_dimension
  resource_id        = aws_appautoscaling_target.this.resource_id
  policy_type        = "StepScaling"

  step_scaling_policy_configuration {
    adjustment_type         = "ChangeInCapacity"
    cooldown                = 60
    metric_aggregation_type = "Maximum"

    dynamic "step_adjustment" {
      for_each = var.scale_out_steps
      content {
        metric_interval_lower_bound = step_adjustment.value.lower
        metric_interval_upper_bound = step_adjustment.value.upper
        scaling_adjustment          = step_adjustment.value.change
      }
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "visible" {
  count = local.step_mode ? 1 : 0

  alarm_name          = "${var.name_prefix}-${var.lane}-visible"
  alarm_description   = "Scale out ${local.name}: messages waiting in ${var.queue_name}."
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = var.queue_name }
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 1
  datapoints_to_alarm = 1
  comparison_operator = "GreaterThanThreshold"
  threshold           = 0
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_appautoscaling_policy.scale_out[0].arn]
}

resource "aws_appautoscaling_policy" "scale_in" {
  count = local.step_mode ? 1 : 0

  name               = "${local.name}-scale-in"
  service_namespace  = aws_appautoscaling_target.this.service_namespace
  scalable_dimension = aws_appautoscaling_target.this.scalable_dimension
  resource_id        = aws_appautoscaling_target.this.resource_id
  policy_type        = "StepScaling"

  step_scaling_policy_configuration {
    adjustment_type         = "ExactCapacity"
    cooldown                = 60
    metric_aggregation_type = "Maximum"

    # The alarm fires at backlog - 0 <= 0, a difference of exactly 0, and bound inclusivity at exactly the threshold
    # depends on direction. AWS refuses a fully open step and requires an open-upper step whenever one has a positive
    # upper bound, so two steps cover the whole line; both mean "go to zero" (the alarm only fires at backlog 0).
    step_adjustment {
      metric_interval_upper_bound = 1
      scaling_adjustment          = 0
    }
    step_adjustment {
      metric_interval_lower_bound = 1
      scaling_adjustment          = 0
    }
  }
}

# Scale in on visible + in-flight + sent = 0 for 3 minutes, so busy tasks are never targeted (ADR-006). `sent` keeps a
# steady trickle from reading as "drained": the SQS gauges are sampled once a minute and fast workers empty the queue
# between samples, so visible + in-flight alone hits 0 under live traffic (ADR-034).
resource "aws_cloudwatch_metric_alarm" "drained" {
  count = local.step_mode ? 1 : 0

  alarm_name          = "${var.name_prefix}-${var.lane}-drained"
  alarm_description   = "Scale ${local.name} to zero: ${var.queue_name} empty, nothing in flight and nothing sent for 3 minutes."
  evaluation_periods  = 3
  datapoints_to_alarm = 3
  comparison_operator = "LessThanOrEqualToThreshold"
  threshold           = 0
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_appautoscaling_policy.scale_in[0].arn]

  metric_query {
    id = "visible"
    metric {
      namespace   = "AWS/SQS"
      metric_name = "ApproximateNumberOfMessagesVisible"
      dimensions  = { QueueName = var.queue_name }
      stat        = "Maximum"
      period      = 60
    }
  }

  metric_query {
    id = "in_flight"
    metric {
      namespace   = "AWS/SQS"
      metric_name = "ApproximateNumberOfMessagesNotVisible"
      dimensions  = { QueueName = var.queue_name }
      stat        = "Maximum"
      period      = 60
    }
  }

  metric_query {
    id = "sent"
    metric {
      namespace   = "AWS/SQS"
      metric_name = "NumberOfMessagesSent"
      dimensions  = { QueueName = var.queue_name }
      stat        = "Sum"
      period      = 60
    }
  }

  metric_query {
    id          = "backlog"
    expression  = "visible + in_flight + FILL(sent, 0)"
    label       = "Visible + in flight + sent"
    return_data = true
  }
}

# ---------------------------------------------------------------------------------------------------------------------
# Mode backlog_per_task
# ---------------------------------------------------------------------------------------------------------------------

# Target tracking on backlog per task: m1 / m2 with m1 = visible messages and m2 = running tasks (Container Insights,
# enabled on the cluster for exactly this, ADR-019). Target = acceptable latency / average processing time.
# Application Auto Scaling creates and deletes the TargetTracking-* alarms itself. Scale-in is proportional too: once the
# backlog per task stays under 90 % of the target for 15 minutes the count shrinks (to 0 when the queue is empty); it
# counts only visible messages, so task scale-in protection and the SIGTERM drain keep in-flight work safe (E3 compares
# this with the step mode's explicit visible + in-flight + sent rule).
resource "aws_appautoscaling_policy" "backlog_per_task" {
  count = local.backlog_mode ? 1 : 0

  name               = "${local.name}-backlog-per-task"
  service_namespace  = aws_appautoscaling_target.this.service_namespace
  scalable_dimension = aws_appautoscaling_target.this.scalable_dimension
  resource_id        = aws_appautoscaling_target.this.resource_id
  policy_type        = "TargetTrackingScaling"

  target_tracking_scaling_policy_configuration {
    target_value       = var.backlog_target
    scale_out_cooldown = 60
    scale_in_cooldown  = 120

    customized_metric_specification {
      metrics {
        id          = "m1"
        label       = "Visible messages"
        return_data = false
        metric_stat {
          stat = "Average"
          metric {
            namespace   = "AWS/SQS"
            metric_name = "ApproximateNumberOfMessagesVisible"
            dimensions {
              name  = "QueueName"
              value = var.queue_name
            }
          }
        }
      }

      metrics {
        id          = "m2"
        label       = "Running tasks"
        return_data = false
        metric_stat {
          stat = "Average"
          metric {
            namespace   = "ECS/ContainerInsights"
            metric_name = "RunningTaskCount"
            dimensions {
              name  = "ClusterName"
              value = var.cluster_name
            }
            dimensions {
              name  = "ServiceName"
              value = aws_ecs_service.this.name
            }
          }
        }
      }

      metrics {
        id          = "e1"
        label       = "Backlog per task"
        expression  = "m1 / m2"
        return_data = true
      }
    }
  }
}

# Target tracking scales proportionally to current capacity, so it cannot leave zero (m2 = 0 makes m1 / m2 invalid).
# A single step [0, inf) -> ExactCapacity 1 handles 0 -> 1. The alarm only breaches while the lane runs no task:
# an unguarded "visible > 0" alarm would stay in ALARM under any backlog and keep re-applying ExactCapacity 1, scaling
# a busy lane back down to one task whenever target tracking is not scaling out at the same moment.
resource "aws_appautoscaling_policy" "scale_from_zero" {
  count = local.backlog_mode ? 1 : 0

  name               = "${local.name}-scale-from-zero"
  service_namespace  = aws_appautoscaling_target.this.service_namespace
  scalable_dimension = aws_appautoscaling_target.this.scalable_dimension
  resource_id        = aws_appautoscaling_target.this.resource_id
  policy_type        = "StepScaling"

  step_scaling_policy_configuration {
    adjustment_type         = "ExactCapacity"
    cooldown                = 60
    metric_aggregation_type = "Maximum"

    step_adjustment {
      metric_interval_lower_bound = 0
      scaling_adjustment          = 1
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "from_zero" {
  count = local.backlog_mode ? 1 : 0

  alarm_name          = "${var.name_prefix}-${var.lane}-from-zero"
  alarm_description   = "Start ${local.name} from zero: messages waiting in ${var.queue_name} and no running task (target tracking cannot leave 0)."
  evaluation_periods  = 1
  datapoints_to_alarm = 1
  comparison_operator = "GreaterThanThreshold"
  threshold           = 0
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_appautoscaling_policy.scale_from_zero[0].arn]

  metric_query {
    id = "visible"
    metric {
      namespace   = "AWS/SQS"
      metric_name = "ApproximateNumberOfMessagesVisible"
      dimensions  = { QueueName = var.queue_name }
      stat        = "Maximum"
      period      = 60
    }
  }

  metric_query {
    id = "running"
    metric {
      namespace   = "ECS/ContainerInsights"
      metric_name = "RunningTaskCount"
      dimensions  = { ClusterName = var.cluster_name, ServiceName = aws_ecs_service.this.name }
      stat        = "Maximum"
      period      = 60
    }
  }

  metric_query {
    id          = "idle_with_backlog"
    expression  = "IF(visible > 0 AND FILL(running, 0) == 0, 1, 0)"
    label       = "Backlog waiting with no running task"
    return_data = true
  }
}
