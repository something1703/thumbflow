output "queue_urls" {
  description = "Source queue URLs keyed by lane."
  value       = { for k, q in aws_sqs_queue.source : k => q.url }
}

output "queue_arns" {
  description = "Source queue ARNs keyed by lane."
  value       = { for k, q in aws_sqs_queue.source : k => q.arn }
}

output "queue_names" {
  description = "Source queue names keyed by lane."
  value       = { for k, q in aws_sqs_queue.source : k => q.name }
}

output "dlq_urls" {
  description = "DLQ URLs keyed by lane."
  value       = { for k, q in aws_sqs_queue.dlq : k => q.url }
}

output "dlq_arns" {
  description = "DLQ ARNs keyed by lane."
  value       = { for k, q in aws_sqs_queue.dlq : k => q.arn }
}

output "dlq_names" {
  description = "DLQ names keyed by lane."
  value       = { for k, q in aws_sqs_queue.dlq : k => q.name }
}
