data "aws_caller_identity" "current" {}

locals {
  name_prefix      = "${var.project}-${var.env}"
  log_group_prefix = "/${var.project}/${var.env}"
  # Worker error-rate alarm (deploy rollback) and its dashboard line use one value (architecture §15).
  error_rate_threshold_pct = 20
  account_id               = data.aws_caller_identity.current.account_id

  # Worker settings (02-contracts §7) -> Parameter Store /<project>/<env>/worker/... (ADR-025).
  # Container env var -> Parameter Store key, per lane (only LANE and AWS_REGION are plain env).
  worker_secret_names = [
    "ORIGINALS_BUCKET", "THUMBNAILS_BUCKET", "TABLE_NAME", "SPEC_VERSION", "IMAGE_ENGINE", "WORKER_CONCURRENCY",
    "VIPS_CONCURRENCY", "VIPS_BLOCK_UNTRUSTED", "MAX_BYTES", "MAX_PIXELS", "VISIBILITY_TIMEOUT_S", "HEARTBEAT_S",
    "RECEIVE_BATCH", "RECEIVE_WAIT_S", "SHUTDOWN_GRACE_S", "PROTECTION_MINUTES", "CHAOS_HOOKS",
    "METRICS_NAMESPACE", "LOG_LEVEL",
  ]

  worker_lanes = {
    live = {
      max_tasks = var.max_tasks_live
      capacity = [
        { capacity_provider = "FARGATE_SPOT", weight = 3, base = 0 },
        { capacity_provider = "FARGATE", weight = 1, base = 0 },
      ]
    }
    backfill = {
      max_tasks = var.max_tasks_backfill
      capacity  = [{ capacity_provider = "FARGATE_SPOT", weight = 1, base = 0 }]
    }
  }

  worker_parameters = {
    "worker/ORIGINALS_BUCKET"     = module.storage.bucket_names["originals"]
    "worker/THUMBNAILS_BUCKET"    = module.storage.bucket_names["thumbnails"]
    "worker/TABLE_NAME"           = module.metadata.table_name
    "worker/SPEC_VERSION"         = tostring(var.spec_version)
    "worker/IMAGE_ENGINE"         = var.image_engine
    "worker/WORKER_CONCURRENCY"   = tostring(var.worker_concurrency)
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
  parameters            = merge(local.worker_parameters, local.web_parameters)
  alert_email_parameter = "${local.log_group_prefix}/secure/alert-email"
  # Worker roles use the key via S3/DynamoDB/SSM only (ADR-024); named in the key policy as well as their IAM policy.
  # Reference each output explicitly: iterating the whole module object would make the key depend on the task
  # definition (which needs the key) and create a cycle.
  key_user_role_arns = concat([
    module.worker_service["live"].task_role_arn, module.worker_service["live"].execution_role_arn,
    module.worker_service["backfill"].task_role_arn, module.worker_service["backfill"].execution_role_arn,
  ], [module.upload_api.role_arn], module.malware_gate.kms_key_user_role_arns, module.realtime.kms_key_user_role_arns)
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

  # CloudFront reads site/, t/ and runs/ through OAC; with the gate on, originals deny reads of unscanned objects.
  cloudfront_distribution_arn = module.delivery.distribution_arn
  additional_policy_json = length(module.malware_gate.bucket_policy_statements) == 0 ? {} : {
    originals = jsonencode({ Version = "2012-10-17", Statement = module.malware_gate.bucket_policy_statements })
  }
}

module "messaging" {
  source = "../modules/messaging"

  name_prefix          = local.name_prefix
  account_id           = local.account_id
  originals_bucket_id  = module.storage.originals_bucket_id
  originals_bucket_arn = module.storage.originals_bucket_arn
  malware_gate         = var.malware_gate

  extra_live_queue_policy_statements = module.malware_gate.queue_policy_statements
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
  queue_names        = module.messaging.queue_names
  region             = var.region
  cluster_name       = module.compute.cluster_name
  cluster_arn        = module.compute.cluster_arn
  slo_p95_ms         = var.slo_p95_ms

  error_rate_threshold_pct = local.error_rate_threshold_pct
  runbook_url              = "https://github.com/${var.github_repo}/blob/main/docs/06-runbook.md"
  worker_services = { for lane, w in module.worker_service : lane => {
    service_name         = w.service_name
    log_group_name       = w.log_group_name
    error_rate_alarm_arn = w.error_rate_alarm_arn
  } }
}

module "worker_service" {
  source   = "../modules/worker_service"
  for_each = local.worker_lanes

  name_prefix       = local.name_prefix
  lane              = each.key
  region            = var.region
  account_id        = local.account_id
  cluster_name      = module.compute.cluster_name
  cluster_arn       = module.compute.cluster_arn
  image_uri         = "${module.compute.repository_urls["worker"]}:${var.worker_image_tag}"
  capacity_strategy = each.value.capacity
  max_tasks         = each.value.max_tasks
  scaling_mode      = var.scaling_mode
  alarm_topic_arn   = module.observability.alerts_topic_arn

  error_rate_threshold_pct = local.error_rate_threshold_pct
  queue_name               = module.messaging.queue_names[each.key]
  queue_arn                = module.messaging.queue_arns[each.key]
  kms_key_arn              = module.security.kms_key_arn
  parameter_path_arn       = "arn:aws:ssm:${var.region}:${local.account_id}:parameter/${var.project}/${var.env}/worker/*"
  secrets = merge(
    { for name in local.worker_secret_names : name => module.security.parameter_arns["worker/${name}"] },
    { QUEUE_URL = module.security.parameter_arns["worker/${each.key}/QUEUE_URL"] },
  )
  originals_bucket_arn  = module.storage.bucket_arns["originals"]
  thumbnails_bucket_arn = module.storage.bucket_arns["thumbnails"]
  table_arn             = module.metadata.table_arn
  subnet_ids            = module.network.task_subnet_ids
  security_group_ids    = [module.network.worker_sg_id]
  assign_public_ip      = module.network.assign_public_ip
  log_group_prefix      = local.log_group_prefix
  log_retention_days    = var.log_retention_days
}

# ------------------------------------------------------------------ CI view of this environment (ADR-033)
# The names CI tools need (smoke, deploy, rehearsal), so the deploy role reads one parameter instead of the
# Terraform state (which also holds the alert email). Defined here, not in modules/security, because it names the
# ECS services, which depend on the security module's parameters.
resource "aws_ssm_parameter" "ci_outputs" {
  #checkov:skip=CKV2_AWS_34: Resource names only, no secrets; read by the deploy role (ADR-033).
  name = "${local.log_group_prefix}/ci/outputs"
  type = "String"
  tier = "Standard"
  value = jsonencode({
    bucket_names        = { originals = module.storage.bucket_names["originals"], thumbnails = module.storage.bucket_names["thumbnails"] }
    table_name          = module.metadata.table_name
    cluster_name        = module.compute.cluster_name
    ecr_repository_urls = module.compute.repository_urls
    site_bucket         = module.storage.bucket_names["site"]
    queue_urls          = module.messaging.queue_urls
    dlq_urls            = module.messaging.dlq_urls
    alerts_topic_arn    = module.observability.alerts_topic_arn
    dashboard_name      = module.observability.dashboard_name
    distribution_id     = module.delivery.distribution_id
    cdn_base_url        = module.delivery.base_url
    api_endpoint        = module.upload_api.api_endpoint
    websocket_url       = module.realtime.websocket_url
    backfill = {
      function_arn   = module.backfill.function_arn
      batch_role_arn = module.backfill.batch_role_arn
      batch_prefix   = module.backfill.batch_prefix
    }
    upload_api = {
      function_name    = module.upload_api.function_name
      alias_name       = module.upload_api.alias_name
      codedeploy_app   = module.upload_api.codedeploy_app
      deployment_group = module.upload_api.deployment_group
    }
    worker_services = { for lane, w in module.worker_service : lane => {
      service_name     = w.service_name
      task_family      = w.task_family
      log_group_name   = w.log_group_name
      error_rate_alarm = w.error_rate_alarm_name
    } }
  })
}
