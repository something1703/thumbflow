variable "name_prefix" {
  description = "Resource name prefix, e.g. uc15-dev."
  type        = string
}

variable "account_id" {
  description = "Account ID appended to bucket names for global uniqueness."
  type        = string
}

variable "kms_key_arn" {
  description = "Project CMK for the originals bucket (ADR-024)."
  type        = string
}

variable "force_destroy" {
  description = "Allow destroying non-empty buckets (true in dev/staging only)."
  type        = bool
  default     = true
}

variable "additional_policy_json" {
  description = "Extra bucket-policy JSON per bucket key (originals, thumbnails, site, runs), merged with the TLS-only statement."
  type        = map(string)
  default     = {}
}

variable "cloudfront_distribution_arn" {
  description = "Delivery distribution ARN. When set, the site, thumbnails (t/*) and runs (runs/*) bucket policies allow s3:GetObject to cloudfront.amazonaws.com with AWS:SourceArn = this ARN (OAC). null = no CloudFront grant."
  type        = string
  default     = null

  validation {
    condition     = var.cloudfront_distribution_arn == null || can(regex("^arn:aws[a-z-]*:cloudfront::[0-9]{12}:distribution/[A-Z0-9]+$", var.cloudfront_distribution_arn))
    error_message = "cloudfront_distribution_arn must be null or a CloudFront distribution ARN."
  }
}
