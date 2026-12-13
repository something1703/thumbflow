# One role per function, least privilege. The Lambda code never needs more than: the connections table (and its key,
# only through DynamoDB), posting to connections of THIS API, reading the images stream, and for stats read-only
# queue attributes and service descriptions of the project's four queues and two services.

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

resource "aws_iam_role" "function" {
  # Static names only: the roles go into the project key policy, so they must not depend on anything that needs the
  # key (local.functions carries table names and other key-dependent values).
  for_each = local.function_names

  name               = "${each.value}-role"
  description        = "Execution role of ${each.value} (least privilege, architecture §14)."
  assume_role_policy = data.aws_iam_policy_document.trust.json
}

# Logs go to the pre-created group only (no logs:CreateLogGroup); X-Ray has no resource-level permissions.
data "aws_iam_policy_document" "base" {
  #checkov:skip=CKV_AWS_111: xray:PutTraceSegments and PutTelemetryRecords do not support resource-level permissions.
  #checkov:skip=CKV_AWS_356: Same: X-Ray write actions only accept "*".
  for_each = local.functions

  statement {
    sid       = "WriteOwnLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.function[each.key].arn}:*"]
  }
  statement {
    sid       = "XRayWrite"
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
    resources = ["*"]
  }
}

data "aws_iam_policy_document" "table_key" {
  statement {
    sid       = "ConnectionsAndImagesKeyViaDynamoDb"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey", "kms:DescribeKey"]
    resources = [var.kms_key_arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["dynamodb.${var.region}.amazonaws.com"]
    }
  }
}

data "aws_iam_policy_document" "ws_connect" {
  source_policy_documents = [data.aws_iam_policy_document.base["ws_connect"].json, data.aws_iam_policy_document.table_key.json]

  statement {
    sid       = "StoreConnection"
    actions   = ["dynamodb:PutItem"]
    resources = [aws_dynamodb_table.connections.arn]
  }
}

data "aws_iam_policy_document" "ws_disconnect" {
  source_policy_documents = [data.aws_iam_policy_document.base["ws_disconnect"].json, data.aws_iam_policy_document.table_key.json]

  statement {
    sid       = "ForgetConnection"
    actions   = ["dynamodb:DeleteItem"]
    resources = [aws_dynamodb_table.connections.arn]
  }
}

# Shared by the two functions that post to viewers.
data "aws_iam_policy_document" "fanout" {
  statement {
    sid       = "FindAndDropSubscribers"
    actions   = ["dynamodb:Query"]
    resources = ["${aws_dynamodb_table.connections.arn}/index/by_topic"]
  }
  statement {
    sid       = "DropGoneConnections"
    actions   = ["dynamodb:DeleteItem"]
    resources = [aws_dynamodb_table.connections.arn]
  }
  statement {
    sid       = "PostToConnectionsOfThisApi"
    actions   = ["execute-api:ManageConnections"]
    resources = ["${aws_apigatewayv2_api.ws.execution_arn}/${var.stage_name}/POST/@connections/*"]
  }
}

data "aws_iam_policy_document" "broadcast" {
  source_policy_documents = [
    data.aws_iam_policy_document.base["broadcast"].json,
    data.aws_iam_policy_document.table_key.json,
    data.aws_iam_policy_document.fanout.json,
  ]

  statement {
    sid       = "ReadImagesStream"
    actions   = ["dynamodb:DescribeStream", "dynamodb:GetRecords", "dynamodb:GetShardIterator", "dynamodb:ListStreams"]
    resources = [var.images_stream_arn]
  }
}

data "aws_iam_policy_document" "events_relay" {
  source_policy_documents = [
    data.aws_iam_policy_document.base["events_relay"].json,
    data.aws_iam_policy_document.table_key.json,
    data.aws_iam_policy_document.fanout.json,
  ]
}

data "aws_iam_policy_document" "stats" {
  source_policy_documents = [data.aws_iam_policy_document.base["stats"].json]

  statement {
    sid       = "ReadQueueDepths"
    actions   = ["sqs:GetQueueAttributes"]
    resources = [for q in var.queues : q.arn]
  }
  statement {
    sid       = "DescribeWorkerServices"
    actions   = ["ecs:DescribeServices"]
    resources = values(local.service_arns)
  }
}

locals {
  policies = {
    ws_connect    = data.aws_iam_policy_document.ws_connect.json
    ws_disconnect = data.aws_iam_policy_document.ws_disconnect.json
    broadcast     = data.aws_iam_policy_document.broadcast.json
    events_relay  = data.aws_iam_policy_document.events_relay.json
    stats         = data.aws_iam_policy_document.stats.json
  }
}

resource "aws_iam_role_policy" "function" {
  for_each = local.functions

  name   = "least-privilege"
  role   = aws_iam_role.function[each.key].id
  policy = local.policies[each.key]
}
