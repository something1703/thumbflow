variable "enabled" {
  description = "Run the UI host (ADR-038). Off once CloudFront serves the site."
  type        = bool
  default     = false
}

variable "name_prefix" {
  description = "Resource name prefix, e.g. uc15-dev."
  type        = string
}

variable "account_id" {
  description = "AWS account id."
  type        = string
}

variable "region" {
  description = "AWS region."
  type        = string
}

variable "vpc_id" {
  description = "VPC of the task."
  type        = string
}

variable "public_subnet_ids" {
  description = "Public subnets (the task gets a public IP; there is no load balancer)."
  type        = list(string)
}

variable "cluster_arn" {
  description = "ECS cluster ARN."
  type        = string
}

variable "repository_url" {
  description = "ECR repository URL of the UI host image."
  type        = string
}

variable "repository_arn" {
  description = "ECR repository ARN of the UI host image."
  type        = string
}

variable "image_tag" {
  description = "Immutable image tag sha-<git sha>; never latest."
  type        = string
  default     = "unbuilt"

  validation {
    condition     = can(regex("^sha-[0-9a-f]{7,40}$", var.image_tag)) || var.image_tag == "unbuilt"
    error_message = "image_tag must be sha-<git sha> (or \"unbuilt\")."
  }
}

variable "bucket_arns" {
  description = "Bucket ARNs by role; site, runs and thumbnails are read."
  type        = map(string)
}

variable "param_prefix" {
  description = "Parameter Store prefix, /uc15/<env>."
  type        = string
}

variable "kms_key_arn" {
  description = "Project key for the log group."
  type        = string
}

variable "log_group_prefix" {
  description = "Log group prefix, /uc15/<env>."
  type        = string
}

variable "log_retention_days" {
  description = "Log retention (14 days project-wide)."
  type        = number
  default     = 14
}

variable "port" {
  description = "Container and public port."
  type        = number
  default     = 8080
}
