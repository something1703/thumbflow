variable "name_prefix" {
  description = "Resource name prefix, e.g. uc15-dev."
  type        = string
}

variable "account_id" {
  description = "AWS account id (trust-policy confused-deputy condition)."
  type        = string

  validation {
    condition     = can(regex("^[0-9]{12}$", var.account_id))
    error_message = "account_id must be 12 digits."
  }
}

variable "region" {
  description = "AWS region of the task and its logs."
  type        = string
}

variable "repository_url" {
  description = "ECR repository URL of the loadgen image (uc15-<env>/loadgen)."
  type        = string
}

variable "repository_arn" {
  description = "ECR repository ARN of the loadgen image."
  type        = string
}

variable "image_tag" {
  description = "Immutable image tag (sha-<git sha>); never latest."
  type        = string

  validation {
    condition     = can(regex("^sha-[0-9a-f]{7,40}$", var.image_tag)) || var.image_tag == "unbuilt"
    error_message = "image_tag must be sha-<git sha> (or \"unbuilt\" before the first push)."
  }
}

variable "runs_bucket_arn" {
  description = "Runs bucket ARN: corpus/ is read, runs/<run_id>/ is written."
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
  description = "Log retention (project rule: 14 days)."
  type        = number
  default     = 14

  validation {
    condition     = var.log_retention_days == 14
    error_message = "Log retention is 14 days everywhere in this project."
  }
}

variable "cpu" {
  description = "Task CPU units (1 vCPU per 5A.2)."
  type        = number
  default     = 1024
}

variable "memory" {
  description = "Task memory MiB (2 GB per 5A.2)."
  type        = number
  default     = 2048
}
