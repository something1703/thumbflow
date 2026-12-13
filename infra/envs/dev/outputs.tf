output "stack" {
  description = "Everything the stack exposes (buckets, queues, table, ECR, KMS, network)."
  value       = module.stack
}
