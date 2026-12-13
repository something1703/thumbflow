# GET /v1/stats on the upload API's HTTP API (02-contracts §9). CloudFront strips /api, caches 2 s (Cache-Control).
# Created only when the caller passes enable_stats_route (http_api_id is built by modules/upload_api).

resource "aws_apigatewayv2_integration" "stats" {
  count = var.enable_stats_route ? 1 : 0

  api_id                 = var.http_api_id
  integration_type       = "AWS_PROXY"
  integration_method     = "POST"
  integration_uri        = aws_lambda_function.this["stats"].invoke_arn
  payload_format_version = "2.0"
}

resource "aws_apigatewayv2_route" "stats" {
  #checkov:skip=CKV_AWS_309: Public read-only aggregate counts (no per-image data), same exposure as the rest of the demo UI; edge caching and the stage throttle bound the load.
  count = var.enable_stats_route ? 1 : 0

  api_id             = var.http_api_id
  route_key          = "GET /v1/stats"
  authorization_type = "NONE"
  target             = "integrations/${aws_apigatewayv2_integration.stats[0].id}"
}

resource "aws_lambda_permission" "stats" {
  count = var.enable_stats_route ? 1 : 0

  statement_id  = "AllowHttpApiStats"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.this["stats"].function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "arn:${local.partition}:execute-api:${var.region}:${var.account_id}:${var.http_api_id}/*/GET/v1/stats"
}
