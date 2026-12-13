output "alerts_topic_arn" {
  description = "SNS topic every alarm notifies."
  value       = aws_sns_topic.alerts.arn
}

output "alarm_names" {
  description = "Alarm names created by this module."
  value = concat(
    [for a in aws_cloudwatch_metric_alarm.dlq_not_empty : a.alarm_name],
    [aws_cloudwatch_metric_alarm.live_oldest_age.alarm_name, aws_cloudwatch_metric_alarm.slo_latency.alarm_name],
  )
}

output "budget_name" {
  description = "Monthly budget name."
  value       = aws_budgets_budget.monthly.name
}

output "dashboard_name" {
  description = "CloudWatch dashboard for the pipeline."
  value       = aws_cloudwatch_dashboard.pipeline.dashboard_name
}

output "task_replaced_rule" {
  description = "EventBridge rule that emails when ECS replaces a worker task."
  value       = aws_cloudwatch_event_rule.task_replaced.name
}

output "query_names" {
  description = "Saved Logs Insights queries."
  value       = [for q in aws_cloudwatch_query_definition.this : q.name]
}

output "live_oldest_age_alarm_arn" {
  description = "Live oldest-message-age alarm: the FIS experiment's stop condition (workers not keeping up)."
  value       = aws_cloudwatch_metric_alarm.live_oldest_age.arn
}
