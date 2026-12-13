locals {
  lanes = toset(["live", "backfill"])
}

resource "aws_sqs_queue" "dlq" {
  for_each = local.lanes

  name                       = "${var.name_prefix}-${each.key}-dlq"
  message_retention_seconds  = var.dlq_retention_s
  visibility_timeout_seconds = 60
  receive_wait_time_seconds  = 20
  sqs_managed_sse_enabled    = true # SSE-SQS: works with S3 notifications, aws/sqs would not (ADR-024)
}

resource "aws_sqs_queue" "source" {
  for_each = local.lanes

  name                       = "${var.name_prefix}-${each.key}"
  message_retention_seconds  = var.source_retention_s
  visibility_timeout_seconds = var.visibility_timeout_s
  receive_wait_time_seconds  = 20
  sqs_managed_sse_enabled    = true

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.dlq[each.key].arn
    maxReceiveCount     = var.max_receive_count
  })

  lifecycle {
    precondition {
      condition     = var.dlq_retention_s > var.source_retention_s
      error_message = "DLQ retention must be longer than source retention (moved messages keep their original enqueue timestamp)."
    }
  }
}

resource "aws_sqs_queue_redrive_allow_policy" "dlq" {
  for_each = local.lanes

  queue_url = aws_sqs_queue.dlq[each.key].id
  redrive_allow_policy = jsonencode({
    redrivePermission = "byQueue"
    sourceQueueArns   = [aws_sqs_queue.source[each.key].arn]
  })
}

# Live queue: S3 may send only for our bucket in our account (confused-deputy guard).
data "aws_iam_policy_document" "live" {
  # Gate on: modules/malware_gate lets only its scan-result rule send (events.amazonaws.com + aws:SourceArn).
  # Merged as a JSON source document so callers can pass plain policy-JSON statement objects.
  source_policy_documents = length(var.extra_live_queue_policy_statements) > 0 ? [
    jsonencode({ Version = "2012-10-17", Statement = var.extra_live_queue_policy_statements })
  ] : []

  statement {
    sid       = "AllowOriginalsBucketNotifications"
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.source["live"].arn]

    principals {
      type        = "Service"
      identifiers = ["s3.amazonaws.com"]
    }

    condition {
      test     = "ArnEquals"
      variable = "aws:SourceArn"
      values   = [var.originals_bucket_arn]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [var.account_id]
    }
  }
}

resource "aws_sqs_queue_policy" "live" {
  queue_url = aws_sqs_queue.source["live"].id
  policy    = data.aws_iam_policy_document.live.json
}

# Authoritative for the whole bucket. Gate on: EventBridge only, no direct queue target (workers
# would otherwise race the malware scan). Gate off: the brief-literal S3 -> SQS path.
resource "aws_s3_bucket_notification" "originals" {
  bucket      = var.originals_bucket_id
  eventbridge = var.malware_gate

  dynamic "queue" {
    for_each = var.malware_gate ? [] : [1]
    content {
      id            = "uploads-to-live"
      queue_arn     = aws_sqs_queue.source["live"].arn
      events        = ["s3:ObjectCreated:*"]
      filter_prefix = "uploads/"
    }
  }

  depends_on = [aws_sqs_queue_policy.live]
}
