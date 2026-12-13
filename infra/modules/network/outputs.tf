output "vpc_id" {
  description = "VPC ID."
  value       = aws_vpc.this.id
}

output "azs" {
  description = "The two Availability Zones in use."
  value       = local.azs
}

output "public_subnet_ids" {
  description = "Public subnets (one per AZ)."
  value       = aws_subnet.public[*].id
}

output "private_subnet_ids" {
  description = "Private subnets (one per AZ), no internet route."
  value       = aws_subnet.private[*].id
}

output "task_subnet_ids" {
  description = "Subnets ECS tasks use in the current mode."
  value       = var.private_networking ? aws_subnet.private[*].id : aws_subnet.public[*].id
}

output "assign_public_ip" {
  description = "Whether tasks get a public IP (public mode only)."
  value       = !var.private_networking
}

output "worker_sg_id" {
  description = "Worker security group (no ingress)."
  value       = aws_security_group.worker.id
}

output "endpoint_sg_id" {
  description = "Interface-endpoint security group (private mode), else null."
  value       = var.private_networking ? aws_security_group.endpoints[0].id : null
}

output "route_table_ids" {
  description = "Public and private route table IDs."
  value       = { public = aws_route_table.public.id, private = aws_route_table.private.id }
}
