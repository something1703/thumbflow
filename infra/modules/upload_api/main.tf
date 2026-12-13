# Upload API (architecture §11): Lambda behind an HTTP API, deployed as a canary through an alias and CodeDeploy
# (ADR-026). Terraform creates the function from the first package and then leaves code and versions to CI
# (deploy-lambdas.yml), exactly like the worker task definition (ADR-007).
locals {
  function_name    = "${var.name_prefix}-upload-api"
  alias_name       = "live"
  param_prefix     = "/${var.project}/${var.env}/api"
  function_logs    = "${var.log_group_prefix}/upload-api"
  access_logs      = "${var.log_group_prefix}/api-access"
  ssm_arn_prefix   = "arn:aws:ssm:${var.region}:${var.account_id}:parameter${local.param_prefix}"
  codedeploy_alarm = [aws_cloudwatch_metric_alarm.api_5xx_rate.alarm_name, aws_cloudwatch_metric_alarm.lambda_errors.alarm_name]
}

# ------------------------------------------------------------------ logs

resource "aws_cloudwatch_log_group" "function" {
  #checkov:skip=CKV_AWS_338: 14-day retention is a deliberate cost choice for a dev/evaluation project (CLAUDE.md §6).
  name              = local.function_logs
  retention_in_days = var.log_retention_days
  kms_key_id        = var.kms_key_arn
}

resource "aws_cloudwatch_log_group" "access" {
  #checkov:skip=CKV_AWS_338: 14-day retention is a deliberate cost choice for a dev/evaluation project (CLAUDE.md §6).
  name              = local.access_logs
  retention_in_days = var.log_retention_days
  kms_key_id        = var.kms_key_arn
}

# ------------------------------------------------------------------ role (least privilege)
# The role resource has no dependency on the KMS key or the table, so the stack can name it in the key policy
# (key_user_role_arns) without a cycle.

data "aws_iam_policy_document" "trust" {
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

resource "aws_iam_role" "lambda" {
  name               = "${local.function_name}-role"
  description        = "Runtime identity of ${local.function_name}: ledger writes and presigned POST signing only."
  assume_role_policy = data.aws_iam_policy_document.trust.json
}

data "aws_iam_policy_document" "lambda" {
  #checkov:skip=CKV_AWS_111: The only wildcard-resource statement is X-Ray (PutTraceSegments has no resource-level permissions).
  #checkov:skip=CKV_AWS_356: Same: X-Ray write actions only exist for "*".
  statement {
    sid       = "LedgerWriteAndRead"
    actions   = ["dynamodb:PutItem", "dynamodb:GetItem"]
    resources = [var.table_arn]
  }
  statement {
    sid       = "SignPresignedPostForUploadsPrefix"
    actions   = ["s3:PutObject"]
    resources = ["${var.originals_bucket_arn}/uploads/*"]
  }
  statement {
    sid       = "ProjectKeyViaS3AndDynamoDB"
    actions   = ["kms:GenerateDataKey", "kms:Decrypt"]
    resources = [var.kms_key_arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["s3.${var.region}.amazonaws.com", "dynamodb.${var.region}.amazonaws.com"]
    }
  }
  statement {
    sid       = "ReadApiSettings"
    actions   = ["ssm:GetParametersByPath", "ssm:GetParameters", "ssm:GetParameter"]
    resources = [local.ssm_arn_prefix, "${local.ssm_arn_prefix}/*"]
  }
  statement {
    sid       = "WriteOwnLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.function.arn}:*"]
  }
  statement {
    sid       = "XRayTracing"
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "lambda" {
  name   = "upload-api"
  role   = aws_iam_role.lambda.id
  policy = data.aws_iam_policy_document.lambda.json
}

# ------------------------------------------------------------------ function, version, alias

resource "aws_lambda_function" "this" {
  #checkov:skip=CKV_AWS_115: No reserved concurrency: new accounts have an unreserved pool of only ~10, and the HTTP API stage throttle already caps the rate.
  #checkov:skip=CKV_AWS_116: Synchronous API Lambda: failures are returned to the caller, a dead-letter queue applies to async invokes only.
  #checkov:skip=CKV_AWS_117: Needs no VPC resources: it only calls public AWS endpoints (S3 signing is local, DynamoDB, SSM); a VPC would need endpoints or NAT.
  #checkov:skip=CKV_AWS_173: Environment variables hold names and a path prefix only (no secrets); the project key policy does not allow lambda.amazonaws.com as a ViaService.
  #checkov:skip=CKV_AWS_272: Code signing is out of scope: the zip is built and published by this project's own pipeline over OIDC.
  function_name = local.function_name
  description   = "UC15 upload API: presigned POST uploads and image status (canary-deployed through alias ${local.alias_name})"
  role          = aws_iam_role.lambda.arn
  runtime       = "python3.12"
  architectures = ["arm64"]
  handler       = "upload_api.app.handler"
  memory_size   = var.memory_size
  timeout       = var.timeout_s
  publish       = true
  filename      = var.package_path

  environment {
    variables = {
      PARAM_PREFIX                 = local.param_prefix
      POWERTOOLS_SERVICE_NAME      = "upload-api"
      POWERTOOLS_METRICS_NAMESPACE = "UC15/Pipeline"
      POWERTOOLS_LOG_LEVEL         = var.lambda_log_level
    }
  }

  tracing_config {
    mode = "Active"
  }

  logging_config {
    log_format = "JSON"
    log_group  = aws_cloudwatch_log_group.function.name
  }

  depends_on = [aws_iam_role_policy.lambda]

  lifecycle {
    # CI owns the running code (deploy-lambdas.yml: update-function-code -> publish-version -> CodeDeploy).
    ignore_changes = [filename, source_code_hash]
  }
}

# The alias is what the API integration targets, never $LATEST. CodeDeploy moves it between versions, so Terraform
# only sets the initial version.
resource "aws_lambda_alias" "live" {
  name             = local.alias_name
  description      = "Live traffic. Owned by CodeDeploy after the first apply."
  function_name    = aws_lambda_function.this.function_name
  function_version = aws_lambda_function.this.version

  lifecycle {
    ignore_changes = [function_version, routing_config]
  }
}

# ------------------------------------------------------------------ settings (contracts §13)

resource "aws_ssm_parameter" "api" {
  #checkov:skip=CKV2_AWS_34: Non-secret configuration by design (ADR-025); the one sensitive value is a SecureString.
  for_each = {
    ORIGINALS_BUCKET = var.originals_bucket_name
    TABLE_NAME       = var.table_name
    MAX_BYTES        = tostring(var.max_bytes)
    ALLOWED_TYPES    = join(",", var.allowed_content_types)
    CDN_BASE         = var.cdn_base
    POST_EXPIRY_S    = tostring(var.post_expiry_s)
  }

  name  = "${local.param_prefix}/${each.key}"
  type  = "String"
  value = each.value
  tier  = "Standard"
}
