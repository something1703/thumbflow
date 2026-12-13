# Backfill (architecture §13, ADR-020): S3 Batch Operations invokes the enqueue Lambda once per object; the Lambda
# sends one shape-D message to the backfill queue (contracts §4). Two roles, both least-privilege:
#   - the function role: SendMessage on the backfill queue, its own log group, X-Ray segments;
#   - the Batch Operations role: read the manifest, invoke this function, write the completion report.
locals {
  function_name = "${var.name_prefix}-backfill-enqueue"
  log_group     = "${var.log_group_prefix}/backfill-enqueue"
  manifests_arn = "${var.runs_bucket_arn}/${var.batch_prefix}/manifests/*"
  reports_arn   = "${var.runs_bucket_arn}/${var.batch_prefix}/reports/*"
}

resource "aws_cloudwatch_log_group" "enqueue" {
  #checkov:skip=CKV_AWS_338: 14-day retention is a deliberate cost choice for a dev/evaluation project (CLAUDE.md §6).
  name              = local.log_group
  retention_in_days = var.log_retention_days
  kms_key_id        = var.kms_key_arn
}

# ------------------------------------------------------------------ enqueue Lambda role

data "aws_iam_policy_document" "lambda_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [var.account_id]
    }
  }
}

data "aws_iam_policy_document" "enqueue" {
  statement {
    sid       = "SendToBackfillQueue"
    actions   = ["sqs:SendMessage"]
    resources = [var.queue_arn]
  }

  statement {
    sid       = "WriteOwnLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.enqueue.arn}:*"]
  }

  # X-Ray's segment APIs accept no resource-level restriction.
  statement {
    sid       = "WriteTraceSegments"
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
    resources = ["*"]
  }
}

resource "aws_iam_role" "enqueue" {
  name               = "${local.function_name}-role"
  description        = "Execution role of ${local.function_name}: send to the backfill queue and write logs, nothing else."
  assume_role_policy = data.aws_iam_policy_document.lambda_trust.json
}

resource "aws_iam_role_policy" "enqueue" {
  name   = "enqueue"
  role   = aws_iam_role.enqueue.id
  policy = data.aws_iam_policy_document.enqueue.json
}

# ------------------------------------------------------------------ enqueue Lambda

resource "aws_lambda_function" "enqueue" {
  #checkov:skip=CKV_AWS_116: Invoked synchronously by S3 Batch Operations, which retries TemporaryFailure itself; a Lambda DLQ only serves asynchronous invocations.
  #checkov:skip=CKV_AWS_117: The function only calls the SQS public endpoint; a VPC would need NAT or an interface endpoint for no isolation gain (ADR-005).
  #checkov:skip=CKV_AWS_272: Code signing is out of scope for a course project; CI deploys from this repository through OIDC only.
  #checkov:skip=CKV_AWS_173: Environment variables hold the queue URL and a spec number, neither is secret (ADR-025).
  #checkov:skip=CKV_AWS_115: Reserved concurrency would need unreserved account concurrency >= 10; new accounts start at 10 total. Batch Operations paces itself.
  function_name = local.function_name
  description   = "S3 Batch Operations (schema 2.0) task -> one backfill message (contracts shape D)."
  role          = aws_iam_role.enqueue.arn
  runtime       = "python3.12"
  architectures = ["arm64"]
  handler       = "backfill_enqueue.app.handler"
  memory_size   = var.memory_size
  timeout       = var.timeout

  filename         = var.package_path
  source_code_hash = filebase64sha256(var.package_path)

  environment {
    variables = {
      QUEUE_URL                    = var.queue_url
      DEFAULT_SPEC_VERSION         = tostring(var.spec_version)
      POWERTOOLS_SERVICE_NAME      = "backfill-enqueue"
      POWERTOOLS_METRICS_NAMESPACE = "UC15/Pipeline"
      LOG_LEVEL                    = "INFO"
    }
  }

  tracing_config {
    mode = "Active"
  }

  logging_config {
    log_group  = aws_cloudwatch_log_group.enqueue.name
    log_format = "Text"
  }

  depends_on = [aws_iam_role_policy.enqueue]

  lifecycle {
    # CI owns the code after the first apply (deploy-lambdas.yml), as it owns the worker task definition (ADR-007).
    ignore_changes = [filename, source_code_hash]
  }
}

# ------------------------------------------------------------------ Batch Operations role

# Trust policy as in the S3 user guide ("Granting permissions for Batch Operations"): the service principal only.
data "aws_iam_policy_document" "batch_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["batchoperations.s3.amazonaws.com"]
    }
  }
}

# A LambdaInvoke job never reads the objects it lists: the function only needs their names. So the role gets the
# manifest, the function and the report prefix, and no access to the originals bucket or its CMK.
data "aws_iam_policy_document" "batch" {
  statement {
    sid       = "ReadManifests"
    actions   = ["s3:GetObject", "s3:GetObjectVersion"]
    resources = [local.manifests_arn]
  }

  statement {
    sid       = "LocateRunsBucket"
    actions   = ["s3:GetBucketLocation"]
    resources = [var.runs_bucket_arn]
  }

  statement {
    sid       = "InvokeEnqueueFunction"
    actions   = ["lambda:InvokeFunction"]
    resources = [aws_lambda_function.enqueue.arn, "${aws_lambda_function.enqueue.arn}:*"]
  }

  statement {
    sid       = "WriteCompletionReports"
    actions   = ["s3:PutObject"]
    resources = [local.reports_arn]
  }
}

resource "aws_iam_role" "batch" {
  name               = "${var.name_prefix}-batch-operations"
  description        = "Assumed by S3 Batch Operations for ${local.function_name} jobs: read manifests, invoke the function, write reports."
  assume_role_policy = data.aws_iam_policy_document.batch_trust.json
}

resource "aws_iam_role_policy" "batch" {
  name   = "batch-operations"
  role   = aws_iam_role.batch.id
  policy = data.aws_iam_policy_document.batch.json
}
