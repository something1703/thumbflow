locals {
  buckets = {
    originals  = { kms = true, versioned = true }
    thumbnails = { kms = false, versioned = false }
    site       = { kms = false, versioned = false }
    runs       = { kms = false, versioned = false }
  }

  # Object-key patterns CloudFront may read per bucket (02-contracts §2; behaviours in architecture §12).
  cloudfront_read_paths = {
    site       = "*"
    thumbnails = "t/*"
    runs       = "runs/*"
  }
}

resource "aws_s3_bucket" "this" {
  #checkov:skip=CKV_AWS_18: Server access logging would need another bucket; CloudTrail covers management events. Production follow-up.
  #checkov:skip=CKV_AWS_144: Single region by design (ADR-022, 07-well-architected trade-offs).
  #checkov:skip=CKV_AWS_145: Only originals hold personal data and use the CMK; others are CloudFront-served or derived (ADR-024).
  #checkov:skip=CKV_AWS_21: Versioning only on originals (feeds idempotency); thumbnails are deterministic and regenerable.
  #checkov:skip=CKV2_AWS_6: BPA is applied to every bucket by the for_each sibling below; asserted in tests/storage.tftest.hcl.
  #checkov:skip=CKV2_AWS_61: Lifecycle rules exist for every bucket (originals + others resources); asserted in tests.
  #checkov:skip=CKV_AWS_19: Default encryption is set for every bucket by the for_each sibling (SSE-KMS or SSE-S3); asserted in tests.
  #checkov:skip=CKV2_AWS_62: Only originals needs notifications; configured in the messaging module (authoritative resource).
  for_each = local.buckets

  bucket        = "${var.name_prefix}-${each.key}-${var.account_id}"
  force_destroy = var.force_destroy
}

resource "aws_s3_bucket_public_access_block" "this" {
  for_each = aws_s3_bucket.this

  bucket                  = each.value.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "this" {
  for_each = aws_s3_bucket.this

  bucket = each.value.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "this" {
  for_each = local.buckets

  bucket = aws_s3_bucket.this[each.key].id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = each.value.kms ? "aws:kms" : "AES256"
      kms_master_key_id = each.value.kms ? var.kms_key_arn : null
    }
    bucket_key_enabled = each.value.kms
  }
}

resource "aws_s3_bucket_versioning" "this" {
  for_each = { for k, v in local.buckets : k => v if v.versioned }

  bucket = aws_s3_bucket.this[each.key].id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "originals" {
  bucket     = aws_s3_bucket.this["originals"].id
  depends_on = [aws_s3_bucket_versioning.this]

  rule {
    id     = "noncurrent-and-multipart"
    status = "Enabled"
    filter {}
    noncurrent_version_expiration {
      noncurrent_days = 7
    }
    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }

  rule {
    id     = "uploads-to-intelligent-tiering"
    status = "Enabled"
    filter {
      prefix = "uploads/"
    }
    transition {
      days          = 30
      storage_class = "INTELLIGENT_TIERING"
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "others" {
  for_each = { for k, v in local.buckets : k => v if k != "originals" }

  bucket = aws_s3_bucket.this[each.key].id
  rule {
    id     = "abort-multipart"
    status = "Enabled"
    filter {}
    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }
}

data "aws_iam_policy_document" "bucket" {
  for_each = aws_s3_bucket.this

  source_policy_documents = compact([lookup(var.additional_policy_json, each.key, "")])

  # CloudFront OAC read (architecture §12): only the paths the distribution serves, only from that distribution.
  dynamic "statement" {
    for_each = var.cloudfront_distribution_arn != null && contains(keys(local.cloudfront_read_paths), each.key) ? [local.cloudfront_read_paths[each.key]] : []
    content {
      sid       = "AllowCloudFrontOACRead"
      effect    = "Allow"
      actions   = ["s3:GetObject"]
      resources = ["${each.value.arn}/${statement.value}"]

      principals {
        type        = "Service"
        identifiers = ["cloudfront.amazonaws.com"]
      }

      condition {
        test     = "StringEquals"
        variable = "AWS:SourceArn"
        values   = [var.cloudfront_distribution_arn]
      }
    }
  }

  statement {
    sid       = "DenyInsecureTransport"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [each.value.arn, "${each.value.arn}/*"]

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_s3_bucket_policy" "this" {
  for_each = aws_s3_bucket.this

  bucket     = each.value.id
  policy     = data.aws_iam_policy_document.bucket[each.key].json
  depends_on = [aws_s3_bucket_public_access_block.this]
}

# config.json moved to the delivery module (Phase 4, 02-contracts §12). Forget the Phase 1 placeholder without
# deleting the object: the delivery module overwrites the same key in the same apply.
removed {
  from = aws_s3_object.site_config

  lifecycle {
    destroy = false
  }
}
