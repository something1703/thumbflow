# Dashboard uc15-<env>-pipeline (architecture §15) rendered from a template: one column per lane.
resource "aws_cloudwatch_dashboard" "pipeline" {
  dashboard_name = "${var.name_prefix}-pipeline"
  dashboard_body = templatefile("${path.module}/dashboard.json.tftpl", {
    name_prefix = var.name_prefix
    region      = var.region
    cluster     = var.cluster_name
    runbook_url = var.runbook_url
    slo_p95_ms  = var.slo_p95_ms

    error_rate_threshold_pct = var.error_rate_threshold_pct
    alarm_arns = concat(
      [for a in aws_cloudwatch_metric_alarm.dlq_not_empty : a.arn],
      [aws_cloudwatch_metric_alarm.live_oldest_age.arn, aws_cloudwatch_metric_alarm.slo_latency.arn],
      [for s in var.worker_services : s.error_rate_alarm_arn],
    )
    lanes = [for lane in sort(keys(var.worker_services)) : {
      lane    = lane
      queue   = var.queue_names[lane]
      dlq     = var.dlq_names[lane]
      service = var.worker_services[lane].service_name
    }]
  })
}
