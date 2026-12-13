variable "name_prefix" {
  description = "Resource name prefix, e.g. uc15-dev."
  type        = string
}

variable "lane" {
  description = "Worker lane: live or backfill (ADR-013)."
  type        = string

  validation {
    condition     = contains(["live", "backfill"], var.lane)
    error_message = "lane must be live or backfill."
  }
}

variable "region" {
  description = "AWS region (also passed to the container as AWS_REGION)."
  type        = string
}

variable "account_id" {
  description = "AWS account ID (trust-policy conditions)."
  type        = string
}

variable "cluster_name" {
  description = "ECS cluster name."
  type        = string
}

variable "cluster_arn" {
  description = "ECS cluster ARN."
  type        = string
}

variable "image_uri" {
  description = "Image for the first task definition revision (<repo>:sha-<git sha>); CI owns later revisions (ADR-007)."
  type        = string

  validation {
    condition     = can(regex(":sha-[0-9a-f]{7,40}$", var.image_uri))
    error_message = "image_uri must be tagged sha-<git sha> (never latest)."
  }
}

variable "cpu" {
  description = "Task vCPU units."
  type        = number
  default     = 512
}

variable "memory" {
  description = "Task memory (MiB)."
  type        = number
  default     = 1024
}

variable "capacity_strategy" {
  description = "Capacity provider strategy (architecture §9): live = Spot 3 / On-Demand 1, backfill = Spot only."
  type = list(object({
    capacity_provider = string
    weight            = number
    base              = optional(number, 0)
  }))

  validation {
    condition     = length(var.capacity_strategy) > 0 && alltrue([for s in var.capacity_strategy : contains(["FARGATE", "FARGATE_SPOT"], s.capacity_provider)])
    error_message = "capacity_strategy needs at least one FARGATE or FARGATE_SPOT entry."
  }
}

variable "min_tasks" {
  description = "Scalable target minimum (0 = scale to zero when idle)."
  type        = number
  default     = 0
}

variable "max_tasks" {
  description = "Scalable target maximum (raise above 20 only with human approval and a quota check)."
  type        = number

  validation {
    condition     = var.max_tasks >= 1 && var.max_tasks <= 20
    error_message = "max_tasks must be 1-20."
  }
}

variable "scaling_mode" {
  description = "step_visible (brief: step scaling on ApproximateNumberOfMessagesVisible) or backlog_per_task (target tracking on visible / RunningTaskCount + a 0 -> 1 step; Phase 4 comparison)."
  type        = string
  default     = "step_visible"

  validation {
    condition     = contains(["step_visible", "backlog_per_task"], var.scaling_mode)
    error_message = "scaling_mode must be step_visible or backlog_per_task."
  }
}

variable "backlog_target" {
  description = "backlog_per_task target: acceptable latency / average processing time in messages per running task (architecture §10: 60 s / 0.5 s = 120; recompute from E1)."
  type        = number
  default     = 120

  validation {
    condition     = var.backlog_target >= 1 && var.backlog_target <= 10000
    error_message = "backlog_target must be between 1 and 10000 messages per task."
  }
}

variable "scale_out_steps" {
  description = "Step adjustments relative to threshold 0 (architecture §10): lower bound inclusive, null = unbounded."
  type = list(object({
    lower  = number
    upper  = optional(number)
    change = number
  }))
  default = [
    { lower = 0, upper = 50, change = 1 },
    { lower = 50, upper = 200, change = 2 },
    { lower = 200, upper = 1000, change = 4 },
    { lower = 1000, change = 8 },
  ]
}

variable "queue_name" {
  description = "Lane queue name (scaling metrics)."
  type        = string
}

variable "queue_arn" {
  description = "Lane queue ARN (task role)."
  type        = string
}

variable "secrets" {
  description = "Container environment variable name -> Parameter Store ARN (02-contracts §7, ADR-025)."
  type        = map(string)
}

variable "parameter_path_arn" {
  description = "ARN pattern the execution role may read, e.g. arn:aws:ssm:<region>:<acct>:parameter/uc15/dev/worker/*."
  type        = string
}

variable "kms_key_arn" {
  description = "Project CMK (originals, table, SecureString, logs)."
  type        = string
}

variable "originals_bucket_arn" {
  description = "Originals bucket ARN (read uploads/*)."
  type        = string
}

variable "thumbnails_bucket_arn" {
  description = "Thumbnails bucket ARN (write t/*)."
  type        = string
}

variable "table_arn" {
  description = "Images table ARN."
  type        = string
}

variable "subnet_ids" {
  description = "Task subnets (public or private per private_networking)."
  type        = list(string)
}

variable "security_group_ids" {
  description = "Task security groups."
  type        = list(string)
}

variable "assign_public_ip" {
  description = "true in public mode (no NAT), false in private mode with VPC endpoints."
  type        = bool
}

variable "log_group_prefix" {
  description = "Log group prefix, e.g. /uc15/dev."
  type        = string
}

variable "log_retention_days" {
  description = "CloudWatch Logs retention."
  type        = number
  default     = 14

  validation {
    condition     = var.log_retention_days == 14
    error_message = "Log retention is fixed at 14 days."
  }
}

variable "stop_timeout" {
  description = "Seconds between SIGTERM and SIGKILL (Fargate max 120); SHUTDOWN_GRACE_S must be lower."
  type        = number
  default     = 110
}

variable "alarm_topic_arn" {
  description = "SNS topic the lane's alarms notify."
  type        = string
}

variable "error_rate_threshold_pct" {
  description = "Error-rate alarm (and deploy rollback) threshold, percent of processed messages per minute."
  type        = number
  default     = 20

  validation {
    condition     = var.error_rate_threshold_pct > 0 && var.error_rate_threshold_pct < 100
    error_message = "error_rate_threshold_pct must be between 0 and 100."
  }
}
