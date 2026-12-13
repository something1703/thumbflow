# The two alarms CodeDeploy watches during the canary (architecture §11). Both go to the alarm topic as well, so a
# rollback is visible as an email. Quiet when idle: no datapoints -> notBreaching, so they never block a deploy.

# api-5xx-rate: API Gateway 5xx responses as a percentage of requests, 1-minute period. A build that fails every
# request (FAULT_MODE=api_5xx) puts ~10 % of traffic in error while it takes 10 % of the requests.
resource "aws_cloudwatch_metric_alarm" "api_5xx_rate" {
  alarm_name          = "${var.name_prefix}-api-5xx-rate"
  alarm_description   = "API Gateway 5xx above ${var.api_5xx_threshold_pct}% of requests over 1 minute. CodeDeploy rolls the canary back when this fires."
  comparison_operator = "GreaterThanThreshold"
  threshold           = var.api_5xx_threshold_pct
  evaluation_periods  = 1
  datapoints_to_alarm = 1
  treat_missing_data  = "notBreaching"
  alarm_actions       = [var.alarm_topic_arn]
  ok_actions          = [var.alarm_topic_arn]

  metric_query {
    id          = "rate"
    expression  = "IF(requests > 0, 100 * FILL(errors, 0) / requests, 0)"
    label       = "5xx rate %"
    return_data = true
  }

  metric_query {
    id = "errors"
    metric {
      namespace   = "AWS/ApiGateway"
      metric_name = "5xx"
      dimensions  = { ApiId = aws_apigatewayv2_api.this.id, Stage = aws_apigatewayv2_stage.default.name }
      stat        = "Sum"
      period      = 60
    }
  }

  metric_query {
    id = "requests"
    metric {
      namespace   = "AWS/ApiGateway"
      metric_name = "Count"
      dimensions  = { ApiId = aws_apigatewayv2_api.this.id, Stage = aws_apigatewayv2_stage.default.name }
      stat        = "Sum"
      period      = 60
    }
  }
}

# api-lambda-errors: unhandled exceptions on the alias (Resource = function:alias), so the old version's errors after
# a rollback do not mask the new version's and vice versa. 2 of 2 minutes.
resource "aws_cloudwatch_metric_alarm" "lambda_errors" {
  alarm_name          = "${var.name_prefix}-api-lambda-errors"
  alarm_description   = "Unhandled errors on alias ${local.alias_name} of ${local.function_name} for 2 consecutive minutes. CodeDeploy rolls the canary back when this fires."
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = aws_lambda_function.this.function_name, Resource = "${aws_lambda_function.this.function_name}:${aws_lambda_alias.live.name}" }
  statistic           = "Sum"
  period              = 60
  evaluation_periods  = 2
  datapoints_to_alarm = 2
  comparison_operator = "GreaterThanThreshold"
  threshold           = 0
  treat_missing_data  = "notBreaching"
  alarm_actions       = [var.alarm_topic_arn]
  ok_actions          = [var.alarm_topic_arn]
}
