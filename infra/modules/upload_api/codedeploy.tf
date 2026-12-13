# Canary deployment of the API (ADR-026). CI publishes a version and calls create-deployment with an AppSpec
# (CurrentVersion -> TargetVersion for alias live); CodeDeploy sends 10 % of requests to the new version for 5 minutes,
# then 100 %, and rolls back automatically if either alarm fires (or the deployment fails/is stopped).
resource "aws_codedeploy_app" "this" {
  name             = "${var.name_prefix}-api"
  compute_platform = "Lambda"
}

data "aws_iam_policy_document" "codedeploy_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["codedeploy.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [var.account_id]
    }
  }
}

resource "aws_iam_role" "codedeploy" {
  name               = "${var.name_prefix}-api-codedeploy"
  description        = "CodeDeploy service role: shifts alias ${local.alias_name} of ${local.function_name} and reads the rollback alarms."
  assume_role_policy = data.aws_iam_policy_document.codedeploy_trust.json
}

# AWS-managed service-role policy for Lambda deployments (alias update, alarm describe, hook invoke).
resource "aws_iam_role_policy_attachment" "codedeploy" {
  role       = aws_iam_role.codedeploy.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSCodeDeployRoleForLambda"
}

resource "aws_codedeploy_deployment_group" "this" {
  app_name               = aws_codedeploy_app.this.name
  deployment_group_name  = "${var.name_prefix}-api-live"
  service_role_arn       = aws_iam_role.codedeploy.arn
  deployment_config_name = var.deployment_config_name

  deployment_style {
    deployment_option = "WITH_TRAFFIC_CONTROL"
    deployment_type   = "BLUE_GREEN"
  }

  auto_rollback_configuration {
    enabled = true
    events  = ["DEPLOYMENT_FAILURE", "DEPLOYMENT_STOP_ON_ALARM"]
  }

  alarm_configuration {
    enabled                   = true
    alarms                    = local.codedeploy_alarm
    ignore_poll_alarm_failure = false
  }

  depends_on = [aws_iam_role_policy_attachment.codedeploy]
}
