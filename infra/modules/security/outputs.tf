output "kms_key_arn" {
  description = "Project CMK ARN."
  value       = aws_kms_key.data.arn
}

output "kms_key_id" {
  description = "Project CMK key ID."
  value       = aws_kms_key.data.key_id
}

output "kms_alias" {
  description = "Project CMK alias name."
  value       = aws_kms_alias.data.name
}

output "parameter_prefix" {
  description = "Parameter Store path prefix for this environment, e.g. /uc15/dev."
  value       = local.param_prefix
}

output "parameter_arns" {
  description = "ARN of every config parameter, keyed like var.parameters."
  value       = { for k, p in aws_ssm_parameter.config : k => p.arn }
}

output "alert_email" {
  description = "Alert email read from the SecureString (sensitive)."
  value       = data.aws_ssm_parameter.alert_email.value
  sensitive   = true
}
