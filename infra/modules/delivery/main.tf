# CloudFront delivery (architecture §12): one distribution, three private S3 origins through OAC, the upload API
# under /api/*. The matching bucket-policy grants (cloudfront.amazonaws.com + AWS:SourceArn) live in the storage
# module, which owns the one policy per bucket; it takes this distribution's ARN as a plain string (no cycle).

locals {
  # https://<id>.execute-api.<region>.amazonaws.com -> host only (CloudFront origins take a domain name).
  api_domain = var.api_endpoint == null ? null : trimsuffix(trimprefix(var.api_endpoint, "https://"), "/")
  # Keyed on the static api_enabled flag: the endpoint itself is unknown until the HTTP API exists.
  api_origin = var.api_enabled ? { api = local.api_domain } : {}

  # Path patterns served from S3 buckets other than the site (default behaviour).
  s3_paths = {
    thumbnails = "/t/*"
    runs       = "/runs/*"
  }

  all_methods    = ["DELETE", "GET", "HEAD", "OPTIONS", "PATCH", "POST", "PUT"]
  read_methods   = ["GET", "HEAD"]
  cached_methods = ["GET", "HEAD"]
}

# ---------------------------------------------------------------- managed policies (AWS-owned, global)
data "aws_cloudfront_cache_policy" "caching_optimized" {
  name = "Managed-CachingOptimized"
}

data "aws_cloudfront_cache_policy" "use_origin_cache_control" {
  name = "UseOriginCacheControlHeaders-QueryStrings" # newer managed policies have no "Managed-" prefix; API keys vary by query string
}

data "aws_cloudfront_origin_request_policy" "all_viewer_except_host" {
  name = "Managed-AllViewerExceptHostHeader"
}

# ---------------------------------------------------------------- security headers on every response
resource "aws_cloudfront_response_headers_policy" "security" {
  name    = "${var.name_prefix}-security-headers"
  comment = "HSTS, nosniff, frame deny, referrer policy (architecture §2 TLS everywhere)"

  security_headers_config {
    strict_transport_security {
      access_control_max_age_sec = 31536000
      include_subdomains         = true
      preload                    = true
      override                   = true
    }
    content_type_options {
      override = true
    }
    frame_options {
      frame_option = "DENY"
      override     = true
    }
    referrer_policy {
      referrer_policy = "strict-origin-when-cross-origin"
      override        = true
    }
  }
}

# ---------------------------------------------------------------- origin access control (one per S3 origin)
resource "aws_cloudfront_origin_access_control" "s3" {
  for_each = var.buckets

  name                              = "${var.name_prefix}-${each.key}"
  description                       = "CloudFront reads the ${each.key} bucket (SigV4, every request)"
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

# ---------------------------------------------------------------- CloudFront Functions
resource "aws_cloudfront_function" "spa_rewrite" {
  name    = "${var.name_prefix}-spa-rewrite"
  runtime = "cloudfront-js-2.0"
  comment = "SPA routing: extension-less paths -> /index.html (never /t/*, /api/*, /runs/*)"
  publish = true
  code    = file("${path.module}/functions/spa_rewrite.js")
}

resource "aws_cloudfront_function" "api_prefix" {
  count = var.api_enabled && var.api_strip_prefix ? 1 : 0

  name    = "${var.name_prefix}-api-prefix"
  runtime = "cloudfront-js-2.0"
  comment = "Strip /api before the HTTP API origin (routes are /v1/...)"
  publish = true
  code    = file("${path.module}/functions/api_prefix.js")
}

# ---------------------------------------------------------------- distribution
resource "aws_cloudfront_distribution" "this" {
  count = var.distribution_enabled ? 1 : 0

  #checkov:skip=CKV_AWS_68: No WAF: ~US$5/month + per-rule fees break the free-tier budget; edge throttling is the HTTP API stage limit and S3 POST policy limits (architecture §11).
  #checkov:skip=CKV2_AWS_47: No WAF (see CKV_AWS_68), so no Log4j managed rule group either; no Java anywhere in the stack.
  #checkov:skip=CKV_AWS_86: Access logs are not in the design (architecture §12); CloudFront metrics + API access logs cover the evidence. Avoids a log bucket and its cost.
  #checkov:skip=CKV_AWS_174: Default *.cloudfront.net certificate: AWS forces security policy TLSv1 whatever is set (API ViewerCertificate docs); TLSv1.2_2021 needs a custom domain + ACM, out of scope. HSTS + https-only origins applied.
  #checkov:skip=CKV2_AWS_42: No custom domain in scope (architecture §12: default certificate).
  #checkov:skip=CKV_AWS_310: One bucket per path by design; S3 is regional and multi-AZ, a failover origin would need cross-region replication (single region, ADR-022).
  #checkov:skip=CKV_AWS_374: Public demo UI for any viewer; no geo restriction requirement.
  comment             = "${var.name_prefix} UI, thumbnails, run recordings, upload API"
  enabled             = true
  is_ipv6_enabled     = true
  http_version        = "http2and3"
  price_class         = var.price_class
  default_root_object = "index.html"

  dynamic "origin" {
    for_each = var.buckets
    content {
      origin_id                = origin.key
      domain_name              = origin.value.regional_domain_name
      origin_access_control_id = aws_cloudfront_origin_access_control.s3[origin.key].id
    }
  }

  dynamic "origin" {
    for_each = local.api_origin
    content {
      origin_id   = origin.key
      domain_name = origin.value

      custom_origin_config {
        http_port              = 80
        https_port             = 443
        origin_protocol_policy = "https-only"
        origin_ssl_protocols   = ["TLSv1.2"]
      }
    }
  }

  # /t/* -> thumbnails (immutable objects). No function: a missing key must stay a 403/404, never index.html.
  ordered_cache_behavior {
    path_pattern               = local.s3_paths.thumbnails
    target_origin_id           = "thumbnails"
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = local.read_methods
    cached_methods             = local.cached_methods
    compress                   = true
    cache_policy_id            = data.aws_cloudfront_cache_policy.caching_optimized.id
    response_headers_policy_id = aws_cloudfront_response_headers_policy.security.id
  }

  # /runs/* -> run recordings for replay.
  ordered_cache_behavior {
    path_pattern               = local.s3_paths.runs
    target_origin_id           = "runs"
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = local.read_methods
    cached_methods             = local.cached_methods
    compress                   = true
    cache_policy_id            = data.aws_cloudfront_cache_policy.caching_optimized.id
    response_headers_policy_id = aws_cloudfront_response_headers_policy.security.id
  }

  # /api/* -> HTTP API. The origin's Cache-Control decides (stats max-age=2, everything else no-store).
  # https-only rather than redirect: a 301 on a POST makes clients retry as GET without the body.
  dynamic "ordered_cache_behavior" {
    for_each = local.api_origin
    content {
      path_pattern               = "/api/*"
      target_origin_id           = ordered_cache_behavior.key
      viewer_protocol_policy     = "https-only"
      allowed_methods            = local.all_methods
      cached_methods             = local.cached_methods
      compress                   = true
      cache_policy_id            = data.aws_cloudfront_cache_policy.use_origin_cache_control.id
      origin_request_policy_id   = data.aws_cloudfront_origin_request_policy.all_viewer_except_host.id
      response_headers_policy_id = aws_cloudfront_response_headers_policy.security.id

      dynamic "function_association" {
        for_each = aws_cloudfront_function.api_prefix
        content {
          event_type   = "viewer-request"
          function_arn = function_association.value.arn
        }
      }
    }
  }

  # Default -> site bucket with SPA routing (no custom error responses: they would mask real 403/404s on /t/*).
  default_cache_behavior {
    target_origin_id           = "site"
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = local.read_methods
    cached_methods             = local.cached_methods
    compress                   = true
    cache_policy_id            = data.aws_cloudfront_cache_policy.caching_optimized.id
    response_headers_policy_id = aws_cloudfront_response_headers_policy.security.id

    function_association {
      event_type   = "viewer-request"
      function_arn = aws_cloudfront_function.spa_rewrite.arn
    }
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  viewer_certificate {
    cloudfront_default_certificate = true
    # AWS sets TLSv1 for *.cloudfront.net regardless of the value sent; declaring it avoids a perpetual diff.
    minimum_protocol_version = "TLSv1"
  }
}

# ---------------------------------------------------------------- browser upload: CORS on originals
locals {
  cors_origins = concat(
    [for d in aws_cloudfront_distribution.this : "https://${d.domain_name}"],
    var.extra_cors_origins,
  )
}

# Authoritative per bucket; only this module configures CORS on originals.
resource "aws_s3_bucket_cors_configuration" "originals" {
  count  = length(local.cors_origins) > 0 ? 1 : 0
  bucket = var.originals_bucket_id

  cors_rule {
    allowed_methods = ["POST"]
    allowed_origins = local.cors_origins
    allowed_headers = ["*"]
    max_age_seconds = 3000
  }
}

# ---------------------------------------------------------------- site objects owned by Terraform
# Runtime UI config, 02-contracts §12. Real values from the stack; no secrets, no account IDs.
resource "aws_s3_object" "config" {
  #checkov:skip=CKV_AWS_186: The site bucket is SSE-S3 by design (CloudFront-served, ADR-024); object inherits it.
  bucket        = var.buckets["site"].id
  key           = "config.json"
  content_type  = "application/json"
  cache_control = "no-cache"
  content = jsonencode({
    region   = var.region
    api_base = var.api_enabled ? "/api" : null
    cdn_base = ""
    ws_url   = var.ws_url
    stations = var.stations
    pricing  = var.pricing
  })
}

# Placeholder until Phase 5; the web deploy (web.yml, aws s3 sync) owns the content afterwards.
resource "aws_s3_object" "index" {
  #checkov:skip=CKV_AWS_186: The site bucket is SSE-S3 by design (CloudFront-served, ADR-024); object inherits it.
  bucket        = var.buckets["site"].id
  key           = "index.html"
  content_type  = "text/html; charset=utf-8"
  cache_control = "no-cache"
  content       = "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><title>Thumbflow</title></head><body><p>Thumbflow — UI arrives in Phase 5</p></body></html>\n"

  lifecycle {
    ignore_changes = [content, content_type, cache_control, etag]
  }
}
