# UI host (ADR-038): one small Fargate task serving the web UI on a public IP while CloudFront is unavailable to the
# account (ADR-035). It replaces nothing: when cdn_distribution is on, set web_host = false and this goes away.
# Count-gated by var.enabled.

locals {
  count     = var.enabled ? 1 : 0
  name      = "${var.name_prefix}-web"
  param_arn = "arn:aws:ssm:${var.region}:${var.account_id}:parameter${var.param_prefix}/web/*"
}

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

resource "aws_security_group" "this" {
  count       = local.count
  name        = "${local.name}-sg"
  description = "UI host: HTTP in on the app port, HTTPS out to AWS APIs"
  vpc_id      = var.vpc_id

  ingress {
    #checkov:skip=CKV_AWS_260: Public UI by design (stand-in for CloudFront, ADR-038); only the app port is open.
    description = "UI over HTTP (no TLS without a domain or CloudFront, ADR-038)"
    from_port   = var.port
    to_port     = var.port
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  egress {
    description = "HTTPS to S3, SSM, ECR, CloudWatch Logs and the HTTP API"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_cloudwatch_log_group" "this" {
  #checkov:skip=CKV_AWS_338: 14-day retention is a deliberate cost choice for a dev/evaluation project (CLAUDE.md §6).
  count             = local.count
  name              = "${var.log_group_prefix}/web"
  retention_in_days = var.log_retention_days
  kms_key_id        = var.kms_key_arn
}

# ------------------------------------------------------------------ execution role: image, logs, Parameter Store
resource "aws_iam_role" "execution" {
  count              = local.count
  name               = "${local.name}-exec"
  description        = "ECS execution role of the UI host: ECR pull, its log group, its /web parameters."
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_trust.json
}

data "aws_iam_policy_document" "execution" {
  statement {
    sid       = "EcrAuth"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"] # GetAuthorizationToken has no resource-level permissions
  }
  statement {
    sid       = "PullImage"
    actions   = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"]
    resources = [var.repository_arn]
  }
  statement {
    sid       = "WriteOwnLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["arn:aws:logs:${var.region}:${var.account_id}:log-group:${var.log_group_prefix}/web:*"]
  }
  statement {
    sid       = "ReadOwnParameters"
    actions   = ["ssm:GetParameters"]
    resources = [local.param_arn]
  }
}

resource "aws_iam_role_policy" "execution" {
  count  = local.count
  name   = "least-privilege"
  role   = aws_iam_role.execution[0].id
  policy = data.aws_iam_policy_document.execution.json
}

# ------------------------------------------------------------------ task role: read what CloudFront would serve
resource "aws_iam_role" "task" {
  count              = local.count
  name               = "${local.name}-task"
  description        = "UI host task role: the same read-only object paths the CloudFront origins expose."
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_trust.json
}

data "aws_iam_policy_document" "task" {
  statement {
    sid     = "ReadSiteRunsThumbnails"
    actions = ["s3:GetObject"]
    resources = [
      "${var.bucket_arns["site"]}/config.json",
      "${var.bucket_arns["site"]}/build.json",
      "${var.bucket_arns["runs"]}/runs/*",
      "${var.bucket_arns["thumbnails"]}/t/*",
    ]
  }
}

resource "aws_iam_role_policy" "task" {
  count  = local.count
  name   = "least-privilege"
  role   = aws_iam_role.task[0].id
  policy = data.aws_iam_policy_document.task.json
}

# ------------------------------------------------------------------ task definition and service
resource "aws_ecs_task_definition" "this" {
  count                    = local.count
  family                   = local.name
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 256
  memory                   = 512
  execution_role_arn       = aws_iam_role.execution[0].arn
  task_role_arn            = aws_iam_role.task[0].arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "ARM64"
  }

  container_definitions = jsonencode([{
    name                   = "web"
    image                  = "${var.repository_url}:${var.image_tag}"
    essential              = true
    readonlyRootFilesystem = true
    user                   = "10001"
    portMappings           = [{ containerPort = var.port, protocol = "tcp" }]
    linuxParameters        = { initProcessEnabled = true }
    environment            = [{ name = "PORT", value = tostring(var.port) }, { name = "AWS_REGION", value = var.region }]
    secrets = [for k in ["API_ENDPOINT", "SITE_BUCKET", "RUNS_BUCKET", "THUMBNAILS_BUCKET"] : {
      name      = k
      valueFrom = "arn:aws:ssm:${var.region}:${var.account_id}:parameter${var.param_prefix}/web/${k}"
    }]
    healthCheck = {
      command     = ["CMD", "python", "-c", "import urllib.request;urllib.request.urlopen('http://127.0.0.1:${var.port}/healthz',timeout=2)"]
      interval    = 30
      timeout     = 5
      retries     = 3
      startPeriod = 15
    }
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.this[0].name
        awslogs-region        = var.region
        awslogs-stream-prefix = "web"
      }
    }
  }])
}

resource "aws_ecs_service" "this" {
  #checkov:skip=CKV_AWS_333: The public IP is the purpose of this stand-in for CloudFront (ADR-038); only the app port is open.
  count                  = local.count
  name                   = local.name
  cluster                = var.cluster_arn
  task_definition        = aws_ecs_task_definition.this[0].arn
  desired_count          = 1
  launch_type            = "FARGATE"
  enable_execute_command = false

  network_configuration {
    subnets          = var.public_subnet_ids
    security_groups  = [aws_security_group.this[0].id]
    assign_public_ip = true
  }

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }
}
