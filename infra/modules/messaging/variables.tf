variable "name_prefix" {
  description = "Resource name prefix, e.g. uc15-dev."
  type        = string
}

variable "account_id" {
  description = "Account ID for the aws:SourceAccount condition."
  type        = string
}

variable "originals_bucket_id" {
  description = "Originals bucket whose uploads/ events feed the live queue."
  type        = string
}

variable "originals_bucket_arn" {
  description = "Originals bucket ARN for the aws:SourceArn condition."
  type        = string
}

variable "malware_gate" {
  description = "false: S3 notifies the live queue directly (brief-literal). true: EventBridge only; GuardDuty scan results feed the queue (Phase 4)."
  type        = bool
  default     = false
}

variable "visibility_timeout_s" {
  description = "Source queue visibility timeout; worker heartbeats extend it."
  type        = number
  default     = 120
}

variable "source_retention_s" {
  description = "Source queue message retention (4 days)."
  type        = number
  default     = 345600
}

variable "dlq_retention_s" {
  description = "DLQ retention (14 days); must exceed source retention because moved messages keep their enqueue time."
  type        = number
  default     = 1209600
}

variable "max_receive_count" {
  description = "Receives before a message moves to the DLQ."
  type        = number
  default     = 3

  validation {
    condition     = var.max_receive_count >= 1 && var.max_receive_count <= 1000
    error_message = "max_receive_count must be 1-1000."
  }
}

variable "extra_live_queue_policy_statements" {
  description = "Extra statements for the live queue policy, as policy-JSON objects (Sid, Effect, Principal, Action, Resource, Condition). The stack passes module.malware_gate.queue_policy_statements: events.amazonaws.com may SendMessage only from the scan-result rule. Empty (default) = S3 is the only sender."
  type        = any
  default     = []

  validation {
    condition     = can(length(var.extra_live_queue_policy_statements)) && alltrue([for s in var.extra_live_queue_policy_statements : can(s.Sid) && can(s.Effect) && can(s.Action)])
    error_message = "extra_live_queue_policy_statements must be a list of policy-JSON statement objects, each with at least Sid, Effect and Action."
  }
}
