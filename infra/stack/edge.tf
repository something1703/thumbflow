# Phase 4 edge: CloudFront delivery (site, thumbnails, runs, API) and the GuardDuty malware gate.

locals {
  # Published AWS prices for ap-south-1 (AWS Pricing API, AmazonECS APS3-Fargate-ARM-*, read 2026-12-14). Used only
  # by the UI cost estimate; the authoritative estimate is the Pricing Calculator export in docs/08-cost.md.
  fargate_pricing = {
    fargate_arm_vcpu_hour = 0.02383
    fargate_arm_gb_hour   = 0.00261
    spot_discount_assumed = 0.7
  }
}

module "delivery" {
  source = "../modules/delivery"

  name_prefix = local.name_prefix
  region      = var.region
  buckets = { for k in ["site", "thumbnails", "runs"] : k => {
    id                   = module.storage.bucket_ids[k]
    regional_domain_name = module.storage.bucket_regional_domain_names[k]
  } }
  originals_bucket_id = module.storage.originals_bucket_id
  api_endpoint        = module.upload_api.api_endpoint
  api_enabled         = true

  distribution_enabled = var.cdn_distribution
  extra_cors_origins   = var.extra_cors_origins
  ws_url               = module.realtime.websocket_url

  stations = {
    queue = {
      visibility_timeout_s = 120
      max_receive_count    = 3
      dlq_retention_days   = 14
    }
    workers = {
      cpu          = 512
      memory       = 1024
      arch         = "ARM64"
      capacity     = "FARGATE_SPOT:3,FARGATE:1"
      min          = 0
      max          = var.max_tasks_live
      scaling_mode = var.scaling_mode
      steps        = "+1/+2/+4/+8"
    }
    upload = {
      max_bytes = tonumber(local.worker_parameters["worker/MAX_BYTES"])
      types     = ["image/jpeg", "image/png", "image/webp"]
    }
    gate = { enabled = var.malware_gate }
  }
  pricing = local.fargate_pricing
}

module "malware_gate" {
  source = "../modules/malware_gate"

  enabled               = var.malware_gate
  name_prefix           = local.name_prefix
  account_id            = local.account_id
  region                = var.region
  originals_bucket_name = module.storage.bucket_names["originals"]
  originals_bucket_arn  = module.storage.originals_bucket_arn
  kms_key_arn           = module.security.kms_key_arn
  live_queue_arn        = module.messaging.queue_arns["live"]
  alerts_topic_arn      = module.observability.alerts_topic_arn
}

module "upload_api" {
  source = "../modules/upload_api"

  name_prefix           = local.name_prefix
  project               = var.project
  env                   = var.env
  region                = var.region
  account_id            = local.account_id
  originals_bucket_name = module.storage.bucket_names["originals"]
  originals_bucket_arn  = module.storage.originals_bucket_arn
  table_name            = module.metadata.table_name
  table_arn             = module.metadata.table_arn
  kms_key_arn           = module.security.kms_key_arn
  alarm_topic_arn       = module.observability.alerts_topic_arn
  # First-create artifact only; deploy-lambdas.yml ships every later version through CodeDeploy (ADR-026).
  package_path       = "${path.root}/../../../services/upload_api/dist/upload-api.zip"
  log_group_prefix   = local.log_group_prefix
  log_retention_days = var.log_retention_days
  max_bytes          = tonumber(local.worker_parameters["worker/MAX_BYTES"])
  cdn_base           = var.cdn_distribution ? module.delivery.base_url : "/"
}
