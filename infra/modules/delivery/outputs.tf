output "distribution_id" {
  description = "CloudFront distribution ID (invalidations from web.yml)."
  value       = one(aws_cloudfront_distribution.this[*].id)
}

output "distribution_arn" {
  description = "CloudFront distribution ARN; pass to storage.cloudfront_distribution_arn for the OAC bucket-policy grants."
  value       = one(aws_cloudfront_distribution.this[*].arn)
}

output "domain_name" {
  description = "Distribution domain, e.g. d111111abcdef8.cloudfront.net."
  value       = one(aws_cloudfront_distribution.this[*].domain_name)
}

output "base_url" {
  description = "https://<domain>; the CDN base for API responses (/uc15/<env>/api/CDN_BASE) and smoke tests."
  value       = var.distribution_enabled ? "https://${one(aws_cloudfront_distribution.this[*].domain_name)}" : null
}
