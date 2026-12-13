# Plan-only tests with a mocked provider: the canary wiring (alias integration, CodeDeploy config, rollback alarms),
# least-privilege role statements and the 14-day log retention.
mock_provider "aws" {
  mock_data "aws_iam_policy_document" {
    defaults = { json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}" }
  }
  mock_resource "aws_lambda_function" {
    override_during = plan
    defaults = {
      arn     = "arn:aws:lambda:ap-south-1:123456789012:function:uc15-test-upload-api"
      version = "1"
    }
  }
  mock_resource "aws_lambda_alias" {
    override_during = plan
    defaults = {
      arn        = "arn:aws:lambda:ap-south-1:123456789012:function:uc15-test-upload-api:live"
      invoke_arn = "arn:aws:apigateway:ap-south-1:lambda:path/2015-03-31/functions/arn:aws:lambda:ap-south-1:123456789012:function:uc15-test-upload-api:live/invocations"
    }
  }
  mock_resource "aws_apigatewayv2_api" {
    override_during = plan
    defaults = {
      id            = "abc123"
      api_endpoint  = "https://abc123.execute-api.ap-south-1.amazonaws.com"
      execution_arn = "arn:aws:execute-api:ap-south-1:123456789012:abc123"
    }
  }
  mock_resource "aws_cloudwatch_log_group" {
    override_during = plan
    defaults        = { arn = "arn:aws:logs:ap-south-1:123456789012:log-group:/uc15/test/mock" }
  }
}

variables {
  name_prefix           = "uc15-test"
  env                   = "test"
  region                = "ap-south-1"
  account_id            = "123456789012"
  originals_bucket_name = "uc15-test-originals-123456789012"
  originals_bucket_arn  = "arn:aws:s3:::uc15-test-originals-123456789012"
  table_name            = "uc15-test-images"
  table_arn             = "arn:aws:dynamodb:ap-south-1:123456789012:table/uc15-test-images"
  kms_key_arn           = "arn:aws:kms:ap-south-1:123456789012:key/00000000-0000-0000-0000-000000000000"
  alarm_topic_arn       = "arn:aws:sns:ap-south-1:123456789012:uc15-test-alerts"
  package_path          = "../../../services/upload_api/dist/upload-api.zip"
  log_group_prefix      = "/uc15/test"
}

run "api_integrates_with_the_alias_never_latest" {
  command = plan

  assert {
    condition     = aws_lambda_alias.live.name == "live" && aws_lambda_alias.live.function_version != "$LATEST"
    error_message = "alias live must point at a published version, not $LATEST"
  }
  assert {
    condition     = endswith(aws_apigatewayv2_integration.lambda.integration_uri, ":live/invocations") && !strcontains(aws_apigatewayv2_integration.lambda.integration_uri, "LATEST")
    error_message = "the HTTP API integration must target the live alias ARN"
  }
  assert {
    condition     = aws_apigatewayv2_integration.lambda.integration_type == "AWS_PROXY" && aws_apigatewayv2_integration.lambda.payload_format_version == "2.0"
    error_message = "AWS_PROXY with payload format 2.0"
  }
  assert {
    condition     = aws_apigatewayv2_route.create_upload.route_key == "POST /v1/uploads" && aws_apigatewayv2_route.get_image.route_key == "GET /v1/images/{id}"
    error_message = "routes: POST /v1/uploads and GET /v1/images/{id}"
  }
  assert {
    condition     = alltrue([for p in aws_lambda_permission.api : p.qualifier == "live"])
    error_message = "API Gateway may invoke the alias only (qualifier=live)"
  }
}

run "stage_is_throttled_and_logged_as_json" {
  command = plan

  assert {
    condition     = aws_apigatewayv2_stage.default.name == "$default" && aws_apigatewayv2_stage.default.auto_deploy
    error_message = "default stage with auto-deploy"
  }
  assert {
    condition     = aws_apigatewayv2_stage.default.default_route_settings[0].throttling_burst_limit == 50 && aws_apigatewayv2_stage.default.default_route_settings[0].throttling_rate_limit == 25
    error_message = "throttling burst 50 / rate 25 (architecture §11)"
  }
  assert {
    condition     = can(jsondecode(aws_apigatewayv2_stage.default.access_log_settings[0].format).requestId)
    error_message = "access logs must be JSON"
  }
}

run "canary_deployment_group_matches_adr_026" {
  command = plan

  assert {
    condition     = aws_codedeploy_app.this.compute_platform == "Lambda" && aws_codedeploy_app.this.name == "uc15-test-api"
    error_message = "CodeDeploy application uc15-<env>-api on the Lambda platform"
  }
  assert {
    condition     = aws_codedeploy_deployment_group.this.deployment_config_name == "CodeDeployDefault.LambdaCanary10Percent5Minutes"
    error_message = "canary 10 % for 5 minutes"
  }
  assert {
    condition     = aws_codedeploy_deployment_group.this.deployment_style[0].deployment_type == "BLUE_GREEN" && aws_codedeploy_deployment_group.this.deployment_style[0].deployment_option == "WITH_TRAFFIC_CONTROL"
    error_message = "Lambda deployment groups use BLUE_GREEN with traffic control"
  }
}

run "rollback_is_alarm_driven" {
  command = plan

  assert {
    condition     = aws_codedeploy_deployment_group.this.auto_rollback_configuration[0].enabled && toset(aws_codedeploy_deployment_group.this.auto_rollback_configuration[0].events) == toset(["DEPLOYMENT_FAILURE", "DEPLOYMENT_STOP_ON_ALARM"])
    error_message = "auto rollback on DEPLOYMENT_FAILURE and DEPLOYMENT_STOP_ON_ALARM"
  }
  assert {
    condition     = aws_codedeploy_deployment_group.this.alarm_configuration[0].enabled && toset(aws_codedeploy_deployment_group.this.alarm_configuration[0].alarms) == toset(["uc15-test-api-5xx-rate", "uc15-test-api-lambda-errors"])
    error_message = "the deployment group must watch api-5xx-rate and api-lambda-errors"
  }
}

run "alarms_are_scoped_and_quiet_when_idle" {
  command = plan

  assert {
    condition     = aws_cloudwatch_metric_alarm.lambda_errors.dimensions["Resource"] == "uc15-test-upload-api:live" && aws_cloudwatch_metric_alarm.lambda_errors.metric_name == "Errors"
    error_message = "api-lambda-errors must be scoped to the alias (Resource = function:live)"
  }
  assert {
    condition     = aws_cloudwatch_metric_alarm.lambda_errors.threshold == 0 && aws_cloudwatch_metric_alarm.lambda_errors.evaluation_periods == 2 && aws_cloudwatch_metric_alarm.lambda_errors.datapoints_to_alarm == 2 && aws_cloudwatch_metric_alarm.lambda_errors.treat_missing_data == "notBreaching"
    error_message = "api-lambda-errors: Errors > 0 for 2 of 2 minutes, missing data notBreaching"
  }
  assert {
    condition     = aws_cloudwatch_metric_alarm.api_5xx_rate.threshold == 2 && aws_cloudwatch_metric_alarm.api_5xx_rate.evaluation_periods == 1 && aws_cloudwatch_metric_alarm.api_5xx_rate.treat_missing_data == "notBreaching"
    error_message = "api-5xx-rate: > 2 % over 1 minute, missing data notBreaching"
  }
  assert {
    condition     = contains([for q in aws_cloudwatch_metric_alarm.api_5xx_rate.metric_query : q.metric[0].metric_name if length(q.metric) > 0], "5xx") && contains([for q in aws_cloudwatch_metric_alarm.api_5xx_rate.metric_query : q.metric[0].metric_name if length(q.metric) > 0], "Count")
    error_message = "api-5xx-rate is 5xx / Count of the API"
  }
  assert {
    condition     = alltrue([for a in [aws_cloudwatch_metric_alarm.api_5xx_rate, aws_cloudwatch_metric_alarm.lambda_errors] : contains(a.alarm_actions, var.alarm_topic_arn) && contains(a.ok_actions, var.alarm_topic_arn)])
    error_message = "both alarms notify the alarm topic on ALARM and OK"
  }
}

run "function_is_arm64_python_with_code_owned_by_ci" {
  command = plan

  assert {
    condition     = aws_lambda_function.this.runtime == "python3.12" && contains(aws_lambda_function.this.architectures, "arm64") && aws_lambda_function.this.handler == "upload_api.app.handler"
    error_message = "python3.12 on arm64, handler upload_api.app.handler"
  }
  assert {
    condition     = aws_lambda_function.this.publish && aws_lambda_function.this.memory_size == 256 && aws_lambda_function.this.timeout == 10 && aws_lambda_function.this.tracing_config[0].mode == "Active"
    error_message = "published first version, 256 MB, 10 s, X-Ray active"
  }
  assert {
    condition     = aws_lambda_function.this.environment[0].variables["PARAM_PREFIX"] == "/uc15/test/api" && !contains(keys(aws_lambda_function.this.environment[0].variables), "FAULT_MODE")
    error_message = "settings come from Parameter Store (/uc15/<env>/api); FAULT_MODE is a build flag, never an environment variable"
  }
}

run "settings_are_written_to_parameter_store" {
  command = plan

  assert {
    condition     = toset(keys(aws_ssm_parameter.api)) == toset(["ORIGINALS_BUCKET", "TABLE_NAME", "MAX_BYTES", "ALLOWED_TYPES", "CDN_BASE", "POST_EXPIRY_S"])
    error_message = "contracts §13: ORIGINALS_BUCKET, TABLE_NAME, MAX_BYTES, ALLOWED_TYPES, CDN_BASE, POST_EXPIRY_S"
  }
  assert {
    condition     = aws_ssm_parameter.api["MAX_BYTES"].value == "15728640" && aws_ssm_parameter.api["POST_EXPIRY_S"].value == "300" && aws_ssm_parameter.api["ALLOWED_TYPES"].value == "image/jpeg,image/png,image/webp" && aws_ssm_parameter.api["CDN_BASE"].value == "/"
    error_message = "default values: 15 MiB, 300 s, jpeg/png/webp, same-origin CDN"
  }
  assert {
    condition     = alltrue([for p in aws_ssm_parameter.api : startswith(p.name, "/uc15/test/api/") && p.type == "String"])
    error_message = "parameters live under /uc15/<env>/api/ as plain Strings"
  }
}

run "logs_keep_14_days_and_use_the_project_key" {
  command = plan

  assert {
    condition     = aws_cloudwatch_log_group.function.retention_in_days == 14 && aws_cloudwatch_log_group.access.retention_in_days == 14
    error_message = "CloudWatch log retention must be 14 days"
  }
  assert {
    condition     = aws_cloudwatch_log_group.function.kms_key_id == var.kms_key_arn && aws_cloudwatch_log_group.access.kms_key_id == var.kms_key_arn
    error_message = "log groups are encrypted with the project key"
  }
  assert {
    condition     = startswith(aws_cloudwatch_log_group.function.name, "/uc15/test/") && startswith(aws_cloudwatch_log_group.access.name, "/uc15/test/")
    error_message = "log groups sit under the prefix the key policy allows"
  }
}

run "role_is_least_privilege" {
  command = plan

  assert {
    condition     = toset([for s in data.aws_iam_policy_document.lambda.statement : s.sid]) == toset(["LedgerWriteAndRead", "SignPresignedPostForUploadsPrefix", "ProjectKeyViaS3AndDynamoDB", "ReadApiSettings", "WriteOwnLogs", "XRayTracing"])
    error_message = "unexpected statements in the Lambda role policy"
  }
  assert {
    condition     = toset([for s in data.aws_iam_policy_document.lambda.statement : s.resources if s.sid == "SignPresignedPostForUploadsPrefix"][0]) == toset(["arn:aws:s3:::uc15-test-originals-123456789012/uploads/*"])
    error_message = "s3:PutObject only under uploads/*"
  }
  assert {
    condition     = toset([for s in data.aws_iam_policy_document.lambda.statement : s.actions if s.sid == "LedgerWriteAndRead"][0]) == toset(["dynamodb:PutItem", "dynamodb:GetItem"])
    error_message = "ledger: PutItem and GetItem only (no Scan, no UpdateItem, no Delete)"
  }
  assert {
    condition     = toset([for s in data.aws_iam_policy_document.lambda.statement : [for c in s.condition : c.values][0] if s.sid == "ProjectKeyViaS3AndDynamoDB"][0]) == toset(["s3.ap-south-1.amazonaws.com", "dynamodb.ap-south-1.amazonaws.com"])
    error_message = "the project key is usable only via S3 and DynamoDB"
  }
  assert {
    condition     = toset([for s in data.aws_iam_policy_document.lambda.statement : s.resources if s.sid == "ReadApiSettings"][0]) == toset(["arn:aws:ssm:ap-south-1:123456789012:parameter/uc15/test/api", "arn:aws:ssm:ap-south-1:123456789012:parameter/uc15/test/api/*"])
    error_message = "Parameter Store reads limited to /uc15/<env>/api"
  }
}

run "invalid_inputs_are_rejected" {
  command = plan

  variables {
    log_retention_days = 13
  }

  expect_failures = [var.log_retention_days]
}

run "svg_cannot_be_allowed" {
  command = plan

  variables {
    allowed_content_types = ["image/jpeg", "image/svg+xml"]
  }

  expect_failures = [var.allowed_content_types]
}
