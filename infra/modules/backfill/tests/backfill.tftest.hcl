# Plan-only tests with a mocked provider: Lambda shape, code ownership, and the two roles' blast radius.
# Policy documents are asserted through their statement blocks (the provider mock cannot render JSON).
mock_provider "aws" {
  mock_data "aws_iam_policy_document" {
    defaults = { json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}" }
  }
  mock_resource "aws_lambda_function" {
    override_during = plan
    defaults        = { arn = "arn:aws:lambda:ap-south-1:123456789012:function:uc15-test-backfill-enqueue" }
  }
  mock_resource "aws_cloudwatch_log_group" {
    override_during = plan
    defaults        = { arn = "arn:aws:logs:ap-south-1:123456789012:log-group:/uc15/test/backfill-enqueue" }
  }
}

variables {
  name_prefix      = "uc15-test"
  account_id       = "123456789012"
  queue_arn        = "arn:aws:sqs:ap-south-1:123456789012:uc15-test-backfill"
  queue_url        = "https://sqs.ap-south-1.amazonaws.com/123456789012/uc15-test-backfill"
  runs_bucket_arn  = "arn:aws:s3:::uc15-test-runs-123456789012"
  kms_key_arn      = "arn:aws:kms:ap-south-1:123456789012:key/00000000-0000-0000-0000-000000000000"
  log_group_prefix = "/uc15/test"
  package_path     = "tests/fixtures/placeholder.zip"
}

run "lambda_shape" {
  command = plan

  assert {
    condition     = aws_lambda_function.enqueue.runtime == "python3.12" && aws_lambda_function.enqueue.architectures == tolist(["arm64"]) && aws_lambda_function.enqueue.handler == "backfill_enqueue.app.handler"
    error_message = "python3.12 on arm64 with the backfill_enqueue.app handler"
  }
  assert {
    condition     = aws_lambda_function.enqueue.function_name == "uc15-test-backfill-enqueue"
    error_message = "function name follows project-env-thing"
  }
  assert {
    condition     = aws_lambda_function.enqueue.environment[0].variables.QUEUE_URL == "https://sqs.ap-south-1.amazonaws.com/123456789012/uc15-test-backfill" && aws_lambda_function.enqueue.environment[0].variables.DEFAULT_SPEC_VERSION == "2"
    error_message = "queue URL comes from the input, spec version defaults to 2"
  }
  assert {
    condition     = aws_lambda_function.enqueue.environment[0].variables.POWERTOOLS_METRICS_NAMESPACE == "UC15/Pipeline"
    error_message = "metrics go to the contract namespace (02-contracts §8)"
  }
  assert {
    condition     = aws_lambda_function.enqueue.tracing_config[0].mode == "Active"
    error_message = "X-Ray tracing on"
  }
  assert {
    condition     = aws_lambda_function.enqueue.logging_config[0].log_group == "/uc15/test/backfill-enqueue" && aws_cloudwatch_log_group.enqueue.retention_in_days == 14
    error_message = "logs go to the project log group (covered by the CMK key policy), 14 days"
  }
  assert {
    condition     = aws_cloudwatch_log_group.enqueue.kms_key_id == "arn:aws:kms:ap-south-1:123456789012:key/00000000-0000-0000-0000-000000000000"
    error_message = "log group encrypted with the project CMK"
  }
}

run "code_is_owned_by_ci_after_first_apply" {
  command = plan

  assert {
    condition     = aws_lambda_function.enqueue.filename == "tests/fixtures/placeholder.zip" && aws_lambda_function.enqueue.source_code_hash != null
    error_message = "first apply creates the function from package_path"
  }
}

run "function_role_may_only_send_to_the_backfill_queue" {
  command = plan

  assert {
    condition     = length([for s in data.aws_iam_policy_document.enqueue.statement : s if s.sid == "SendToBackfillQueue" && s.actions == toset(["sqs:SendMessage"]) && s.resources == toset(["arn:aws:sqs:ap-south-1:123456789012:uc15-test-backfill"])]) == 1
    error_message = "sqs:SendMessage on exactly the backfill queue"
  }
  assert {
    condition     = !anytrue([for s in data.aws_iam_policy_document.enqueue.statement : length(setintersection(s.actions, toset(["sqs:ReceiveMessage", "sqs:*", "s3:*", "kms:Decrypt"]))) > 0])
    error_message = "no receive, no S3, no KMS on the function role (SSE-SQS needs no grant)"
  }
  assert {
    condition     = one(data.aws_iam_policy_document.lambda_trust.statement).principals.*.identifiers[0] == toset(["lambda.amazonaws.com"])
    error_message = "only the Lambda service assumes the function role"
  }
}

run "batch_role_is_scoped_to_manifests_reports_and_the_function" {
  command = plan

  assert {
    condition     = one(data.aws_iam_policy_document.batch_trust.statement).principals.*.identifiers[0] == toset(["batchoperations.s3.amazonaws.com"])
    error_message = "S3 Batch Operations assumes the role"
  }
  assert {
    condition     = one([for s in data.aws_iam_policy_document.batch.statement : s.resources if s.sid == "ReadManifests"]) == toset(["arn:aws:s3:::uc15-test-runs-123456789012/batch/manifests/*"])
    error_message = "read access only under <batch_prefix>/manifests/"
  }
  assert {
    condition     = one([for s in data.aws_iam_policy_document.batch.statement : s.resources if s.sid == "WriteCompletionReports"]) == toset(["arn:aws:s3:::uc15-test-runs-123456789012/batch/reports/*"]) && one([for s in data.aws_iam_policy_document.batch.statement : s.actions if s.sid == "WriteCompletionReports"]) == toset(["s3:PutObject"])
    error_message = "write access only to <batch_prefix>/reports/"
  }
  assert {
    condition     = one([for s in data.aws_iam_policy_document.batch.statement : s.resources if s.sid == "InvokeEnqueueFunction"]) == toset(["arn:aws:lambda:ap-south-1:123456789012:function:uc15-test-backfill-enqueue", "arn:aws:lambda:ap-south-1:123456789012:function:uc15-test-backfill-enqueue:*"])
    error_message = "invoke exactly the enqueue function (and its versions)"
  }
  assert {
    condition     = !anytrue([for s in data.aws_iam_policy_document.batch.statement : anytrue([for r in s.resources : strcontains(r, "originals")]) || anytrue([for a in s.actions : startswith(a, "kms:")])])
    error_message = "a LambdaInvoke job needs no access to the originals bucket or the CMK"
  }
}

run "batch_prefix_is_configurable" {
  command = plan
  variables {
    batch_prefix = "batch"
  }

  assert {
    condition     = one([for s in data.aws_iam_policy_document.batch.statement : s.resources if s.sid == "ReadManifests"]) == toset(["arn:aws:s3:::uc15-test-runs-123456789012/batch/manifests/*"]) && output.batch_prefix == "batch"
    error_message = "batch_prefix moves both the manifest and the report grants"
  }
}

run "spec_version_is_configurable" {
  command = plan
  variables {
    spec_version = 3
  }

  assert {
    condition     = aws_lambda_function.enqueue.environment[0].variables.DEFAULT_SPEC_VERSION == "3"
    error_message = "spec_version feeds DEFAULT_SPEC_VERSION"
  }
}

run "outputs_expose_what_the_tools_need" {
  command = plan

  assert {
    condition     = output.function_name == "uc15-test-backfill-enqueue" && output.function_arn == "arn:aws:lambda:ap-south-1:123456789012:function:uc15-test-backfill-enqueue"
    error_message = "function name and ARN outputs"
  }
}

run "bad_inputs_refused" {
  command = plan
  variables {
    queue_url    = "http://insecure"
    account_id   = "123"
    package_path = "dist/code.tar"
  }
  expect_failures = [var.queue_url, var.account_id, var.package_path]
}

run "bad_batch_prefix_refused" {
  command = plan
  variables {
    batch_prefix = "/runs/batch/"
  }
  expect_failures = [var.batch_prefix]
}

run "log_retention_fixed" {
  command = plan
  variables {
    log_retention_days = 30
  }
  expect_failures = [var.log_retention_days]
}
