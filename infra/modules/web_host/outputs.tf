output "service_name" {
  description = "ECS service of the UI host (null when disabled)."
  value       = one(aws_ecs_service.this[*].name)
}

output "port" {
  description = "Public port of the UI host."
  value       = var.port
}

output "security_group_id" {
  description = "Security group of the UI host (null when disabled)."
  value       = one(aws_security_group.this[*].id)
}
