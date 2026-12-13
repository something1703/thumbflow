variable "name_prefix" {
  description = "Resource name prefix, e.g. uc15-dev. Alarms named \"<name_prefix>-*\" are relayed to viewers."
  type        = string
}

variable "region" {
  description = "Home region (endpoint URLs and ARNs)."
  type        = string
}

variable "account_id" {
  description = "Account ID (ARNs of the ECS services and the HTTP API route)."
  type        = string
}

variable "stage_name" {
  description = "WebSocket API stage, the last path segment of websocket_url (e.g. dev, staging)."
  type        = string

  validation {
    condition     = can(regex("^[a-zA-Z0-9_-]{1,32}$", var.stage_name))
    error_message = "stage_name must be 1-32 characters of letters, digits, '_' or '-'."
  }
}

variable "kms_key_arn" {
  description = "Project CMK: encrypts the connections table and log groups; the roles may use it via DynamoDB (images table stream and connections table)."
  type        = string
}

variable "images_stream_arn" {
  description = "Stream ARN of the images ledger table (modules/metadata output stream_arn)."
  type        = string
}

variable "cluster_name" {
  description = "ECS cluster name (stats DescribeServices, service-name context)."
  type        = string
}

variable "cluster_arn" {
  description = "ECS cluster ARN; the task and service EventBridge rules match only this cluster."
  type        = string
}

variable "worker_service_names" {
  description = "ECS worker service name per lane; keys must be exactly live and backfill."
  type        = map(string)

  validation {
    condition     = toset(keys(var.worker_service_names)) == toset(["live", "backfill"])
    error_message = "worker_service_names must have exactly the keys live and backfill."
  }
}

variable "queues" {
  description = "URL and ARN of the four queues; keys must be exactly live, live_dlq, backfill, backfill_dlq."
  type = map(object({
    url = string
    arn = string
  }))

  validation {
    condition     = toset(keys(var.queues)) == toset(["live", "live_dlq", "backfill", "backfill_dlq"])
    error_message = "queues must have exactly the keys live, live_dlq, backfill, backfill_dlq."
  }
}

variable "scaling_mode" {
  description = "Scaling mode reported by GET /v1/stats."
  type        = string
  default     = "step_visible"

  validation {
    condition     = contains(["step_visible", "backlog_per_task"], var.scaling_mode)
    error_message = "scaling_mode must be step_visible or backlog_per_task."
  }
}

variable "malware_gate" {
  description = "Malware gate flag reported by GET /v1/stats."
  type        = bool
  default     = false
}

variable "package_path" {
  description = "Path of the initial Lambda zip (services/realtime ./build.sh -> dist/realtime.zip). Only used on first create: CI owns the code afterwards (ignore_changes)."
  type        = string
}

variable "log_group_prefix" {
  description = "Log group prefix, e.g. /uc15/dev; must match the project key policy's log-group pattern."
  type        = string
}

variable "log_retention_days" {
  description = "CloudWatch Logs retention for every log group of this module."
  type        = number
  default     = 14
}

variable "log_level" {
  description = "Powertools log level."
  type        = string
  default     = "INFO"
}

variable "connection_ttl_seconds" {
  description = "Connection item lifetime; API Gateway closes WebSocket connections after 2 h anyway."
  type        = number
  default     = 7200

  validation {
    condition     = var.connection_ttl_seconds >= 60 && var.connection_ttl_seconds <= 86400
    error_message = "connection_ttl_seconds must be between 60 and 86400."
  }
}

variable "stats_cache_seconds" {
  description = "In-memory cache of the stats Lambda (the CloudFront cache is the 2 s Cache-Control)."
  type        = number
  default     = 1
}

variable "stage_rate_limit" {
  description = "WebSocket stage throttle: steady-state requests per second (connects and client frames)."
  type        = number
  default     = 50
}

variable "stage_burst_limit" {
  description = "WebSocket stage throttle: burst."
  type        = number
  default     = 100
}

variable "http_api_id" {
  description = "ID of the HTTP API that serves the upload API (modules/upload_api). Used only when enable_stats_route is true."
  type        = string
  default     = null
}

variable "enable_stats_route" {
  description = "Add GET /v1/stats (integration, route, invoke permission) to http_api_id. A plain bool, not derived from http_api_id, so the count is known at plan time when the API is created in the same apply."
  type        = bool
  default     = false

  validation {
    condition     = !var.enable_stats_route || var.http_api_id != null
    error_message = "enable_stats_route requires http_api_id."
  }
}

variable "stage_access_logs" {
  description = "WebSocket stage access logs. Needs the region-wide API Gateway CloudWatch Logs role (an account setting), so off by default (ADR-036)."
  type        = bool
  default     = false
}
