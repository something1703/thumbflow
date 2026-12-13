# GitHub Actions OIDC and the three CI roles (ADR-015, architecture §17).
# Resource patterns are predictable names, so bootstrap never depends on an env stack.

locals {
  oidc_host = "token.actions.githubusercontent.com"
  # Immutable subjects (repo:OWNER@ID/REPO@ID) when GitHub reports them for the repo, else the classic form.
  repo_sub = coalesce(var.github_oidc_sub_prefix, "repo:${var.github_repo}")
  arn      = "arn:${local.partition}"
  rg       = "${var.region}:${local.account_id}"

  # Per-environment name prefixes, e.g. uc15-dev, uc15-staging.
  prefixes = [for e in var.environments : "${var.project}-${e}"]

  ecr_repo_arns    = [for p in local.prefixes : "${local.arn}:ecr:${local.rg}:repository/${p}/*"]
  ecs_service_arns = [for p in local.prefixes : "${local.arn}:ecs:${local.rg}:service/${p}/${p}-*"]
  worker_role_arns = [for p in local.prefixes : "${local.arn}:iam::${local.account_id}:role/${p}-worker-*"]
  lambda_arns      = flatten([for p in local.prefixes : ["${local.arn}:lambda:${local.rg}:function:${p}-*"]])
  codedeploy_arns = flatten([for p in local.prefixes : [
    "${local.arn}:codedeploy:${local.rg}:application:${p}-*",
    "${local.arn}:codedeploy:${local.rg}:deploymentgroup:${p}-*/*",
  ]])
  site_bucket_arns      = [for p in local.prefixes : "${local.arn}:s3:::${p}-site-${local.account_id}"]
  originals_bucket_arns = [for p in local.prefixes : "${local.arn}:s3:::${p}-originals-${local.account_id}"]
  thumbs_bucket_arns    = [for p in local.prefixes : "${local.arn}:s3:::${p}-thumbnails-${local.account_id}"]
  images_table_arns     = [for p in local.prefixes : "${local.arn}:dynamodb:${local.rg}:table/${p}-images"]
}

# An account can hold only one provider per URL. If another project already created it, reference it
# read-only (var.existing_oidc_provider_arn) instead of managing it; our trust policies pin `sub` to this repo.
resource "aws_iam_openid_connect_provider" "github" {
  count = var.existing_oidc_provider_arn == null ? 1 : 0

  url            = "https://${local.oidc_host}"
  client_id_list = ["sts.amazonaws.com"]
}

locals {
  oidc_provider_arn = var.existing_oidc_provider_arn != null ? var.existing_oidc_provider_arn : aws_iam_openid_connect_provider.github[0].arn
}

# ---------------------------------------------------------------- trust policies

data "aws_iam_policy_document" "trust" {
  for_each = {
    # PRs plan both environments; infra.yml plans on main (push / dispatch) before the approved apply (ADR-033).
    plan   = ["${local.repo_sub}:pull_request", "${local.repo_sub}:ref:refs/heads/main"]
    deploy = ["${local.repo_sub}:ref:refs/heads/main"]
    apply  = [for e in var.environments : "${local.repo_sub}:environment:${e}"]
  }

  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [local.oidc_provider_arn]
    }

    condition {
      test     = "StringEquals"
      variable = "${local.oidc_host}:aud"
      values   = ["sts.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "${local.oidc_host}:sub"
      values   = each.value
    }
  }
}

# ---------------------------------------------------------------- shared: state access

data "aws_iam_policy_document" "state_access" {
  statement {
    sid       = "ListStateBucket"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.state.arn]
  }

  statement {
    sid       = "ReadWriteStateAndLockFiles"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = ["${aws_s3_bucket.state.arn}/${var.project}/*"]
  }

  # Plans read the alert-email SecureString through a data source.
  statement {
    sid       = "DecryptProjectParametersViaSsm"
    actions   = ["kms:Decrypt"]
    resources = ["*"] # key ARN is created per env stack; scoped by ViaService + parameter context below
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["ssm.${var.region}.amazonaws.com"]
    }
    condition {
      test     = "StringLike"
      variable = "kms:EncryptionContext:PARAMETER_ARN"
      values   = ["${local.arn}:ssm:${local.rg}:parameter/${var.project}/*"]
    }
  }
}

# ---------------------------------------------------------------- plan role (pull requests)

resource "aws_iam_role" "plan" {
  name                 = "${var.project}-gha-plan"
  description          = "GitHub Actions: terraform plan on pull requests (read-only)"
  assume_role_policy   = data.aws_iam_policy_document.trust["plan"].json
  max_session_duration = 3600
}

resource "aws_iam_role_policy_attachment" "plan_readonly" {
  role       = aws_iam_role.plan.name
  policy_arn = "${local.arn}:iam::aws:policy/ReadOnlyAccess"
}

resource "aws_iam_role_policy" "plan_state" {
  name   = "state-access"
  role   = aws_iam_role.plan.id
  policy = data.aws_iam_policy_document.state_access.json
}

# ---------------------------------------------------------------- deploy role (main branch)

data "aws_iam_policy_document" "deploy" {
  statement {
    sid       = "EcrLogin"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"] # API has no resource-level permissions
  }

  statement {
    sid = "EcrPushAndScan"
    actions = [
      "ecr:BatchCheckLayerAvailability", "ecr:BatchGetImage", "ecr:CompleteLayerUpload",
      "ecr:DescribeImages", "ecr:DescribeImageScanFindings", "ecr:GetDownloadUrlForLayer",
      "ecr:InitiateLayerUpload", "ecr:PutImage", "ecr:UploadLayerPart",
    ]
    resources = local.ecr_repo_arns
  }

  # Names-only view of each environment and the chaos switch (deploy guard); no state access (ADR-033).
  statement {
    sid     = "ReadCiViewAndChaosSwitch"
    actions = ["ssm:GetParameter"]
    resources = flatten([for e in var.environments : [
      "${local.arn}:ssm:${local.rg}:parameter/${var.project}/${e}/ci/outputs",
      "${local.arn}:ssm:${local.rg}:parameter/${var.project}/${e}/worker/CHAOS_HOOKS",
    ]])
  }

  statement {
    sid       = "EcsTaskDefinitions"
    actions   = ["ecs:RegisterTaskDefinition", "ecs:DescribeTaskDefinition", "ecs:TagResource"]
    resources = ["*"] # Register/Describe do not support resource-level permissions
  }

  statement {
    sid       = "EcsServices"
    actions   = ["ecs:UpdateService", "ecs:DescribeServices"]
    resources = local.ecs_service_arns
  }

  statement {
    sid       = "PassWorkerRolesToEcsOnly"
    actions   = ["iam:PassRole"]
    resources = local.worker_role_arns
    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["ecs-tasks.amazonaws.com"]
    }
  }

  statement {
    sid = "LambdaCodeAndVersions"
    actions = [
      "lambda:UpdateFunctionCode", "lambda:PublishVersion", "lambda:GetAlias",
      "lambda:GetFunction", "lambda:GetFunctionConfiguration",
    ]
    resources = local.lambda_arns
  }

  statement {
    sid = "CodeDeployCanary"
    actions = [
      "codedeploy:CreateDeployment", "codedeploy:GetDeployment", "codedeploy:GetApplicationRevision",
      "codedeploy:RegisterApplicationRevision", "codedeploy:GetDeploymentGroup",
    ]
    resources = local.codedeploy_arns
  }

  statement {
    sid       = "CodeDeployConfigs"
    actions   = ["codedeploy:GetDeploymentConfig"]
    resources = ["${local.arn}:codedeploy:${local.rg}:deploymentconfig:*"] # built-in configs are not project-named
  }

  statement {
    sid       = "SiteSync"
    actions   = ["s3:ListBucket", "s3:PutObject", "s3:DeleteObject", "s3:GetObject"]
    resources = flatten([local.site_bucket_arns, [for b in local.site_bucket_arns : "${b}/*"]])
  }

  statement {
    sid       = "CloudFrontInvalidateProjectDistributions"
    actions   = ["cloudfront:CreateInvalidation", "cloudfront:GetInvalidation"]
    resources = ["${local.arn}:cloudfront::${local.account_id}:distribution/*"] # IDs are random; scoped by tag
    condition {
      test     = "StringEquals"
      variable = "aws:ResourceTag/Project"
      values   = [var.project]
    }
  }

  # Post-deploy smoke test (tools/smoke.py): upload one image, read its ledger item and outputs.
  statement {
    sid       = "SmokeUpload"
    actions   = ["s3:PutObject"]
    resources = [for b in local.originals_bucket_arns : "${b}/uploads/*"]
  }

  statement {
    sid       = "SmokeReadOutputs"
    actions   = ["s3:GetObject", "s3:ListBucket"]
    resources = flatten([local.thumbs_bucket_arns, [for b in local.thumbs_bucket_arns : "${b}/t/*"]])
  }

  statement {
    sid       = "SmokeReadLedger"
    actions   = ["dynamodb:GetItem"]
    resources = local.images_table_arns
  }

  statement {
    sid       = "SmokeKmsViaS3AndDynamo"
    actions   = ["kms:GenerateDataKey", "kms:Decrypt"]
    resources = ["*"] # env CMKs are created later; restricted to use through S3/DynamoDB in this region
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["s3.${var.region}.amazonaws.com", "dynamodb.${var.region}.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "deploy" {
  name                 = "${var.project}-gha-deploy"
  description          = "GitHub Actions: push images, roll out task definitions, Lambda canaries, site"
  assume_role_policy   = data.aws_iam_policy_document.trust["deploy"].json
  max_session_duration = 3600
}

resource "aws_iam_role_policy" "deploy" {
  name   = "deploy"
  role   = aws_iam_role.deploy.id
  policy = data.aws_iam_policy_document.deploy.json
}

# ---------------------------------------------------------------- apply role (protected environments)
# Broad by necessity (Terraform creates most services), but: only from GitHub environments with a
# required reviewer, IAM limited to project-named roles/policies, home region only, and it can
# never modify the CI roles or delete the state bucket.

data "aws_iam_policy_document" "apply_iam" {
  #checkov:skip=CKV_AWS_109: Terraform must manage the project's own roles/policies; scoped to uc15-<env>-* names, bootstrap roles explicitly denied.
  #checkov:skip=CKV_AWS_356: Only IAM read lookups and the region-guard Deny use "*"; neither grants write access.
  statement {
    sid     = "ManageProjectRolesAndPolicies"
    actions = ["iam:*"]
    resources = flatten([for p in local.prefixes : [
      "${local.arn}:iam::${local.account_id}:role/${p}-*",
      "${local.arn}:iam::${local.account_id}:policy/${p}-*",
    ]])
  }

  statement {
    sid       = "IamReadOnly"
    actions   = ["iam:GetRole", "iam:GetPolicy", "iam:GetPolicyVersion", "iam:GetRolePolicy", "iam:ListRolePolicies", "iam:ListAttachedRolePolicies", "iam:ListInstanceProfilesForRole", "iam:GetOpenIDConnectProvider"]
    resources = ["*"] # read-only lookups Terraform does on AWS-managed policies and providers
  }

  statement {
    sid       = "ServiceLinkedRolesForProjectServices"
    actions   = ["iam:CreateServiceLinkedRole"]
    resources = ["${local.arn}:iam::${local.account_id}:role/aws-service-role/*"]
    condition {
      test     = "StringEquals"
      variable = "iam:AWSServiceName"
      values = [
        "ecs.amazonaws.com", "ecs.application-autoscaling.amazonaws.com",
        "malware-protection.guardduty.amazonaws.com", "fis.amazonaws.com",
      ]
    }
  }

  statement {
    sid    = "NeverTouchBootstrap"
    effect = "Deny"
    actions = [
      "iam:Delete*", "iam:Put*", "iam:Update*", "iam:Attach*", "iam:Detach*", "iam:Create*",
      "iam:Tag*", "iam:Untag*",
    ]
    resources = [
      "${local.arn}:iam::${local.account_id}:role/${var.project}-gha-*",
      local.oidc_provider_arn,
    ]
  }

  statement {
    sid       = "NeverDeleteState"
    effect    = "Deny"
    actions   = ["s3:DeleteBucket", "s3:PutBucketPolicy", "s3:DeleteBucketPolicy", "s3:PutBucketVersioning"]
    resources = [aws_s3_bucket.state.arn]
  }

  statement {
    sid         = "HomeRegionOnly"
    effect      = "Deny"
    not_actions = ["iam:*", "sts:*", "budgets:*", "cloudfront:*", "ce:*", "support:*", "organizations:Describe*", "s3:ListAllMyBuckets", "route53:*", "wafv2:*", "acm:*", "health:*"]
    resources   = ["*"]
    condition {
      test     = "StringNotEquals"
      variable = "aws:RequestedRegion"
      values   = [var.region]
    }
  }
}

resource "aws_iam_role" "apply" {
  name                 = "${var.project}-gha-apply"
  description          = "GitHub Actions: terraform apply from protected environments only"
  assume_role_policy   = data.aws_iam_policy_document.trust["apply"].json
  max_session_duration = 3600
}

resource "aws_iam_role_policy_attachment" "apply_poweruser" {
  role       = aws_iam_role.apply.name
  policy_arn = "${local.arn}:iam::aws:policy/PowerUserAccess"
}

resource "aws_iam_role_policy" "apply_iam" {
  name   = "project-iam-and-guards"
  role   = aws_iam_role.apply.id
  policy = data.aws_iam_policy_document.apply_iam.json
}

resource "aws_iam_role_policy" "apply_state" {
  name   = "state-access"
  role   = aws_iam_role.apply.id
  policy = data.aws_iam_policy_document.state_access.json
}
