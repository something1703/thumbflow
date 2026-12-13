# One-off load generator task (`make load-remote`, Phase 5A.2): runs tools/loadgen.py on Fargate arm64 next to the
# pipeline so client-side latency is not dominated by a laptop uplink. Not a service: started by `ecs:RunTask`.

data "aws_iam_policy_document" "ecs_tasks_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [var.account_id]
    }
  }
}

resource "aws_cloudwatch_log_group" "this" {
  #checkov:skip=CKV_AWS_338: 14-day retention is a deliberate cost choice for a dev/evaluation project (CLAUDE.md §6).
  name              = "${var.log_group_prefix}/loadgen"
  retention_in_days = var.log_retention_days
  kms_key_id        = var.kms_key_arn
}

# ------------------------------------------------------------------ execution role: pull the image, write logs
resource "aws_iam_role" "execution" {
  name               = "${var.name_prefix}-loadgen-exec"
  description        = "ECS execution role of the loadgen task: ECR pull and its own log group only."
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_trust.json
}

data "aws_iam_policy_document" "execution" {
  statement {
    sid       = "EcrAuth"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"] # GetAuthorizationToken has no resource-level permissions
  }
  statement {
    sid       = "PullLoadgenImage"
    actions   = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"]
    resources = [var.repository_arn]
  }
  statement {
    sid       = "WriteOwnLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.this.arn}:*"]
  }
}

resource "aws_iam_role_policy" "execution" {
  name   = "least-privilege"
  role   = aws_iam_role.execution.id
  policy = data.aws_iam_policy_document.execution.json
}

# ------------------------------------------------------------------ task role: read the corpus, write its client log
resource "aws_iam_role" "task" {
  name               = "${var.name_prefix}-loadgen-task"
  description        = "Loadgen task role: read corpus/*, write runs/<run_id>/client.jsonl. Uploads use presigned POSTs, so no originals access."
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_trust.json
}

data "aws_iam_policy_document" "task" {
  statement {
    sid       = "ReadCorpus"
    actions   = ["s3:GetObject"]
    resources = ["${var.runs_bucket_arn}/corpus/*"]
  }
  statement {
    sid       = "WriteClientLogs"
    actions   = ["s3:GetObject", "s3:PutObject"]
    resources = ["${var.runs_bucket_arn}/runs/*"]
  }
  statement {
    sid       = "ListCorpusAndRuns"
    actions   = ["s3:ListBucket"]
    resources = [var.runs_bucket_arn]
    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = ["corpus/*", "runs/*"]
    }
  }
}

resource "aws_iam_role_policy" "task" {
  name   = "least-privilege"
  role   = aws_iam_role.task.id
  policy = data.aws_iam_policy_document.task.json
}

# ------------------------------------------------------------------ task definition
resource "aws_ecs_task_definition" "this" {
  family                   = "${var.name_prefix}-loadgen"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.cpu
  memory                   = var.memory
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "ARM64"
  }

  volume {
    name = "tmp"
  }

  container_definitions = jsonencode([{
    name                   = "loadgen"
    image                  = "${var.repository_url}:${var.image_tag}"
    essential              = true
    readonlyRootFilesystem = true
    user                   = "10001"
    linuxParameters        = { initProcessEnabled = true }
    mountPoints            = [{ sourceVolume = "tmp", containerPath = "/tmp", readOnly = false }]
    environment = [
      { name = "UC15_RUNS_DIR", value = "/tmp/runs" },
      { name = "AWS_REGION", value = var.region },
    ]
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.this.name
        awslogs-region        = var.region
        awslogs-stream-prefix = "loadgen"
      }
    }
  }])
}
