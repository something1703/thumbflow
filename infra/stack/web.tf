# UI host (ADR-038): the web UI on one small Fargate task while CloudFront is unavailable to the account (ADR-035).

locals {
  web_parameters = {
    "web/API_ENDPOINT"      = module.upload_api.api_endpoint
    "web/SITE_BUCKET"       = module.storage.bucket_names["site"]
    "web/RUNS_BUCKET"       = module.storage.bucket_names["runs"]
    "web/THUMBNAILS_BUCKET" = module.storage.bucket_names["thumbnails"]
  }
}

module "web_host" {
  source = "../modules/web_host"

  enabled            = var.web_host
  name_prefix        = local.name_prefix
  account_id         = local.account_id
  region             = var.region
  vpc_id             = module.network.vpc_id
  public_subnet_ids  = module.network.public_subnet_ids
  cluster_arn        = module.compute.cluster_arn
  repository_url     = module.compute.repository_urls["web"]
  repository_arn     = module.compute.repository_arns["web"]
  image_tag          = var.web_image_tag
  bucket_arns        = module.storage.bucket_arns
  param_prefix       = local.log_group_prefix
  kms_key_arn        = module.security.kms_key_arn
  log_group_prefix   = local.log_group_prefix
  log_retention_days = var.log_retention_days
}

output "web_host" {
  description = "UI host service (ADR-038); find the public IP with `make web-url`."
  value       = { service_name = module.web_host.service_name, port = module.web_host.port }
}
