# EventBridge -> events_relay -> firehose (architecture §14): worker task changes, service actions, alarm transitions.

locals {
  service_arn_prefix = "${replace(var.cluster_arn, ":cluster/", ":service/")}/"

  relay_rules = {
    ecs-task = {
      description = "ECS task state changes of the project cluster, relayed to the live UI."
      pattern = {
        source      = ["aws.ecs"]
        detail-type = ["ECS Task State Change"]
        detail      = { clusterArn = [var.cluster_arn] }
      }
    }
    ecs-service = {
      description = "ECS service actions (steady state, deployments, scaling) of the project cluster, relayed to the live UI."
      pattern = {
        source      = ["aws.ecs"]
        detail-type = ["ECS Service Action"]
        resources   = [{ prefix = local.service_arn_prefix }]
      }
    }
    alarm = {
      description = "CloudWatch alarm state changes of the project's alarms, relayed to the live UI."
      pattern = {
        source      = ["aws.cloudwatch"]
        detail-type = ["CloudWatch Alarm State Change"]
        detail      = { alarmName = [{ prefix = "${var.name_prefix}-" }] }
      }
    }
  }
}

resource "aws_cloudwatch_event_rule" "relay" {
  for_each = local.relay_rules

  name          = "${var.name_prefix}-rt-${each.key}"
  description   = each.value.description
  event_pattern = jsonencode(each.value.pattern)
}

resource "aws_cloudwatch_event_target" "relay" {
  for_each = local.relay_rules

  rule = aws_cloudwatch_event_rule.relay[each.key].name
  arn  = aws_lambda_function.this["events_relay"].arn

  # A display event older than 5 minutes is not worth delivering.
  retry_policy {
    maximum_retry_attempts       = 2
    maximum_event_age_in_seconds = 300
  }
}

resource "aws_lambda_permission" "relay" {
  for_each = local.relay_rules

  statement_id  = "AllowEventBridge${replace(title(replace(each.key, "-", " ")), " ", "")}"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.this["events_relay"].function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.relay[each.key].arn
}
