variable "expected_account_id" {
  description = "The only AWS account this stack may touch (provider allowed_account_ids)."
  type        = string

  validation {
    condition     = can(regex("^[0-9]{12}$", var.expected_account_id))
    error_message = "expected_account_id must be a 12-digit AWS account ID."
  }
}

variable "region" {
  description = "Home region for all project resources."
  type        = string
  default     = "ap-south-1"

  validation {
    condition     = can(regex("^[a-z]{2}-[a-z]+-[0-9]$", var.region))
    error_message = "region must look like ap-south-1."
  }
}

variable "project" {
  description = "Project prefix used in every resource name."
  type        = string
  default     = "uc15"
}

variable "github_repo" {
  description = "GitHub repository allowed to assume the CI roles, as OWNER/REPO."
  type        = string

  validation {
    condition     = can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", var.github_repo))
    error_message = "github_repo must be OWNER/REPO."
  }
}

variable "environments" {
  description = "Env names the CI roles may deploy to (GitHub environments and resource name patterns)."
  type        = list(string)
  default     = ["dev", "staging"]
}

variable "existing_oidc_provider_arn" {
  description = "ARN of a GitHub OIDC provider that already exists in the account (owned elsewhere). null = create one."
  type        = string
  default     = null

  validation {
    condition     = var.existing_oidc_provider_arn == null || can(regex("^arn:aws[a-z-]*:iam::[0-9]{12}:oidc-provider/token\\.actions\\.githubusercontent\\.com$", var.existing_oidc_provider_arn))
    error_message = "Must be the ARN of the token.actions.githubusercontent.com OIDC provider."
  }
}

variable "github_oidc_sub_prefix" {
  description = <<-EOT
    The repository's OIDC `sub` prefix when GitHub issues immutable subjects, e.g. repo:OWNER@123/REPO@456
    (gh api repos/OWNER/REPO/actions/oidc/customization/sub -> sub_claim_prefix). null = classic repo:OWNER/REPO.
  EOT
  type        = string
  default     = null

  validation {
    condition     = var.github_oidc_sub_prefix == null || can(regex("^repo:[A-Za-z0-9_.-]+@[0-9]+/[A-Za-z0-9_.-]+@[0-9]+$", var.github_oidc_sub_prefix))
    error_message = "github_oidc_sub_prefix must look like repo:OWNER@ID/REPO@ID."
  }
}
