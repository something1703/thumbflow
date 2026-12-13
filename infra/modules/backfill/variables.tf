variable "name_prefix" {
  description = "Resource name prefix, e.g. uc15-dev."
  type        = string
}

variable "account_id" {
  description = "AWS account ID."
  type        = string

  validation {
    condition     = can(regex("^[0-9]{12}$", var.account_id))
    error_message = "account_id must be a 12-digit AWS account ID."
  }
}

variable "queue_arn" {
  description = "Backfill queue ARN (the enqueue Lambda may only send to this queue)."
  type        = string
}

variable "queue_url" {
  description = "Backfill queue URL, passed to the Lambda as QUEUE_URL."
  type        = string

  validation {
    condition     = startswith(var.queue_url, "https://")
    error_message = "queue_url must be an https:// SQS queue URL."
  }
}

variable "runs_bucket_arn" {
  description = "Runs bucket ARN."
  type        = string
}

variable "batch_prefix" {
  description = "Key prefix inside the runs bucket for Batch Operations data: manifests/ and reports/ below it (no leading or trailing slash)."
  type        = string
  default     = "batch"

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9/_-]*[a-z0-9]$", var.batch_prefix))
    error_message = "batch_prefix must be a slash-separated lowercase prefix without leading or trailing slash."
  }
}

variable "kms_key_arn" {
  description = "Project CMK (encrypts the Lambda log group; its key policy allows log groups under /uc15/<env>/)."
  type        = string
}

variable "log_group_prefix" {
  description = "Log group prefix, e.g. /uc15/dev (must match the CMK key policy's log-group condition)."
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

variable "package_path" {
  description = "Path to the initial deployment zip (services/backfill_enqueue/dist/backfill_enqueue.zip, built by `make lambdas`). Terraform creates the function from it once; CI owns later code (ignore_changes on filename and source_code_hash)."
  type        = string

  validation {
    condition     = endswith(var.package_path, ".zip")
    error_message = "package_path must point at a .zip file."
  }
}

variable "spec_version" {
  description = "Thumbnail spec version a job backfills to when the job itself carries no spec_version argument (contracts §3; v2 adds xl)."
  type        = number
  default     = 2

  validation {
    condition     = var.spec_version >= 1 && var.spec_version == floor(var.spec_version)
    error_message = "spec_version must be a positive integer."
  }
}

variable "memory_size" {
  description = "Lambda memory (MiB). One SendMessage per invocation needs the minimum."
  type        = number
  default     = 128
}

variable "timeout" {
  description = "Lambda timeout (seconds)."
  type        = number
  default     = 30

  validation {
    condition     = var.timeout >= 5 && var.timeout <= 900
    error_message = "timeout must be 5-900 seconds."
  }
}
