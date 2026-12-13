variable "enabled" {
  description = "Create the FIS template, role and log group (the stack passes a flag). false: nothing is created and every output is null, so an idle environment carries no chaos tooling."
  type        = bool
  default     = false
}

variable "name_prefix" {
  description = "Resource name prefix, e.g. uc15-dev."
  type        = string
}

variable "account_id" {
  description = "AWS account ID (trust-policy conditions)."
  type        = string

  validation {
    condition     = can(regex("^[0-9]{12}$", var.account_id))
    error_message = "account_id must be a 12-digit AWS account ID."
  }
}

variable "region" {
  description = "Home region (ARNs in the role policy)."
  type        = string
}

variable "cluster_name" {
  description = "ECS cluster the experiment may touch."
  type        = string
}

variable "cluster_arn" {
  description = "ECS cluster ARN (scopes ecs:ListTasks and ecs:StopTask)."
  type        = string
}

variable "services" {
  description = "Worker services to target, lane -> ECS service name (architecture §16 targets the live lane; add backfill to include it)."
  type        = map(string)
  default     = {}

  validation {
    condition     = !var.enabled || length(var.services) > 0
    error_message = "services must name at least one worker service when the module is enabled."
  }
}

variable "stop_condition_alarm_arn" {
  description = "CloudWatch alarm that aborts the experiment when it fires (architecture §16: the live-oldest-age alarm)."
  type        = string
  default     = ""

  validation {
    condition     = !var.enabled || can(regex("^arn:aws[a-z-]*:cloudwatch:[a-z0-9-]+:[0-9]{12}:alarm:.+", var.stop_condition_alarm_arn))
    error_message = "stop_condition_alarm_arn must be a CloudWatch alarm ARN when the module is enabled."
  }
}

variable "stop_percent" {
  description = "Share of each service's running tasks to stop (architecture §16: 50)."
  type        = number
  default     = 50

  validation {
    condition     = var.stop_percent >= 1 && var.stop_percent <= 100 && var.stop_percent == floor(var.stop_percent)
    error_message = "stop_percent must be a whole number from 1 to 100."
  }
}

variable "log_group_prefix" {
  description = "Log group prefix, e.g. /uc15/dev; experiment logs go to <prefix>/fis."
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
