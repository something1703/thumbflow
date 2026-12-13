# WebSocket API (architecture §14): `$connect?topic=firehose|image:<uuid>` and `$disconnect`. Clients only listen;
# the server posts through the management API, so no other route exists.

resource "aws_apigatewayv2_api" "ws" {
  name                       = "${var.name_prefix}-ws"
  description                = "Realtime pipeline events for the Thumbflow UI"
  protocol_type              = "WEBSOCKET"
  route_selection_expression = "$request.body.action"
}

resource "aws_cloudwatch_log_group" "ws_access" {
  #checkov:skip=CKV_AWS_338: 14-day retention is a deliberate cost choice for a dev/evaluation project (CLAUDE.md §6).
  name              = "${var.log_group_prefix}/ws-access"
  retention_in_days = var.log_retention_days
  kms_key_id        = var.kms_key_arn
}

resource "aws_apigatewayv2_integration" "ws" {
  for_each = {
    connect    = "ws_connect"
    disconnect = "ws_disconnect"
  }

  api_id           = aws_apigatewayv2_api.ws.id
  integration_type = "AWS_PROXY"
  integration_uri  = aws_lambda_function.this[each.value].invoke_arn
}

resource "aws_apigatewayv2_route" "connect" {
  #checkov:skip=CKV_AWS_309: Public read-only demo feed, no accounts (CLAUDE.md scope guard). The $connect Lambda validates the topic and the stage throttles connects.
  api_id             = aws_apigatewayv2_api.ws.id
  route_key          = "$connect"
  authorization_type = "NONE"
  target             = "integrations/${aws_apigatewayv2_integration.ws["connect"].id}"
}

resource "aws_apigatewayv2_route" "disconnect" {
  #checkov:skip=CKV_AWS_309: $disconnect is invoked by API Gateway itself; there is no caller to authorise.
  api_id             = aws_apigatewayv2_api.ws.id
  route_key          = "$disconnect"
  authorization_type = "NONE"
  target             = "integrations/${aws_apigatewayv2_integration.ws["disconnect"].id}"
}

resource "aws_apigatewayv2_stage" "ws" {
  #checkov:skip=CKV2_AWS_51: Client certificates are a REST API stage feature; WebSocket (apigatewayv2) stages have no client certificate setting. Connect traffic is public by design.
  #checkov:skip=CKV_AWS_76: WebSocket stage logging needs the region-wide API Gateway CloudWatch role (account setting shared with other workloads); off by default, the connect/disconnect/broadcast Lambdas log every connection event (ADR-036).
  api_id      = aws_apigatewayv2_api.ws.id
  name        = var.stage_name
  auto_deploy = true

  default_route_settings {
    throttling_rate_limit  = var.stage_rate_limit
    throttling_burst_limit = var.stage_burst_limit
  }

  dynamic "access_log_settings" {
    for_each = var.stage_access_logs ? [1] : []
    content {
      destination_arn = aws_cloudwatch_log_group.ws_access.arn
      format = jsonencode({
        requestId    = "$context.requestId"
        requestTime  = "$context.requestTime"
        eventType    = "$context.eventType"
        routeKey     = "$context.routeKey"
        status       = "$context.status"
        connectionId = "$context.connectionId"
        ip           = "$context.identity.sourceIp"
        error        = "$context.error.message"
      })
    }
  }

  # Routes first: a stage created before its routes would deploy an empty API.
  depends_on = [aws_apigatewayv2_route.connect, aws_apigatewayv2_route.disconnect]
}

resource "aws_lambda_permission" "ws" {
  for_each = {
    ws_connect    = "$connect"
    ws_disconnect = "$disconnect"
  }

  statement_id  = "AllowWebSocketApi${replace(title(replace(each.key, "_", " ")), " ", "")}"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.this[each.key].function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.ws.execution_arn}/*/${each.value}"
}
