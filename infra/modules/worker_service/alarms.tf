# worker-error-rate (architecture §15, ADR-026): watched by the service's deployment `alarms` block, so a revision
# that fails jobs is rolled back automatically. Metric math over the EMF `Processed` metric:
#   errors = Processed{Lane, Outcome=Error}, total = Processed{Lane}; rate = 100 * errors / total when total > 0.
# No traffic -> no datapoints -> notBreaching, so an idle service never trips (and never blocks) a deployment.
resource "aws_cloudwatch_metric_alarm" "error_rate" {
  alarm_name          = "${local.name}-error-rate"
  alarm_description   = "More than ${var.error_rate_threshold_pct}% of ${var.lane} messages failed with Outcome=Error for 2 minutes. Deploys watching this alarm roll back."
  comparison_operator = "GreaterThanThreshold"
  threshold           = var.error_rate_threshold_pct
  evaluation_periods  = 2
  datapoints_to_alarm = 2
  treat_missing_data  = "notBreaching"
  alarm_actions       = [var.alarm_topic_arn]
  ok_actions          = [var.alarm_topic_arn]

  metric_query {
    id          = "rate"
    expression  = "IF(total > 0, 100 * FILL(errors, 0) / total, 0)"
    label       = "error rate %"
    return_data = true
  }

  metric_query {
    id = "errors"
    metric {
      namespace   = "UC15/Pipeline"
      metric_name = "Processed"
      dimensions  = { Lane = var.lane, Outcome = "Error" }
      stat        = "Sum"
      period      = 60
    }
  }

  metric_query {
    id = "total"
    metric {
      namespace   = "UC15/Pipeline"
      metric_name = "Processed"
      dimensions  = { Lane = var.lane }
      stat        = "Sum"
      period      = 60
    }
  }
}
