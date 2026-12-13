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
