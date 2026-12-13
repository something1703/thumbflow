variable "name_prefix" {
  description = "Resource name prefix, e.g. uc15-dev."
  type        = string
}

variable "region" {
  description = "Region of the regional services, written to site/config.json."
  type        = string
}

variable "buckets" {
  description = "Buckets CloudFront reads through OAC, keyed site, thumbnails, runs (storage module outputs bucket_names + bucket_regional_domain_names)."
  type = map(object({
    id                   = string
    regional_domain_name = string
  }))

  validation {
    condition     = toset(keys(var.buckets)) == toset(["site", "thumbnails", "runs"])
    error_message = "buckets must have exactly the keys site, thumbnails and runs."
  }
}

variable "originals_bucket_id" {
  description = "Originals bucket name; gets the CORS rule that allows the browser's presigned POST from the CloudFront domain."
  type        = string
}

variable "api_endpoint" {
  description = "HTTP API endpoint URL (aws_apigatewayv2_api.api_endpoint, https://<id>.execute-api.<region>.amazonaws.com). null while the upload API module is absent: no /api/* behaviour is created."
  type        = string
  default     = null

  validation {
    condition     = var.api_endpoint == null || can(regex("^https://[a-z0-9.-]+(/)?$", coalesce(var.api_endpoint, "https://x")))
    error_message = "api_endpoint must be null or https://<host> with no path."
  }
}

variable "api_strip_prefix" {
  description = "Strip /api before forwarding to the HTTP API (routes are /v1/... on the $default stage). Set false only if the API itself serves /api/...."
  type        = bool
  default     = true
}

variable "price_class" {
  description = "CloudFront price class (architecture §12: PriceClass_200 includes the India edges next to ap-south-1)."
  type        = string
  default     = "PriceClass_200"

  validation {
    condition     = contains(["PriceClass_100", "PriceClass_200", "PriceClass_All"], var.price_class)
    error_message = "price_class must be PriceClass_100, PriceClass_200 or PriceClass_All."
  }
}

variable "ws_url" {
  description = "Realtime WebSocket URL (wss://...); null until the realtime module exists (Phase 5)."
  type        = string
  default     = null
}

variable "stations" {
  description = "Actual pipeline configuration shown by the UI station panels (02-contracts §12). Pass real values from the stack, never copies."
  type = object({
    queue = object({
      visibility_timeout_s = number
      max_receive_count    = number
      dlq_retention_days   = number
    })
    workers = object({
      cpu          = number
      memory       = number
      arch         = string
      capacity     = string
      min          = number
      max          = number
      scaling_mode = string
      steps        = string
    })
    upload = object({
      max_bytes = number
      types     = list(string)
    })
    gate = object({
      enabled = bool
    })
  })

  validation {
    condition     = contains(["step_visible", "backlog_per_task"], var.stations.workers.scaling_mode)
    error_message = "stations.workers.scaling_mode must be step_visible or backlog_per_task."
  }

  validation {
    condition     = length(var.stations.upload.types) > 0 && var.stations.upload.max_bytes > 0
    error_message = "stations.upload needs at least one type and a positive max_bytes."
  }
}

variable "pricing" {
  description = "Published prices used by the UI cost estimate (02-contracts §12; source and date in docs/08-cost.md)."
  type = object({
    fargate_arm_vcpu_hour = number
    fargate_arm_gb_hour   = number
    spot_discount_assumed = number
  })

  validation {
    condition     = var.pricing.spot_discount_assumed >= 0 && var.pricing.spot_discount_assumed < 1
    error_message = "spot_discount_assumed is a fraction in [0, 1)."
  }
}

variable "distribution_enabled" {
  description = "Create the CloudFront distribution. False while the AWS account awaits CloudFront verification (ADR-035); OACs, functions and site objects stay."
  type        = bool
  default     = true
}

variable "extra_cors_origins" {
  description = "Extra browser origins allowed to POST to originals (e.g. a local `vite preview` while the distribution is off)."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for o in var.extra_cors_origins : can(regex("^https?://([a-z0-9.:-]+|\\*:[0-9]+)$", o))])
    error_message = "extra_cors_origins entries must be bare origins such as http://localhost:5173, or http://*:<port> for the UI host task (ADR-038)."
  }
}

variable "api_enabled" {
  description = "Route /api/* to api_endpoint. A static flag because the endpoint is unknown until the HTTP API exists."
  type        = bool
  default     = false
}
