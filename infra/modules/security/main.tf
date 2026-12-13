locals {
  param_prefix = "/${var.project}/${var.env}"
  via_services = [for s in ["s3", "dynamodb", "ssm", "sns", "sqs"] : "${s}.${var.region}.amazonaws.com"]
}

data "aws_partition" "current" {}

# ------------------------------------------------------------------ KMS CMK (ADR-024)

data "aws_iam_policy_document" "key" {
  #checkov:skip=CKV_AWS_109: Key policies must name the key itself as "*"; access is delegated to IAM via the account root.
  #checkov:skip=CKV_AWS_111: Same: in a key policy "*" means this key only.
  #checkov:skip=CKV_AWS_356: Same: in a key policy "*" means this key only.
  statement {
    sid       = "AccountAdminViaIam"
    actions   = ["kms:*"]
    resources = ["*"]
    principals {
      type        = "AWS"
      identifiers = ["arn:${data.aws_partition.current.partition}:iam::${var.account_id}:root"]
    }
  }

  dynamic "statement" {
    for_each = length(var.key_user_role_arns) > 0 ? [1] : []
    content {
      sid       = "ProjectRolesViaServicesOnly"
      actions   = ["kms:Decrypt", "kms:GenerateDataKey*", "kms:DescribeKey"]
      resources = ["*"]
      principals {
        type        = "AWS"
        identifiers = var.key_user_role_arns
      }
      condition {
        test     = "StringEquals"
        variable = "kms:ViaService"
        values   = local.via_services
      }
    }
  }

  statement {
    sid       = "CloudWatchLogsForProjectLogGroups"
    actions   = ["kms:Encrypt*", "kms:Decrypt*", "kms:ReEncrypt*", "kms:GenerateDataKey*", "kms:Describe*"]
    resources = ["*"]
    principals {
      type        = "Service"
      identifiers = ["logs.${var.region}.amazonaws.com"]
    }
    condition {
      test     = "ArnLike"
      variable = "kms:EncryptionContext:aws:logs:arn"
      values   = ["arn:${data.aws_partition.current.partition}:logs:${var.region}:${var.account_id}:log-group:/${var.project}/${var.env}/*"]
    }
  }

  # Encrypted SNS alerts topic: the publishers need to use the key.
  statement {
    sid       = "AlarmPublishersForEncryptedTopic"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey*"]
    resources = ["*"]
    principals {
      type        = "Service"
      identifiers = ["cloudwatch.amazonaws.com", "budgets.amazonaws.com", "events.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [var.account_id]
    }
  }
}

resource "aws_kms_key" "data" {
  description             = "${var.name_prefix} data key: originals bucket, images table, SecureString parameters, logs, alerts"
  enable_key_rotation     = true
  deletion_window_in_days = var.key_deletion_window_days
  policy                  = data.aws_iam_policy_document.key.json
}

resource "aws_kms_alias" "data" {
  name          = "alias/${var.name_prefix}-data"
  target_key_id = aws_kms_key.data.key_id
}

# ------------------------------------------------------------------ Parameter Store (ADR-025)

resource "aws_ssm_parameter" "config" {
  #checkov:skip=CKV2_AWS_34: Non-secret configuration by design (ADR-025); the one sensitive value is a SecureString.
  for_each = var.parameters

  name  = "${local.param_prefix}/${each.key}"
  type  = "String"
  value = each.value
  tier  = "Standard"
}

# Created once by the human with the CLI; Terraform only reads it so the address never enters Git or tfvars.
data "aws_ssm_parameter" "alert_email" {
  name            = var.alert_email_parameter
  with_decryption = true
}
