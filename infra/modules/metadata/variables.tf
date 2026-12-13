variable "name_prefix" {
  description = "Resource name prefix, e.g. uc15-dev."
  type        = string
}

variable "kms_key_arn" {
  description = "Project CMK for table encryption (ADR-024)."
  type        = string
}

variable "deletion_protection" {
  description = "DynamoDB deletion protection (off in dev/staging so teardown works)."
  type        = bool
  default     = false
}
