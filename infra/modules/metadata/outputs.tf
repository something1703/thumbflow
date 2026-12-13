output "table_name" {
  description = "Images ledger table name."
  value       = aws_dynamodb_table.images.name
}

output "table_arn" {
  description = "Images ledger table ARN."
  value       = aws_dynamodb_table.images.arn
}

output "stream_arn" {
  description = "Images table stream ARN (realtime layer)."
  value       = aws_dynamodb_table.images.stream_arn
}
