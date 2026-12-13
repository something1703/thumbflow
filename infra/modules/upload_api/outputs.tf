output "api_id" {
  description = "HTTP API ID."
  value       = aws_apigatewayv2_api.this.id
}

output "api_endpoint" {
  description = "HTTP API endpoint, https://<id>.execute-api.<region>.amazonaws.com (no path; the delivery module's /api/* origin)."
  value       = aws_apigatewayv2_api.this.api_endpoint
}

output "function_name" {
  description = "Upload API Lambda function name."
  value       = aws_lambda_function.this.function_name
}

output "function_arn" {
  description = "Upload API Lambda function ARN (unqualified)."
  value       = aws_lambda_function.this.arn
}

output "alias_name" {
  description = "Alias that carries live traffic (CodeDeploy shifts it)."
  value       = aws_lambda_alias.live.name
}

output "alias_arn" {
  description = "ARN of the live alias (the API integration target)."
  value       = aws_lambda_alias.live.arn
}

output "role_arn" {
  description = "Lambda execution role ARN (add it to the project key policy's key_user_role_arns)."
  value       = aws_iam_role.lambda.arn
}

output "codedeploy_app" {
  description = "CodeDeploy application name (compute platform Lambda)."
  value       = aws_codedeploy_app.this.name
}

output "deployment_group" {
  description = "CodeDeploy deployment group name."
  value       = aws_codedeploy_deployment_group.this.deployment_group_name
}

output "deployment_config" {
  description = "CodeDeploy deployment configuration in effect."
  value       = aws_codedeploy_deployment_group.this.deployment_config_name
}

output "alarm_names" {
  description = "Canary rollback alarm names keyed by short name (api_5xx_rate, lambda_errors)."
  value = {
    api_5xx_rate  = aws_cloudwatch_metric_alarm.api_5xx_rate.alarm_name
    lambda_errors = aws_cloudwatch_metric_alarm.lambda_errors.alarm_name
  }
}

output "log_group_names" {
  description = "Log groups keyed by function and access."
  value = {
    function = aws_cloudwatch_log_group.function.name
    access   = aws_cloudwatch_log_group.access.name
  }
}

output "parameter_prefix" {
  description = "Parameter Store path of the API settings, e.g. /uc15/dev/api."
  value       = local.param_prefix
}
