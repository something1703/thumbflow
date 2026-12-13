# Phase 5 realtime layer: WebSocket fan-out of ledger changes and pipeline events, plus GET /v1/stats.

module "realtime" {
  source = "../modules/realtime"

  name_prefix       = local.name_prefix
  region            = var.region
  account_id        = local.account_id
  stage_name        = var.env
  kms_key_arn       = module.security.kms_key_arn
  images_stream_arn = module.metadata.stream_arn
  cluster_name      = module.compute.cluster_name
  cluster_arn       = module.compute.cluster_arn
  # First-create artifact only; CI (deploy-lambdas.yml) owns the code afterwards (ADR-007 pattern).
  package_path       = "${path.root}/../../../services/realtime/dist/realtime.zip"
  log_group_prefix   = local.log_group_prefix
  log_retention_days = var.log_retention_days
  scaling_mode       = var.scaling_mode
  malware_gate       = var.malware_gate

  # GET /v1/stats on the upload API's HTTP API (CloudFront strips /api).
  http_api_id        = module.upload_api.api_id
  enable_stats_route = true

  worker_service_names = { for lane, w in module.worker_service : lane => w.service_name }
  queues = {
    live         = { url = module.messaging.queue_urls["live"], arn = module.messaging.queue_arns["live"] }
    live_dlq     = { url = module.messaging.dlq_urls["live"], arn = module.messaging.dlq_arns["live"] }
    backfill     = { url = module.messaging.queue_urls["backfill"], arn = module.messaging.queue_arns["backfill"] }
    backfill_dlq = { url = module.messaging.dlq_urls["backfill"], arn = module.messaging.dlq_arns["backfill"] }
  }
}
