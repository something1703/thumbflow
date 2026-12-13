variable "name_prefix" {
  description = "Resource name prefix, e.g. uc15-dev."
  type        = string
}

variable "log_group_prefix" {
  description = "CloudWatch log group prefix, e.g. /uc15/dev."
  type        = string
}

variable "region" {
  description = "Home region (endpoint service names)."
  type        = string
}

variable "vpc_cidr" {
  description = "VPC CIDR (/16): dev 10.40.0.0/16, staging 10.41.0.0/16."
  type        = string

  validation {
    condition     = can(cidrhost(var.vpc_cidr, 0)) && endswith(var.vpc_cidr, "/16")
    error_message = "vpc_cidr must be a valid /16 CIDR."
  }
}

variable "private_networking" {
  description = "true: tasks in private subnets, AWS reached via interface endpoints (bills hourly). false: public subnets, no inbound (ADR-023)."
  type        = bool
}

variable "interface_endpoints" {
  description = "Interface endpoint services created in private mode (verify against the ECS-on-Fargate VPC endpoint docs)."
  type        = list(string)
  default     = ["ecr.api", "ecr.dkr", "logs", "sqs", "ssm", "ecs"] # no ssmmessages: ECS Exec is off (ADR-031)
}

variable "kms_key_arn" {
  description = "CMK used to encrypt the flow-log group."
  type        = string
}

variable "log_retention_days" {
  description = "Retention for the flow-log group."
  type        = number
  default     = 14
}
