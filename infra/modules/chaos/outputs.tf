output "experiment_template_id" {
  description = "FIS experiment template ID (aws fis start-experiment --experiment-template-id); null when disabled."
  value       = one(aws_fis_experiment_template.stop_half_workers[*].id)
}

output "experiment_template_name" {
  description = "Experiment template name tag (uc15-<env>-stop-half-workers, architecture §16); null when disabled."
  value       = var.enabled ? local.template : null
}

output "role_arn" {
  description = "FIS experiment role ARN; null when disabled."
  value       = one(aws_iam_role.fis[*].arn)
}

output "log_group_name" {
  description = "Experiment log group; null when disabled."
  value       = one(aws_cloudwatch_log_group.fis[*].name)
}
