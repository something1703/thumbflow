# Saved Logs Insights queries (Phase 3.6), one file per query in queries/. Field names follow the worker's JSON
# log lines (02-contracts; worker logging).
locals {
  worker_log_groups = [for s in var.worker_services : s.log_group_name]
  query_files       = fileset("${path.module}/queries", "*.logsql")
}

resource "aws_cloudwatch_query_definition" "this" {
  for_each = { for f in local.query_files : trimsuffix(f, ".logsql") => f }

  name            = "${var.name_prefix}/${each.key}"
  log_group_names = local.worker_log_groups
  query_string    = trimspace(file("${path.module}/queries/${each.value}"))
}
