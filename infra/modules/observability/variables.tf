variable "name_prefix" {
  description = "Resource name prefix, e.g. uc15-dev."
  type        = string
}

variable "account_id" {
  description = "Account ID for publisher conditions."
  type        = string
}

variable "kms_key_arn" {
  description = "Project CMK for the SNS topic."
  type        = string
}

variable "alert_email" {
  description = "Alert recipient, read from the SecureString (never from tfvars)."
  type        = string
  sensitive   = true
}

variable "monthly_budget_usd" {
  description = "Monthly cost budget in USD."
  type        = number
  default     = 25

  validation {
    condition     = var.monthly_budget_usd > 0
    error_message = "monthly_budget_usd must be > 0."
  }
}

variable "dlq_names" {
  description = "DLQ names keyed by lane; each gets a not-empty alarm."
  type        = map(string)
}

variable "live_queue_name" {
  description = "Live queue name for the oldest-message-age alarm."
  type        = string
}

variable "oldest_age_threshold_s" {
  description = "Alarm when the oldest live message is older than this for 5 minutes."
  type        = number
  default     = 300
}

variable "region" {
  description = "Region for dashboard widgets."
  type        = string
}

variable "cluster_name" {
  description = "ECS cluster (dashboard task counts, task-replaced rule)."
  type        = string
}

variable "cluster_arn" {
  description = "ECS cluster ARN; the task-replaced rule matches only this cluster."
  type        = string
}

variable "queue_names" {
  description = "Work queue names keyed by lane."
  type        = map(string)
}

variable "worker_services" {
  description = "Per lane: ECS service name, log group and error-rate alarm name."
  type = map(object({
    service_name         = string
    log_group_name       = string
    error_rate_alarm_arn = string
  }))
}

variable "slo_p95_ms" {
  description = "Live-lane SLO: p95 EndToEndMs above this for 5 minutes alarms."
  type        = number
  default     = 10000
}

variable "runbook_url" {
  description = "Runbook link shown on the dashboard."
  type        = string
}

variable "error_rate_threshold_pct" {
  description = "Worker error-rate alarm threshold, drawn on the dashboard (must match worker_service)."
  type        = number
  default     = 20
}
