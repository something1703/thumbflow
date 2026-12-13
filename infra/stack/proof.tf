# Phase 4 backfill lane feeder (S3 Batch Operations -> enqueue Lambda -> backfill queue) and the FIS chaos template.

module "backfill" {
  source = "../modules/backfill"

  name_prefix     = local.name_prefix
  account_id      = local.account_id
  queue_arn       = module.messaging.queue_arns["backfill"]
  queue_url       = module.messaging.queue_urls["backfill"]
  runs_bucket_arn = module.storage.bucket_arns["runs"]
  # Contract §2 layout (batch/manifests, batch/reports): outside runs/*, so CloudFront never serves Batch Ops data.
  batch_prefix       = "batch"
  kms_key_arn        = module.security.kms_key_arn
  log_group_prefix   = local.log_group_prefix
  log_retention_days = var.log_retention_days
  # First-create artifact only; deploy-lambdas.yml ships later code.
  package_path = "${path.root}/../../../services/backfill_enqueue/dist/backfill_enqueue.zip"
}

module "chaos" {
  source = "../modules/chaos"

  enabled                  = var.chaos_hooks
  name_prefix              = local.name_prefix
  account_id               = local.account_id
  region                   = var.region
  cluster_name             = module.compute.cluster_name
  cluster_arn              = module.compute.cluster_arn
  services                 = { live = module.worker_service["live"].service_name }
  stop_condition_alarm_arn = module.observability.live_oldest_age_alarm_arn
  log_group_prefix         = local.log_group_prefix
  log_retention_days       = var.log_retention_days
}

module "loadgen" {
  source = "../modules/loadgen"

  name_prefix        = local.name_prefix
  account_id         = local.account_id
  region             = var.region
  repository_url     = module.compute.repository_urls["loadgen"]
  repository_arn     = module.compute.repository_arns["loadgen"]
  image_tag          = var.loadgen_image_tag
  runs_bucket_arn    = module.storage.bucket_arns["runs"]
  kms_key_arn        = module.security.kms_key_arn
  log_group_prefix   = local.log_group_prefix
  log_retention_days = var.log_retention_days
}
