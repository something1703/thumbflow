# Offline: mocked AWS provider. Proves the hardening checkov cannot see through for_each (Phase 1 task 1.11).
mock_provider "aws" {
  # Policy documents are rendered by the provider; give the mock valid JSON so policy resources accept it.
  mock_data "aws_iam_policy_document" {
    defaults = {
      json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}"
    }
  }
}

variables {
  name_prefix = "uc15-test"
  account_id  = "123456789012"
  kms_key_arn = "arn:aws:kms:ap-south-1:123456789012:key/00000000-0000-0000-0000-000000000000"
}

run "four_buckets_named_per_convention" {
  command = apply

  assert {
    condition     = toset(keys(aws_s3_bucket.this)) == toset(["originals", "thumbnails", "site", "runs"])
    error_message = "Expected exactly the four project buckets."
  }

  assert {
    condition     = aws_s3_bucket.this["originals"].bucket == "uc15-test-originals-123456789012"
    error_message = "Bucket names must be <prefix>-<purpose>-<account_id>."
  }
}

run "block_public_access_on_every_bucket" {
  command = apply

  assert {
    condition = length(aws_s3_bucket_public_access_block.this) == 4 && alltrue([
      for b in aws_s3_bucket_public_access_block.this :
      b.block_public_acls && b.block_public_policy && b.ignore_public_acls && b.restrict_public_buckets
    ])
    error_message = "All four BPA settings must be true on every bucket."
  }

  assert {
    condition     = alltrue([for o in aws_s3_bucket_ownership_controls.this : one(o.rule).object_ownership == "BucketOwnerEnforced"])
    error_message = "ACLs must be disabled (BucketOwnerEnforced) on every bucket."
  }
}

run "encryption_kms_on_originals_sse_s3_elsewhere" {
  command = apply

  assert {
    condition     = one(aws_s3_bucket_server_side_encryption_configuration.this["originals"].rule).apply_server_side_encryption_by_default[0].sse_algorithm == "aws:kms"
    error_message = "Originals must use SSE-KMS."
  }

  assert {
    condition     = one(aws_s3_bucket_server_side_encryption_configuration.this["originals"].rule).apply_server_side_encryption_by_default[0].kms_master_key_id == var.kms_key_arn
    error_message = "Originals must use the project CMK."
  }

  assert {
    condition     = one(aws_s3_bucket_server_side_encryption_configuration.this["originals"].rule).bucket_key_enabled
    error_message = "S3 Bucket Key must be on for originals (cuts KMS request cost)."
  }

  assert {
    condition = alltrue([
      for k in ["thumbnails", "site", "runs"] :
      one(aws_s3_bucket_server_side_encryption_configuration.this[k].rule).apply_server_side_encryption_by_default[0].sse_algorithm == "AES256"
    ])
    error_message = "CloudFront-served buckets use SSE-S3 (ADR-024)."
  }
}

run "versioning_and_lifecycle" {
  command = apply

  assert {
    condition     = keys(aws_s3_bucket_versioning.this) == ["originals"] && aws_s3_bucket_versioning.this["originals"].versioning_configuration[0].status == "Enabled"
    error_message = "Only originals is versioned, and it must be Enabled."
  }

  assert {
    condition     = length(aws_s3_bucket_lifecycle_configuration.others) == 3 && length(aws_s3_bucket_lifecycle_configuration.originals.rule) == 2
    error_message = "Every bucket needs a lifecycle configuration."
  }
}

run "tls_only_policy_on_every_bucket" {
  command = apply

  assert {
    condition = length(aws_s3_bucket_policy.this) == 4 && alltrue([
      for d in data.aws_iam_policy_document.bucket : anytrue([
        for s in d.statement : s.effect == "Deny" && anytrue([
          for c in s.condition : c.variable == "aws:SecureTransport" && contains(c.values, "false")
        ])
      ])
    ])
    error_message = "Every bucket policy must deny aws:SecureTransport = false."
  }
}

run "no_cloudfront_grant_by_default" {
  command = apply

  assert {
    condition = alltrue([
      for d in data.aws_iam_policy_document.bucket : alltrue([for s in d.statement : s.sid != "AllowCloudFrontOACRead"])
    ])
    error_message = "Without a distribution ARN no bucket may grant CloudFront access."
  }
}

run "cloudfront_oac_grant_scoped_to_served_paths" {
  command = apply

  variables {
    cloudfront_distribution_arn = "arn:aws:cloudfront::123456789012:distribution/EDFDVBD6EXAMPLE"
  }

  assert {
    condition     = alltrue([for s in data.aws_iam_policy_document.bucket["originals"].statement : s.sid != "AllowCloudFrontOACRead"])
    error_message = "Originals must never be readable by CloudFront."
  }

  assert {
    condition = alltrue([
      for k, path in { site = "*", thumbnails = "t/*", runs = "runs/*" } : anytrue([
        for s in data.aws_iam_policy_document.bucket[k].statement :
        s.sid == "AllowCloudFrontOACRead" && s.effect == "Allow"
        && length(s.actions) == 1 && contains(s.actions, "s3:GetObject")
        && length(s.resources) == 1 && contains(s.resources, "${aws_s3_bucket.this[k].arn}/${path}")
        && anytrue([for p in s.principals : p.type == "Service" && contains(p.identifiers, "cloudfront.amazonaws.com")])
        && anytrue([for c in s.condition : c.test == "StringEquals" && c.variable == "AWS:SourceArn" && length(c.values) == 1 && contains(c.values, "arn:aws:cloudfront::123456789012:distribution/EDFDVBD6EXAMPLE")])
      ])
    ])
    error_message = "site (*), thumbnails (t/*) and runs (runs/*) must allow s3:GetObject to cloudfront.amazonaws.com only from this distribution."
  }

  assert {
    condition = alltrue([
      for d in data.aws_iam_policy_document.bucket : anytrue([for s in d.statement : s.sid == "DenyInsecureTransport"])
    ])
    error_message = "The TLS-only statement must stay on every bucket when the CloudFront grant is added."
  }
}

run "rejects_non_distribution_arn" {
  command = plan

  variables {
    cloudfront_distribution_arn = "arn:aws:s3:::not-a-distribution"
  }

  expect_failures = [var.cloudfront_distribution_arn]
}
