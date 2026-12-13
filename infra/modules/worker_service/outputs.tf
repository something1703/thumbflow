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

output "scaling_mode" {
  description = "Scaling mode in effect (step_visible or backlog_per_task)."
  value       = var.scaling_mode
}

output "scaling_alarm_names" {
  description = "Scale-out and scale-in alarm names. step_visible: visible / drained. backlog_per_task: the 0 -> 1 alarm and the target-tracking AlarmLow alarm created by Application Auto Scaling (null until known)."
  value = local.step_mode ? {
    out = aws_cloudwatch_metric_alarm.visible[0].alarm_name
    in  = aws_cloudwatch_metric_alarm.drained[0].alarm_name
    } : {
    out = aws_cloudwatch_metric_alarm.from_zero[0].alarm_name
    in  = try(one([for arn in aws_appautoscaling_policy.backlog_per_task[0].alarm_arns : element(split(":alarm:", arn), 1) if strcontains(arn, "AlarmLow")]), null)
  }
}

output "scaling_policy_names" {
  description = "Application Auto Scaling policy names of the active mode (describe-scaling-policies must show exactly these)."
  value = concat(
    aws_appautoscaling_policy.scale_out[*].name,
    aws_appautoscaling_policy.scale_in[*].name,
    aws_appautoscaling_policy.backlog_per_task[*].name,
    aws_appautoscaling_policy.scale_from_zero[*].name,
  )
}

output "error_rate_alarm_name" {
  description = "Error-rate alarm watched by deployments (rollback)."
  value       = aws_cloudwatch_metric_alarm.error_rate.alarm_name
}

output "error_rate_alarm_arn" {
  description = "Error-rate alarm ARN (dashboard alarm widget)."
  value       = aws_cloudwatch_metric_alarm.error_rate.arn
}
