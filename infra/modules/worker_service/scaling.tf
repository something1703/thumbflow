# Autoscaling on queue depth (architecture §10, ADR-006). Mode step_visible is the brief's requirement.
resource "aws_appautoscaling_target" "this" {
  service_namespace  = "ecs"
  scalable_dimension = "ecs:service:DesiredCount"
  resource_id        = "service/${var.cluster_name}/${aws_ecs_service.this.name}"
  min_capacity       = var.min_tasks
  max_capacity       = var.max_tasks

  lifecycle {
    precondition {
      condition     = var.scaling_mode == "step_visible"
      error_message = "scaling_mode backlog_per_task arrives in Phase 4."
    }
  }
}

resource "aws_appautoscaling_policy" "scale_out" {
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
  alarm_actions       = [aws_appautoscaling_policy.scale_out.arn]
}

resource "aws_appautoscaling_policy" "scale_in" {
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
  alarm_name          = "${var.name_prefix}-${var.lane}-drained"
  alarm_description   = "Scale ${local.name} to zero: ${var.queue_name} empty, nothing in flight and nothing sent for 3 minutes."
  evaluation_periods  = 3
  datapoints_to_alarm = 3
  comparison_operator = "LessThanOrEqualToThreshold"
  threshold           = 0
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_appautoscaling_policy.scale_in.arn]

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
