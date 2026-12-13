mock_provider "aws" {
  mock_data "aws_iam_policy_document" {
    defaults = {
      json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}"
    }
  }
}

variables {
  name_prefix      = "uc15-test"
  account_id       = "123456789012"
  region           = "ap-south-1"
  repository_url   = "123456789012.dkr.ecr.ap-south-1.amazonaws.com/uc15-test/loadgen"
  repository_arn   = "arn:aws:ecr:ap-south-1:123456789012:repository/uc15-test/loadgen"
  image_tag        = "sha-0123456789ab"
  runs_bucket_arn  = "arn:aws:s3:::uc15-test-runs-123456789012"
  kms_key_arn      = "arn:aws:kms:ap-south-1:123456789012:key/00000000-0000-0000-0000-000000000000"
  log_group_prefix = "/uc15/test"
}

run "task_definition_shape" {
  command = plan

  assert {
    condition     = aws_ecs_task_definition.this.family == "uc15-test-loadgen" && one(aws_ecs_task_definition.this.runtime_platform).cpu_architecture == "ARM64"
    error_message = "family uc15-<env>-loadgen on arm64, as tools/loadgen.py expects"
  }

  assert {
    condition     = jsondecode(aws_ecs_task_definition.this.container_definitions)[0].name == "loadgen" && jsondecode(aws_ecs_task_definition.this.container_definitions)[0].readonlyRootFilesystem
    error_message = "container loadgen with a read-only root filesystem"
  }

  assert {
    condition     = endswith(jsondecode(aws_ecs_task_definition.this.container_definitions)[0].image, ":sha-0123456789ab")
    error_message = "immutable sha-* tag, never latest"
  }
}

run "task_role_is_scoped_to_corpus_and_runs" {
  command = plan

  assert {
    condition     = one([for s in data.aws_iam_policy_document.task.statement : s.resources if s.sid == "ReadCorpus"]) == toset(["arn:aws:s3:::uc15-test-runs-123456789012/corpus/*"])
    error_message = "corpus is read-only"
  }

  assert {
    condition     = one([for s in data.aws_iam_policy_document.task.statement : s.resources if s.sid == "WriteClientLogs"]) == toset(["arn:aws:s3:::uc15-test-runs-123456789012/runs/*"])
    error_message = "writes only under runs/"
  }
}

run "latest_tag_refused" {
  command = plan

  variables {
    image_tag = "latest"
  }

  expect_failures = [var.image_tag]
}
