variable "project" {
  description = "Project prefix in every name."
  type        = string
  default     = "uc15"
}

variable "env" {
  description = "Environment name."
  type        = string

  validation {
    condition     = contains(["dev", "staging"], var.env)
    error_message = "env must be dev or staging."
  }
}

variable "region" {
  description = "Home region."
  type        = string
  default     = "ap-south-1"

  validation {
    condition     = can(regex("^[a-z]{2}-[a-z]+-[0-9]$", var.region))
    error_message = "region must look like ap-south-1."
  }
}

variable "vpc_cidr" {
  description = "VPC /16 (dev 10.40.0.0/16, staging 10.41.0.0/16)."
  type        = string

  validation {
    condition     = can(cidrhost(var.vpc_cidr, 0))
    error_message = "vpc_cidr must be a valid CIDR."
  }
}

variable "private_networking" {
  description = "Private subnets + interface endpoints (bills hourly; demo week and staging only, ADR-023)."
  type        = bool
  default     = false
}

variable "malware_gate" {
  description = "GuardDuty malware gate in front of the live queue (Phase 4, ADR-009)."
  type        = bool
  default     = false
}

variable "scaling_mode" {
  description = "Worker autoscaling mode (Phase 2/4, ADR-006)."
  type        = string
  default     = "step_visible"

  validation {
    condition     = contains(["step_visible", "backlog_per_task"], var.scaling_mode)
    error_message = "scaling_mode must be step_visible or backlog_per_task."
  }
}

variable "chaos_hooks" {
  description = "Enable worker chaos hooks (experiments only, ADR-021)."
  type        = bool
  default     = false
}

variable "max_tasks_live" {
  description = "Live worker service max tasks."
  type        = number
  default     = 10

  validation {
    condition     = var.max_tasks_live >= 1 && var.max_tasks_live <= 20
    error_message = "max_tasks_live must be 1-20 (raise above 20 only with human approval)."
  }
}

variable "max_tasks_backfill" {
  description = "Backfill worker service max tasks."
  type        = number
  default     = 4

  validation {
    condition     = var.max_tasks_backfill >= 1 && var.max_tasks_backfill <= 20
    error_message = "max_tasks_backfill must be 1-20."
  }
}

variable "monthly_budget_usd" {
  description = "Monthly AWS Budgets limit in USD."
  type        = number
  default     = 25

  validation {
    condition     = var.monthly_budget_usd > 0
    error_message = "monthly_budget_usd must be > 0."
  }
}

variable "log_retention_days" {
  description = "Retention for every log group."
  type        = number
  default     = 14

  validation {
    condition     = var.log_retention_days == 14
    error_message = "Log retention is fixed at 14 days (CLAUDE.md cost hygiene, Phase 3 criterion 9)."
  }
}

variable "force_destroy" {
  description = "Allow teardown of non-empty buckets/repositories (dev and staging)."
  type        = bool
  default     = true
}

variable "worker_image_tag" {
  description = "Image tag for the first worker task definition revision (sha-<git sha>); CI owns later revisions (ADR-007)."
  type        = string

  validation {
    condition     = can(regex("^sha-[0-9a-f]{7,40}$", var.worker_image_tag))
    error_message = "worker_image_tag must be sha-<git sha>; never latest."
  }
}

variable "worker_concurrency" {
  description = "Images processed in parallel per worker task (Parameter Store; running tasks pick it up on replacement)."
  type        = number
  default     = 2

  validation {
    condition     = var.worker_concurrency >= 1 && var.worker_concurrency <= 8
    error_message = "worker_concurrency must be 1-8 (0.5 vCPU / 1 GiB tasks)."
  }
}

variable "github_repo" {
  description = "OWNER/REPO, used for links (runbook on the dashboard)."
  type        = string
}

variable "slo_p95_ms" {
  description = "Live-lane SLO for p95 upload-to-thumbnail time, ms (slo-latency alarm, dashboard line)."
  type        = number
  default     = 10000

  validation {
    condition     = var.slo_p95_ms >= 1000
    error_message = "slo_p95_ms must be at least 1000 ms."
  }
}

variable "cdn_distribution" {
  description = "Create the CloudFront distribution. False until AWS verifies the account for CloudFront (ADR-035)."
  type        = bool
  default     = true
}

variable "extra_cors_origins" {
  description = "Extra browser origins allowed to POST uploads to originals (local UI while the distribution is off)."
  type        = list(string)
  default     = []
}

variable "loadgen_image_tag" {
  description = "Loadgen image tag (sha-<git sha>) pushed by `make push-loadgen`; \"unbuilt\" until the first push."
  type        = string
  default     = "unbuilt"
}

variable "image_engine" {
  description = "Worker image engine (E4 compares them; ADR-002)."
  type        = string
  default     = "vips"

  validation {
    condition     = contains(["vips", "pillow"], var.image_engine)
    error_message = "image_engine must be vips or pillow."
  }
}

variable "spec_version" {
  description = "Thumbnail spec the workers produce (2 adds xl; E8 backfill)."
  type        = number
  default     = 1

  validation {
    condition     = contains([1, 2], var.spec_version)
    error_message = "spec_version must be 1 or 2."
  }
}

variable "web_host" {
  description = "Serve the UI from one small Fargate task with a public IP while CloudFront is unavailable (ADR-038)."
  type        = bool
  default     = false
}

variable "web_image_tag" {
  description = "UI host image tag (sha-<git sha>) pushed by `make push-web`; \"unbuilt\" until the first push."
  type        = string
  default     = "unbuilt"
}
