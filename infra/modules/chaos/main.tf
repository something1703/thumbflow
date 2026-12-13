# Chaos (architecture §16, E6): an AWS FIS experiment template that stops half of the running worker tasks, to prove
# that ECS replaces them and that the queue's visibility timeout returns their in-flight messages (no image is lost).
# Everything is count-gated by var.enabled. Nothing runs by itself: a human starts it with `aws fis start-experiment`.
locals {
  count     = var.enabled ? 1 : 0
  partition = data.aws_partition.current.partition
  task_arns = "arn:${local.partition}:ecs:${var.region}:${var.account_id}:task/${var.cluster_name}/*"
  template  = "${var.name_prefix}-stop-half-workers"
}

data "aws_partition" "current" {}

# ------------------------------------------------------------------ FIS role

data "aws_iam_policy_document" "trust" {
  count = local.count

  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["fis.amazonaws.com"]
    }
    # Confused-deputy guard recommended by the FIS user guide: only experiments of this account.
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [var.account_id]
    }
    condition {
      test     = "ArnLike"
      variable = "aws:SourceArn"
      values   = ["arn:${local.partition}:fis:${var.region}:${var.account_id}:experiment/*"]
    }
  }
}

# Permissions of the aws:ecs:stop-task action (FIS user guide, "aws:ecs:stop-task") limited to this cluster, plus the
# log-delivery actions FIS needs to write experiment logs.
data "aws_iam_policy_document" "fis" {
  count = local.count

  statement {
    sid       = "StopWorkerTasks"
    actions   = ["ecs:StopTask", "ecs:DescribeTasks"]
    resources = [local.task_arns]
    condition {
      test     = "ArnEquals"
      variable = "ecs:cluster"
      values   = [var.cluster_arn]
    }
  }

  # ListTasks takes no resource ARN; the condition key pins it to the cluster.
  statement {
    sid       = "FindWorkerTasks"
    actions   = ["ecs:ListTasks"]
    resources = ["*"]
    condition {
      test     = "ArnEquals"
      variable = "ecs:cluster"
      values   = [var.cluster_arn]
    }
  }

  # Target resolution reads tags; tag:GetResources has no resource-level permissions.
  statement {
    sid       = "ResolveTargetsByTag"
    actions   = ["tag:GetResources"]
    resources = ["*"]
  }

  # Experiment logging to CloudWatch Logs: the actions the FIS user guide lists for log delivery, none of which
  # accept resource ARNs.
  statement {
    sid = "DeliverExperimentLogs"
    actions = [
      "logs:CreateLogDelivery",
      "logs:PutResourcePolicy",
      "logs:DescribeResourcePolicies",
      "logs:DescribeLogGroups",
    ]
    resources = ["*"]
  }
}

resource "aws_iam_role" "fis" {
  count = local.count

  name               = "${var.name_prefix}-fis-experiment"
  description        = "Assumed by AWS FIS to stop worker tasks in ${var.cluster_name}, nothing else."
  assume_role_policy = data.aws_iam_policy_document.trust[0].json
}

resource "aws_iam_role_policy" "fis" {
  count = local.count

  name   = "stop-worker-tasks"
  role   = aws_iam_role.fis[0].id
  policy = data.aws_iam_policy_document.fis[0].json
}

# ------------------------------------------------------------------ experiment logs

resource "aws_cloudwatch_log_group" "fis" {
  #checkov:skip=CKV_AWS_338: 14-day retention is a deliberate cost choice for a dev/evaluation project (CLAUDE.md §6).
  #checkov:skip=CKV_AWS_158: FIS delivers through delivery.logs.amazonaws.com, which the project key policy does not allow; the log holds action names and task ARNs only (ADR-024).
  count = local.count

  name              = "${var.log_group_prefix}/fis"
  retention_in_days = var.log_retention_days
}

# ------------------------------------------------------------------ experiment template

resource "aws_fis_experiment_template" "stop_half_workers" {
  count = local.count

  description = "Stop ${var.stop_percent}% of the running worker tasks of ${join(", ", sort(keys(var.services)))} (E6). ECS must replace them and no image may be lost."
  role_arn    = aws_iam_role.fis[0].arn

  tags = { Name = local.template }

  stop_condition {
    source = "aws:cloudwatch:alarm"
    value  = var.stop_condition_alarm_arn
  }

  log_configuration {
    log_schema_version = 2
    cloudwatch_logs_configuration {
      log_group_arn = "${aws_cloudwatch_log_group.fis[0].arn}:*"
    }
  }

  dynamic "action" {
    for_each = var.services
    content {
      name      = "stop-${action.key}-tasks"
      action_id = "aws:ecs:stop-task"
      target {
        key   = "Tasks"
        value = "${action.key}-tasks"
      }
    }
  }

  dynamic "target" {
    for_each = var.services
    content {
      name           = "${target.key}-tasks"
      resource_type  = "aws:ecs:task"
      selection_mode = "PERCENT(${var.stop_percent})"
      parameters = {
        cluster = var.cluster_name
        service = target.value
      }
    }
  }

  depends_on = [aws_iam_role_policy.fis]
}
