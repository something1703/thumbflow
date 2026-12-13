variable "name_prefix" {
  description = "Resource name prefix, e.g. uc15-dev."
  type        = string
}

variable "project" {
  description = "Project name; Parameter Store paths are /<project>/<env>/api/."
  type        = string
  default     = "uc15"
}

variable "env" {
  description = "Environment name (dev, staging)."
  type        = string
}

variable "region" {
  description = "AWS region (ViaService conditions, ARNs)."
  type        = string
}

variable "account_id" {
  description = "AWS account ID (trust-policy and ARN scoping)."
  type        = string
}

variable "originals_bucket_name" {
  description = "Originals bucket name; written to /<project>/<env>/api/ORIGINALS_BUCKET."
  type        = string
}

variable "originals_bucket_arn" {
  description = "Originals bucket ARN; the role may s3:PutObject only under uploads/* (presigned POST is signed with it)."
  type        = string
}

variable "table_name" {
  description = "Images (ledger) table name; written to /<project>/<env>/api/TABLE_NAME."
  type        = string
}

variable "table_arn" {
  description = "Images (ledger) table ARN; the role gets PutItem/GetItem on it only."
  type        = string
}

variable "kms_key_arn" {
  description = "Project CMK (encrypts originals and the ledger; also used for the log groups)."
  type        = string
}

variable "alarm_topic_arn" {
  description = "SNS topic that receives the canary alarms (ALARM and OK)."
  type        = string
}

variable "package_path" {
  description = "Path of the first Lambda zip (services/upload_api/build.sh -> dist/upload-api.zip). Only used at creation: CI owns the code afterwards (ignore_changes), like the worker task definition (ADR-007)."
  type        = string
}

variable "log_group_prefix" {
  description = "Log group prefix covered by the key policy for CloudWatch Logs, e.g. /uc15/dev."
  type        = string

  validation {
    condition     = can(regex("^/[a-z0-9/_-]+$", var.log_group_prefix)) && !endswith(var.log_group_prefix, "/")
    error_message = "log_group_prefix must look like /uc15/dev (leading slash, no trailing slash)."
  }
}

variable "log_retention_days" {
  description = "CloudWatch Logs retention for the function and the API access logs (CLAUDE.md: 14 days)."
  type        = number
  default     = 14

  validation {
    condition     = contains([1, 3, 5, 7, 14, 30, 60, 90], var.log_retention_days)
    error_message = "log_retention_days must be a valid CloudWatch Logs retention value up to 90."
  }
}

variable "lambda_log_level" {
  description = "Powertools log level of the function."
  type        = string
  default     = "INFO"

  validation {
    condition     = contains(["DEBUG", "INFO", "WARNING", "ERROR"], var.lambda_log_level)
    error_message = "lambda_log_level must be DEBUG, INFO, WARNING or ERROR."
  }
}

variable "memory_size" {
  description = "Function memory in MiB (architecture §11: 256)."
  type        = number
  default     = 256

  validation {
    condition     = var.memory_size >= 128 && var.memory_size <= 1024
    error_message = "memory_size must be between 128 and 1024 MiB."
  }
}

variable "timeout_s" {
  description = "Function timeout in seconds (architecture §11: 10)."
  type        = number
  default     = 10

  validation {
    condition     = var.timeout_s >= 1 && var.timeout_s <= 29
    error_message = "timeout_s must be 1-29 (HTTP API integrations time out at 30 s)."
  }
}

variable "throttling_burst_limit" {
  description = "Default-stage throttling burst (architecture §11: 50)."
  type        = number
  default     = 50

  validation {
    condition     = var.throttling_burst_limit >= 1
    error_message = "throttling_burst_limit must be at least 1."
  }
}

variable "throttling_rate_limit" {
  description = "Default-stage throttling steady-state requests per second (architecture §11: 25)."
  type        = number
  default     = 25

  validation {
    condition     = var.throttling_rate_limit >= 1
    error_message = "throttling_rate_limit must be at least 1."
  }
}

variable "max_bytes" {
  description = "Largest upload accepted, written to /<project>/<env>/api/MAX_BYTES and into the presigned POST content-length-range (15 MiB)."
  type        = number
  default     = 15728640

  validation {
    condition     = var.max_bytes > 0 && var.max_bytes <= 5368709120
    error_message = "max_bytes must be between 1 and 5 GiB."
  }
}

variable "allowed_content_types" {
  description = "Content types the API signs uploads for (ALLOWED_TYPES). SVG and anything outside jpeg/png/webp is refused by design."
  type        = list(string)
  default     = ["image/jpeg", "image/png", "image/webp"]

  validation {
    condition     = length(var.allowed_content_types) > 0 && alltrue([for t in var.allowed_content_types : contains(["image/jpeg", "image/png", "image/webp"], t)])
    error_message = "allowed_content_types must be a non-empty subset of image/jpeg, image/png, image/webp."
  }
}

variable "post_expiry_s" {
  description = "Presigned POST lifetime in seconds (300; the POST embeds the role session token, keep it short)."
  type        = number
  default     = 300

  validation {
    condition     = var.post_expiry_s >= 30 && var.post_expiry_s <= 900
    error_message = "post_expiry_s must be between 30 and 900 seconds."
  }
}

variable "cdn_base" {
  description = "Base of the thumbnail URLs returned by GET /v1/images/{id}: \"/\" = same origin as the UI (CloudFront), or https://<domain>. Parameter Store cannot hold an empty string, hence \"/\"."
  type        = string
  default     = "/"

  validation {
    condition     = var.cdn_base == "/" || can(regex("^https://[a-z0-9.-]+/?$", var.cdn_base))
    error_message = "cdn_base must be \"/\" or https://<host>."
  }
}

variable "deployment_config_name" {
  description = "CodeDeploy Lambda deployment configuration (ADR-026: canary 10 % for 5 minutes)."
  type        = string
  default     = "CodeDeployDefault.LambdaCanary10Percent5Minutes"

  validation {
    condition     = startswith(var.deployment_config_name, "CodeDeployDefault.Lambda")
    error_message = "deployment_config_name must be a CodeDeployDefault.Lambda* configuration."
  }
}

variable "api_5xx_threshold_pct" {
  description = "api-5xx-rate alarm: API Gateway 5xx responses as a percentage of requests over 1 minute (architecture §11: 2)."
  type        = number
  default     = 2

  validation {
    condition     = var.api_5xx_threshold_pct > 0 && var.api_5xx_threshold_pct < 100
    error_message = "api_5xx_threshold_pct must be between 0 and 100 (exclusive)."
  }
}
