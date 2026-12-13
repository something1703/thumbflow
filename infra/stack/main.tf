data "aws_caller_identity" "current" {}

locals {
  name_prefix      = "${var.project}-${var.env}"
  log_group_prefix = "/${var.project}/${var.env}"
  account_id       = data.aws_caller_identity.current.account_id

  # Worker settings (02-contracts §7) -> Parameter Store /<project>/<env>/worker/... (ADR-025).
  worker_parameters = {
    "worker/ORIGINALS_BUCKET"     = module.storage.bucket_names["originals"]
    "worker/THUMBNAILS_BUCKET"    = module.storage.bucket_names["thumbnails"]
    "worker/TABLE_NAME"           = module.metadata.table_name
    "worker/SPEC_VERSION"         = "1"
    "worker/IMAGE_ENGINE"         = "vips"
    "worker/WORKER_CONCURRENCY"   = "2"
    "worker/VIPS_CONCURRENCY"     = "1"
    "worker/VIPS_BLOCK_UNTRUSTED" = "1"
    "worker/MAX_BYTES"            = "15728640"
    "worker/MAX_PIXELS"           = "50000000"
    "worker/VISIBILITY_TIMEOUT_S" = "120"
    "worker/HEARTBEAT_S"          = "30"
    "worker/RECEIVE_BATCH"        = "10"
    "worker/RECEIVE_WAIT_S"       = "20"
    "worker/SHUTDOWN_GRACE_S"     = "100"
    "worker/PROTECTION_MINUTES"   = "10"
    "worker/CHAOS_HOOKS"          = var.chaos_hooks ? "on" : "off"
    "worker/METRICS_NAMESPACE"    = "UC15/Pipeline"
    "worker/LOG_LEVEL"            = "INFO"
    "worker/live/QUEUE_URL"       = module.messaging.queue_urls["live"]
    "worker/backfill/QUEUE_URL"   = module.messaging.queue_urls["backfill"]
  }
}

module "security" {
  source = "../modules/security"

  name_prefix           = local.name_prefix
  project               = var.project
  env                   = var.env
  region                = var.region
  account_id            = local.account_id
  parameters            = local.worker_parameters
  alert_email_parameter = "${local.log_group_prefix}/secure/alert-email"
}

module "network" {
  source = "../modules/network"

  name_prefix        = local.name_prefix
  log_group_prefix   = local.log_group_prefix
  region             = var.region
  vpc_cidr           = var.vpc_cidr
  private_networking = var.private_networking
  kms_key_arn        = module.security.kms_key_arn
  log_retention_days = var.log_retention_days
}

module "storage" {
  source = "../modules/storage"

  name_prefix   = local.name_prefix
  account_id    = local.account_id
  kms_key_arn   = module.security.kms_key_arn
  force_destroy = var.force_destroy
}

module "messaging" {
  source = "../modules/messaging"

  name_prefix          = local.name_prefix
  account_id           = local.account_id
  originals_bucket_id  = module.storage.originals_bucket_id
  originals_bucket_arn = module.storage.originals_bucket_arn
  malware_gate         = var.malware_gate
}

module "metadata" {
  source = "../modules/metadata"

  name_prefix = local.name_prefix
  kms_key_arn = module.security.kms_key_arn
}

module "compute" {
  source = "../modules/compute"

  name_prefix  = local.name_prefix
  force_delete = var.force_destroy
}

module "observability" {
  source = "../modules/observability"

  name_prefix        = local.name_prefix
  account_id         = local.account_id
  kms_key_arn        = module.security.kms_key_arn
  alert_email        = module.security.alert_email
  monthly_budget_usd = var.monthly_budget_usd
  dlq_names          = module.messaging.dlq_names
  live_queue_name    = module.messaging.queue_names["live"]
}
