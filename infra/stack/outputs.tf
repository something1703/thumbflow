output "name_prefix" {
  description = "Resource name prefix."
  value       = local.name_prefix
}

output "bucket_names" {
  description = "Bucket names keyed by purpose."
  value       = module.storage.bucket_names
}

output "queue_urls" {
  description = "Source queue URLs keyed by lane."
  value       = module.messaging.queue_urls
}

output "queue_arns" {
  description = "Source queue ARNs keyed by lane."
  value       = module.messaging.queue_arns
}

output "dlq_urls" {
  description = "DLQ URLs keyed by lane."
  value       = module.messaging.dlq_urls
}

output "table_name" {
  description = "Images ledger table."
  value       = module.metadata.table_name
}

output "table_arn" {
  description = "Images ledger table ARN."
  value       = module.metadata.table_arn
}

output "ecr_repository_urls" {
  description = "ECR repositories keyed by short name."
  value       = module.compute.repository_urls
}

output "kms_key_arn" {
  description = "Project CMK."
  value       = module.security.kms_key_arn
}

output "parameter_prefix" {
  description = "Parameter Store prefix for this environment."
  value       = module.security.parameter_prefix
}

output "alerts_topic_arn" {
  description = "SNS alerts topic."
  value       = module.observability.alerts_topic_arn
}

output "network" {
  description = "VPC, subnets per mode, security groups."
  value = {
    vpc_id             = module.network.vpc_id
    azs                = module.network.azs
    public_subnet_ids  = module.network.public_subnet_ids
    private_subnet_ids = module.network.private_subnet_ids
    task_subnet_ids    = module.network.task_subnet_ids
    assign_public_ip   = module.network.assign_public_ip
    worker_sg_id       = module.network.worker_sg_id
    endpoint_sg_id     = module.network.endpoint_sg_id
  }
}

output "settings" {
  description = "Feature flags and limits in effect (worker services use the limits from Phase 2)."
  value = {
    env                = var.env
    region             = var.region
    private_networking = var.private_networking
    malware_gate       = var.malware_gate
    scaling_mode       = var.scaling_mode
    chaos_hooks        = var.chaos_hooks
    max_tasks_live     = var.max_tasks_live
    max_tasks_backfill = var.max_tasks_backfill
  }
}

output "cluster_name" {
  description = "ECS cluster."
  value       = module.compute.cluster_name
}

output "worker_services" {
  description = "Per lane: service, task family, roles, log group, scaling alarms."
  value = { for lane, w in module.worker_service : lane => {
    service_name        = w.service_name
    task_family         = w.task_family
    task_role_arn       = w.task_role_arn
    execution_role_arn  = w.execution_role_arn
    log_group_name      = w.log_group_name
    scaling_alarm_names = w.scaling_alarm_names
    error_rate_alarm    = w.error_rate_alarm_name
  } }
}

output "dashboard_name" {
  description = "CloudWatch dashboard."
  value       = module.observability.dashboard_name
}

output "backfill" {
  description = "Backfill feeder for tools/backfill_manifest.py."
  value = {
    function_arn   = module.backfill.function_arn
    batch_role_arn = module.backfill.batch_role_arn
    batch_prefix   = module.backfill.batch_prefix
  }
}

output "api_endpoint" {
  description = "Upload API base URL (direct, without CloudFront)."
  value       = module.upload_api.api_endpoint
}

output "websocket_url" {
  description = "Realtime WebSocket URL."
  value       = module.realtime.websocket_url
}

output "chaos_template_id" {
  description = "FIS experiment template id (null unless chaos_hooks)."
  value       = module.chaos.experiment_template_id
}

output "site_url" {
  description = "CloudFront base URL (null while cdn_distribution is off, ADR-035); the API is <site_url>/api."
  value       = module.delivery.base_url
}

output "loadgen" {
  description = "Loadgen one-off task for `make load-remote`."
  value = {
    task_family    = module.loadgen.task_family
    log_group_name = module.loadgen.log_group_name
  }
}
