# Offline: mocked AWS provider. Redrive wiring, retention guard, notification routing (task 1.11).
mock_provider "aws" {
  # Policy documents are rendered by the provider; give the mock valid JSON so policy resources accept it.
  mock_data "aws_iam_policy_document" {
    defaults = {
      json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}"
    }
  }
}

variables {
  name_prefix          = "uc15-test"
  account_id           = "123456789012"
  originals_bucket_id  = "uc15-test-originals-123456789012"
  originals_bucket_arn = "arn:aws:s3:::uc15-test-originals-123456789012"
}

run "queues_and_redrive" {
  command = apply

  assert {
    condition     = toset(keys(aws_sqs_queue.source)) == toset(["live", "backfill"]) && toset(keys(aws_sqs_queue.dlq)) == toset(["live", "backfill"])
    error_message = "Each lane needs a source queue and a DLQ."
  }

  assert {
    condition = alltrue([
      for k, q in aws_sqs_queue.source :
      jsondecode(q.redrive_policy).maxReceiveCount == 3 && jsondecode(q.redrive_policy).deadLetterTargetArn == aws_sqs_queue.dlq[k].arn
    ])
    error_message = "Each source queue must redrive to its own DLQ after 3 receives."
  }

  assert {
    condition     = aws_sqs_queue.source["live"].message_retention_seconds == 345600 && aws_sqs_queue.dlq["live"].message_retention_seconds == 1209600
    error_message = "Retention must be 4 days (source) and 14 days (DLQ)."
  }

  assert {
    condition     = aws_sqs_queue.source["live"].visibility_timeout_seconds == 120 && aws_sqs_queue.source["live"].receive_wait_time_seconds == 20
    error_message = "Live queue: visibility 120 s, long polling 20 s."
  }

  assert {
    condition     = alltrue([for q in concat(values(aws_sqs_queue.source), values(aws_sqs_queue.dlq)) : q.sqs_managed_sse_enabled])
    error_message = "All queues use SSE-SQS."
  }

  assert {
    condition = alltrue([
      for k, p in aws_sqs_queue_redrive_allow_policy.dlq :
      jsondecode(p.redrive_allow_policy).sourceQueueArns == [aws_sqs_queue.source[k].arn]
    ])
    error_message = "Each DLQ only accepts redrives from its own source queue."
  }
}

run "gate_off_s3_notifies_live_queue_for_uploads_only" {
  command = apply

  assert {
    condition     = aws_s3_bucket_notification.originals.eventbridge == false && length(aws_s3_bucket_notification.originals.queue) == 1
    error_message = "Gate off: exactly one direct queue notification, no EventBridge."
  }

  assert {
    condition = (
      aws_s3_bucket_notification.originals.queue[0].filter_prefix == "uploads/" &&
      aws_s3_bucket_notification.originals.queue[0].queue_arn == aws_sqs_queue.source["live"].arn &&
      contains(aws_s3_bucket_notification.originals.queue[0].events, "s3:ObjectCreated:*")
    )
    error_message = "Notification must send ObjectCreated under uploads/ to the live queue."
  }
}

run "queue_policy_is_confused_deputy_safe" {
  command = apply

  assert {
    condition = alltrue([
      for v in ["aws:SourceArn", "aws:SourceAccount"] :
      anytrue([for c in data.aws_iam_policy_document.live.statement[0].condition : c.variable == v])
    ])
    error_message = "S3 may only send with aws:SourceArn and aws:SourceAccount conditions."
  }
}

run "gate_on_routes_through_eventbridge" {
  command = apply

  variables {
    malware_gate = true
  }

  assert {
    condition     = aws_s3_bucket_notification.originals.eventbridge && length(aws_s3_bucket_notification.originals.queue) == 0
    error_message = "Gate on: EventBridge only, no direct queue target (workers must not race the scan)."
  }

  assert {
    condition     = length(data.aws_iam_policy_document.live.source_policy_documents) == 0
    error_message = "No extra statements passed: the queue policy stays S3-only."
  }
}

run "gate_off_is_brief_literal_s3_to_sqs" {
  command = apply

  variables {
    malware_gate = false
  }

  assert {
    condition     = aws_s3_bucket_notification.originals.eventbridge == false && aws_s3_bucket_notification.originals.queue[0].id == "uploads-to-live"
    error_message = "Gate off: brief-literal S3 -> SQS, no EventBridge."
  }
}

run "extra_statements_are_merged_into_the_live_queue_policy" {
  command = apply

  variables {
    malware_gate = true
    extra_live_queue_policy_statements = [
      {
        Sid       = "AllowGuardDutyScanResultRule"
        Effect    = "Allow"
        Principal = { Service = "events.amazonaws.com" }
        Action    = "sqs:SendMessage"
        Resource  = "arn:aws:sqs:ap-south-1:123456789012:uc15-test-live"
        Condition = { ArnEquals = { "aws:SourceArn" = "arn:aws:events:ap-south-1:123456789012:rule/uc15-test-malware-scan-result" } }
      }
    ]
  }

  assert {
    condition     = length(data.aws_iam_policy_document.live.source_policy_documents) == 1
    error_message = "The extra statements must reach the policy document as one source document."
  }

  assert {
    condition = (
      jsondecode(data.aws_iam_policy_document.live.source_policy_documents[0]).Statement[0].Principal.Service == "events.amazonaws.com" &&
      jsondecode(data.aws_iam_policy_document.live.source_policy_documents[0]).Statement[0].Condition.ArnEquals["aws:SourceArn"] == "arn:aws:events:ap-south-1:123456789012:rule/uc15-test-malware-scan-result"
    )
    error_message = "events.amazonaws.com may send only with aws:SourceArn = the scan-result rule."
  }

  assert {
    condition     = length(data.aws_iam_policy_document.live.statement) == 1 && data.aws_iam_policy_document.live.statement[0].sid == "AllowOriginalsBucketNotifications"
    error_message = "The S3 statement must remain, with its own confused-deputy conditions."
  }

  assert {
    condition     = aws_s3_bucket_notification.originals.eventbridge && length(aws_s3_bucket_notification.originals.queue) == 0
    error_message = "Gate on stays EventBridge-only regardless of queue policy extras."
  }
}

run "extra_statements_must_be_policy_statements" {
  command = plan

  variables {
    extra_live_queue_policy_statements = [{ Effect = "Allow" }]
  }

  expect_failures = [var.extra_live_queue_policy_statements]
}

run "dlq_retention_must_exceed_source" {
  command = plan

  variables {
    dlq_retention_s = 345600
  }

  expect_failures = [aws_sqs_queue.source]
}
