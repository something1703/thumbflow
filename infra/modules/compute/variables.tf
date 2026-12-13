variable "name_prefix" {
  description = "Resource name prefix, e.g. uc15-dev."
  type        = string
}

variable "repositories" {
  description = "ECR repositories to create under <name_prefix>/."
  type        = list(string)
  default     = ["worker", "loadgen", "web"]
}

variable "keep_images" {
  description = "How many sha-* images to keep per repository."
  type        = number
  default     = 20
}

variable "force_delete" {
  description = "Allow deleting repositories that still hold images (dev/staging)."
  type        = bool
  default     = true
}
