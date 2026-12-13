# HTTP API (architecture §11). Routes under /v1; CloudFront strips the /api prefix before forwarding (delivery module).
# Both integrations target the Lambda ALIAS ARN, never $LATEST (ADR-026), so CodeDeploy's weighted alias shifts
# real traffic between versions.
resource "aws_apigatewayv2_api" "this" {
  #checkov:skip=CKV_AWS_309: Unauthenticated by design: "users upload photos" has no accounts (CLAUDE.md §3); abuse is bounded by stage throttling, the size/type conditions in the signed POST policy, and the 24 h TTL on unclaimed ledger items.
  name          = "${var.name_prefix}-api"
  description   = "UC15 upload API (presigned POST + image status)"
  protocol_type = "HTTP"
}

resource "aws_apigatewayv2_integration" "lambda" {
  api_id                 = aws_apigatewayv2_api.this.id
  integration_type       = "AWS_PROXY"
  integration_method     = "POST"
  integration_uri        = aws_lambda_alias.live.invoke_arn
  payload_format_version = "2.0"
  timeout_milliseconds   = (var.timeout_s + 1) * 1000
}

resource "aws_apigatewayv2_route" "create_upload" {
  #checkov:skip=CKV_AWS_309: Unauthenticated by design, see the API resource.
  api_id             = aws_apigatewayv2_api.this.id
  route_key          = "POST /v1/uploads"
  target             = "integrations/${aws_apigatewayv2_integration.lambda.id}"
  authorization_type = "NONE"
}

resource "aws_apigatewayv2_route" "get_image" {
  #checkov:skip=CKV_AWS_309: Unauthenticated by design, see the API resource.
  api_id             = aws_apigatewayv2_api.this.id
  route_key          = "GET /v1/images/{id}"
  target             = "integrations/${aws_apigatewayv2_integration.lambda.id}"
  authorization_type = "NONE"
}

resource "aws_apigatewayv2_stage" "default" {
  api_id      = aws_apigatewayv2_api.this.id
  name        = "$default"
  auto_deploy = true
  description = "Default stage: throttled, JSON access logs"

  default_route_settings {
    throttling_burst_limit = var.throttling_burst_limit
    throttling_rate_limit  = var.throttling_rate_limit
  }

  access_log_settings {
    destination_arn = aws_cloudwatch_log_group.access.arn
    format = jsonencode({
      requestId               = "$context.requestId"
      requestTime             = "$context.requestTime"
      ip                      = "$context.identity.sourceIp"
      httpMethod              = "$context.httpMethod"
      routeKey                = "$context.routeKey"
      path                    = "$context.path"
      status                  = "$context.status"
      protocol                = "$context.protocol"
      responseLength          = "$context.responseLength"
      responseLatency         = "$context.responseLatency"
      integrationStatus       = "$context.integrationStatus"
      integrationLatency      = "$context.integrationLatency"
      integrationErrorMessage = "$context.integrationErrorMessage"
      userAgent               = "$context.identity.userAgent"
    })
  }
}

# API Gateway may invoke the alias only (qualifier), and only for the two routes.
resource "aws_lambda_permission" "api" {
  for_each = {
    create_upload = "POST/v1/uploads"
    get_image     = "GET/v1/images/*"
  }

  statement_id  = "AllowApiGateway-${each.key}"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.this.function_name
  qualifier     = aws_lambda_alias.live.name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.this.execution_arn}/*/${each.value}"
}
