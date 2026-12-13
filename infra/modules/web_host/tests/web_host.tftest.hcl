mock_provider "aws" {
  mock_data "aws_iam_policy_document" {
    defaults = {
      json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}"
    }
  }
}

variables {
  enabled           = true
  name_prefix       = "uc15-test"
  account_id        = "123456789012"
  region            = "ap-south-1"
  vpc_id            = "vpc-12345678"
  public_subnet_ids = ["subnet-11111111", "subnet-22222222"]
  cluster_arn       = "arn:aws:ecs:ap-south-1:123456789012:cluster/uc15-test"
  repository_url    = "123456789012.dkr.ecr.ap-south-1.amazonaws.com/uc15-test/web"
  repository_arn    = "arn:aws:ecr:ap-south-1:123456789012:repository/uc15-test/web"
  image_tag         = "sha-0123456789ab"
  bucket_arns = {
    site       = "arn:aws:s3:::uc15-test-site"
    runs       = "arn:aws:s3:::uc15-test-runs"
    thumbnails = "arn:aws:s3:::uc15-test-thumbnails"
    originals  = "arn:aws:s3:::uc15-test-originals"
  }
  param_prefix     = "/uc15/test"
  kms_key_arn      = "arn:aws:kms:ap-south-1:123456789012:key/00000000-0000-0000-0000-000000000000"
  log_group_prefix = "/uc15/test"
}

run "one_small_public_task" {
  command = plan

  assert {
    condition     = aws_ecs_service.this[0].desired_count == 1 && one(aws_ecs_service.this[0].network_configuration).assign_public_ip
    error_message = "one task with a public IP"
  }

  assert {
    condition     = aws_ecs_task_definition.this[0].cpu == "256" && one(aws_ecs_task_definition.this[0].runtime_platform).cpu_architecture == "ARM64"
    error_message = "0.25 vCPU on arm64"
  }

  assert {
    condition     = jsondecode(aws_ecs_task_definition.this[0].container_definitions)[0].readonlyRootFilesystem
    error_message = "read-only root filesystem"
  }
}

run "never_reads_originals" {
  command = plan

  assert {
    condition     = alltrue([for s in data.aws_iam_policy_document.task.statement : alltrue([for r in s.resources : !startswith(r, "arn:aws:s3:::uc15-test-originals")])])
    error_message = "the UI host must not read the originals bucket"
  }
}

run "disabled_creates_nothing" {
  command = plan

  variables {
    enabled = false
  }

  assert {
    condition     = length(aws_ecs_service.this) == 0 && length(aws_security_group.this) == 0
    error_message = "disabled means no resources"
  }
}
