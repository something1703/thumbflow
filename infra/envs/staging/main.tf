# Only backend, providers and tfvars live in an env root. Every resource comes from infra/stack (ADR-027).
module "stack" {
  source = "../../stack"

  project            = var.project
  env                = var.env
  region             = var.region
  vpc_cidr           = var.vpc_cidr
  private_networking = var.private_networking
  malware_gate       = var.malware_gate
  scaling_mode       = var.scaling_mode
  image_engine       = var.image_engine
  spec_version       = var.spec_version
  chaos_hooks        = var.chaos_hooks
  cdn_distribution   = var.cdn_distribution
  extra_cors_origins = var.extra_cors_origins
  loadgen_image_tag  = var.loadgen_image_tag
  web_host           = var.web_host
  web_image_tag      = var.web_image_tag
  max_tasks_live     = var.max_tasks_live
  max_tasks_backfill = var.max_tasks_backfill
  monthly_budget_usd = var.monthly_budget_usd
  log_retention_days = var.log_retention_days
  force_destroy      = var.force_destroy
  worker_image_tag   = var.worker_image_tag
  worker_concurrency = var.worker_concurrency
  github_repo        = var.github_repo
  slo_p95_ms         = var.slo_p95_ms
}
