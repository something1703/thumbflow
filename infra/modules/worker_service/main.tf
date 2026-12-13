locals {
  name      = "${var.name_prefix}-worker-${var.lane}"
  log_group = "${var.log_group_prefix}/worker-${var.lane}"
}

resource "aws_cloudwatch_log_group" "this" {
  #checkov:skip=CKV_AWS_338: 14-day retention is a deliberate cost choice for a dev/evaluation project (CLAUDE.md §6).
  name              = local.log_group
  retention_in_days = var.log_retention_days
  kms_key_id        = var.kms_key_arn
}

resource "aws_ecs_task_definition" "this" {
  family                   = local.name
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
    name                   = "worker"
    image                  = var.image_uri
    essential              = true
    readonlyRootFilesystem = true
    stopTimeout            = var.stop_timeout
    mountPoints            = [{ sourceVolume = "tmp", containerPath = "/tmp", readOnly = false }]
    linuxParameters        = { initProcessEnabled = true }
    # Only LANE and AWS_REGION are plain environment; everything else comes from Parameter Store (ADR-025).
    environment = [
      { name = "LANE", value = var.lane },
      { name = "AWS_REGION", value = var.region },
    ]
    secrets = [for name in sort(keys(var.secrets)) : { name = name, valueFrom = var.secrets[name] }]
    healthCheck = {
      command     = ["CMD-SHELL", "python -m thumbnailer.health || exit 1"]
      interval    = 30
      timeout     = 5
      retries     = 3
      startPeriod = 30
    }
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.this.name
        awslogs-region        = var.region
        awslogs-stream-prefix = "worker"
        mode                  = "non-blocking"
        max-buffer-size       = "4m"
      }
    }
  }])
}

resource "aws_ecs_service" "this" {
  name                    = local.name
  cluster                 = var.cluster_arn
  task_definition         = aws_ecs_task_definition.this.arn
  desired_count           = 0
  platform_version        = "LATEST"
  propagate_tags          = "SERVICE"
  enable_ecs_managed_tags = true
  # ECS Exec is off: it needs a writable root filesystem for the SSM agent (ADR-031).
  enable_execute_command = false

  dynamic "capacity_provider_strategy" {
    for_each = var.capacity_strategy
    content {
      capacity_provider = capacity_provider_strategy.value.capacity_provider
      weight            = capacity_provider_strategy.value.weight
      base              = capacity_provider_strategy.value.base
    }
  }

  network_configuration {
    subnets          = var.subnet_ids
    security_groups  = var.security_group_ids
    assign_public_ip = var.assign_public_ip
  }

  # Rolling (ADR-026): new tasks start next to old ones; old ones drain on SIGTERM.
  deployment_minimum_healthy_percent = 100
  deployment_maximum_percent         = 200

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  # Alarm-based rollback (ADR-026): ECS watches the lane's error rate during the deployment and its bake time.
  alarms {
    alarm_names = [aws_cloudwatch_metric_alarm.error_rate.alarm_name]
    enable      = true
    rollback    = true
  }

  lifecycle {
    # CI owns the running revision, autoscaling owns the count (ADR-007).
    ignore_changes = [task_definition, desired_count]
  }
}
