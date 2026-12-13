output "task_family" {
  description = "Task definition family started by `make load-remote`."
  value       = aws_ecs_task_definition.this.family
}

output "task_definition_arn" {
  description = "Latest task definition revision."
  value       = aws_ecs_task_definition.this.arn
}

output "task_role_arn" {
  description = "Task role (corpus read, client log write)."
  value       = aws_iam_role.task.arn
}

output "execution_role_arn" {
  description = "Execution role (image pull, logs)."
  value       = aws_iam_role.execution.arn
}

output "log_group_name" {
  description = "Loadgen log group."
  value       = aws_cloudwatch_log_group.this.name
}
