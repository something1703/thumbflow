# Auto-healing made visible (architecture §15): a worker task that stops for any reason other than scale-in or a
# deployment sends "task replaced: <reason>" to the alerts topic. ECS reports both of those as
# "Scaling activity initiated by (deployment ...)"; health-check replacements, crashes, Spot interruptions and
# manual stops all pass the filter. ECS starts the replacement itself; this only tells a human it happened.
resource "aws_cloudwatch_event_rule" "task_replaced" {
  name        = "${var.name_prefix}-task-replaced"
  description = "Worker task stopped outside scale-in and deployments (auto-healing)."
  event_pattern = jsonencode({
    source        = ["aws.ecs"]
    "detail-type" = ["ECS Task State Change"]
    detail = {
      clusterArn    = [var.cluster_arn]
      lastStatus    = ["STOPPED"]
      desiredStatus = ["STOPPED"]
      stoppedReason = [{ "anything-but" = { prefix = "Scaling activity initiated by" } }]
    }
  })
}

resource "aws_cloudwatch_event_target" "task_replaced" {
  rule      = aws_cloudwatch_event_rule.task_replaced.name
  target_id = "alerts"
  arn       = aws_sns_topic.alerts.arn

  input_transformer {
    input_paths = {
      group   = "$.detail.group"
      task    = "$.detail.taskArn"
      reason  = "$.detail.stoppedReason"
      code    = "$.detail.stopCode"
      stopped = "$.detail.stoppedAt"
    }
    input_template = "\"task replaced: <reason> (stopCode <code>, <group>, task <task>, stopped <stopped>). ECS starts a replacement automatically; in-flight messages return to the queue after their visibility timeout.\""
  }
}
