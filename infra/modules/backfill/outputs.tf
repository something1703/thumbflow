output "function_name" {
  description = "Enqueue Lambda name (CI: aws lambda update-function-code)."
  value       = aws_lambda_function.enqueue.function_name
}

output "function_arn" {
  description = "Enqueue Lambda ARN (the Batch Operations job's LambdaInvoke target)."
  value       = aws_lambda_function.enqueue.arn
}

output "function_role_arn" {
  description = "Enqueue Lambda execution role ARN."
  value       = aws_iam_role.enqueue.arn
}

output "batch_role_arn" {
  description = "Role S3 Batch Operations assumes (create-job --role-arn)."
  value       = aws_iam_role.batch.arn
}

output "log_group_name" {
  description = "Enqueue Lambda log group."
  value       = aws_cloudwatch_log_group.enqueue.name
}

output "batch_prefix" {
  description = "Key prefix in the runs bucket for manifests/ and reports/ (the manifest tool reads it from the stack output)."
  value       = var.batch_prefix
}
