variable "name_prefix" {
  description = "Resource name prefix, e.g. uc15-dev."
  type        = string
}

variable "project" {
  description = "Project name; Parameter Store paths start with /<project>/<env>/."
  type        = string
}

variable "env" {
  description = "Environment name (dev, staging)."
  type        = string
}

variable "region" {
  description = "Home region (used in kms:ViaService conditions)."
  type        = string
}

variable "account_id" {
  description = "AWS account ID that owns the key."
  type        = string
}

variable "key_deletion_window_days" {
  description = "KMS key deletion window; short for dev/staging."
  type        = number
  default     = 7

  validation {
    condition     = var.key_deletion_window_days >= 7 && var.key_deletion_window_days <= 30
    error_message = "KMS allows a deletion window of 7-30 days."
  }
}

variable "key_user_role_arns" {
  description = "Roles named explicitly in the key policy (added phase by phase). IAM-policy grants also work via the account statement."
  type        = list(string)
  default     = []
}

variable "parameters" {
  description = "Non-secret settings written to Parameter Store as String, keyed by path below /<project>/<env>/ (e.g. worker/MAX_BYTES)."
  type        = map(string)
  default     = {}
}

variable "alert_email_parameter" {
  description = "SecureString created by the human (never by Terraform) holding the alert email."
  type        = string
}
