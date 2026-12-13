# slo-latency (architecture §15): p95 upload -> thumbnail for the live lane. Only meaningful under load, so an idle
# system (no EndToEndMs datapoints) is notBreaching / INSUFFICIENT_DATA, never ALARM.
resource "aws_cloudwatch_metric_alarm" "slo_latency" {
  alarm_name          = "${var.name_prefix}-slo-latency"
  alarm_description   = "Live p95 EndToEndMs above ${var.slo_p95_ms} ms for 5 minutes: uploads wait too long for thumbnails."
  namespace           = "UC15/Pipeline"
  metric_name         = "EndToEndMs"
  dimensions          = { Lane = "live" }
  extended_statistic  = "p95"
  period              = 60
  evaluation_periods  = 5
  datapoints_to_alarm = 5
  comparison_operator = "GreaterThanThreshold"
  threshold           = var.slo_p95_ms
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}
