output "bucket_names" {
  description = "Bucket names keyed by purpose (originals, thumbnails, site, runs)."
  value       = { for k, b in aws_s3_bucket.this : k => b.bucket }
}

output "bucket_arns" {
  description = "Bucket ARNs keyed by purpose."
  value       = { for k, b in aws_s3_bucket.this : k => b.arn }
}

output "originals_bucket_id" {
  description = "Originals bucket name (uploads/ prefix triggers processing)."
  value       = aws_s3_bucket.this["originals"].id
}

output "originals_bucket_arn" {
  description = "Originals bucket ARN."
  value       = aws_s3_bucket.this["originals"].arn
}
