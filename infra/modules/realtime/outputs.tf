output "websocket_url" {
  description = "wss:// URL clients connect to (append ?topic=firehose or ?topic=image:<uuid>); goes to site/config.json ws_url."
  value       = "wss://${aws_apigatewayv2_api.ws.id}.execute-api.${var.region}.${data.aws_partition.current.dns_suffix}/${var.stage_name}"
}

output "websocket_api_id" {
  description = "WebSocket API ID."
  value       = aws_apigatewayv2_api.ws.id
}

output "connections_table_name" {
  description = "Connections table name."
  value       = aws_dynamodb_table.connections.name
}

output "connections_table_arn" {
  description = "Connections table ARN."
  value       = aws_dynamodb_table.connections.arn
}

output "function_names" {
  description = "Lambda function names keyed ws_connect, ws_disconnect, broadcast, events_relay, stats (CI deploy targets)."
  value       = { for k, f in aws_lambda_function.this : k => f.function_name }
}

output "function_arns" {
  description = "Lambda function ARNs keyed like function_names."
  value       = { for k, f in aws_lambda_function.this : k => f.arn }
}

output "stats_function_arn" {
  description = "ARN of the stats Lambda (for an HTTP API integration created elsewhere)."
  value       = aws_lambda_function.this["stats"].arn
}

output "stats_function_invoke_arn" {
  description = "Invoke ARN of the stats Lambda (integration_uri)."
  value       = aws_lambda_function.this["stats"].invoke_arn
}

output "kms_key_user_role_arns" {
  description = "Roles that use the project key through DynamoDB; name them in modules/security key_user_role_arns."
  value       = [for k in ["ws_connect", "ws_disconnect", "broadcast", "events_relay"] : aws_iam_role.function[k].arn]
}

output "log_group_names" {
  description = "Log groups of this module (functions and WebSocket access log)."
  value       = concat([for g in aws_cloudwatch_log_group.function : g.name], [aws_cloudwatch_log_group.ws_access.name])
}
