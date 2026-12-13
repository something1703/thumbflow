output "state_bucket" {
  description = "Remote-state bucket for every environment (backend.hcl `bucket`)."
  value       = aws_s3_bucket.state.bucket
}

output "region" {
  description = "Region of the state bucket and all project resources."
  value       = var.region
}

output "oidc_provider_arn" {
  description = "GitHub Actions OIDC identity provider."
  value       = aws_iam_openid_connect_provider.github.arn
}

output "plan_role_arn" {
  description = "Role for terraform plan on pull requests (repo variable PLAN_ROLE_ARN)."
  value       = aws_iam_role.plan.arn
}

output "deploy_role_arn" {
  description = "Role for image/task-definition/Lambda/site deploys from main (DEPLOY_ROLE_ARN)."
  value       = aws_iam_role.deploy.arn
}

output "apply_role_arn" {
  description = "Role for terraform apply from protected GitHub environments (APPLY_ROLE_ARN)."
  value       = aws_iam_role.apply.arn
}
