output "service_name" {
  description = "ECS service name."
  value       = aws_ecs_service.this.name
}

output "task_family" {
  description = "Task definition family (CI registers new revisions of it)."
  value       = aws_ecs_task_definition.this.family
}

output "task_role_arn" {
  description = "Worker task role ARN."
  value       = aws_iam_role.task.arn
}

output "execution_role_arn" {
  description = "Execution role ARN."
  value       = aws_iam_role.execution.arn
}

output "log_group_name" {
  description = "Worker log group."
  value       = aws_cloudwatch_log_group.this.name
}

output "scaling_alarm_names" {
  description = "Scale-out and scale-in alarm names."
  value       = { out = aws_cloudwatch_metric_alarm.visible.alarm_name, in = aws_cloudwatch_metric_alarm.drained.alarm_name }
}

output "error_rate_alarm_name" {
  description = "Error-rate alarm watched by deployments (rollback)."
  value       = aws_cloudwatch_metric_alarm.error_rate.alarm_name
}

output "error_rate_alarm_arn" {
  description = "Error-rate alarm ARN (dashboard alarm widget)."
  value       = aws_cloudwatch_metric_alarm.error_rate.arn
}
