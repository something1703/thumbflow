output "repository_urls" {
  description = "ECR repository URLs keyed by short name (worker, loadgen)."
  value       = { for k, r in aws_ecr_repository.this : k => r.repository_url }
}

output "repository_arns" {
  description = "ECR repository ARNs keyed by short name."
  value       = { for k, r in aws_ecr_repository.this : k => r.arn }
}

output "cluster_name" {
  description = "ECS cluster name."
  value       = aws_ecs_cluster.this.name
}

output "cluster_arn" {
  description = "ECS cluster ARN."
  value       = aws_ecs_cluster.this.arn
}
