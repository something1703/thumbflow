# Offline: mocked AWS provider, apply against mocks. Asserts the delivery contract (architecture §12, contracts §12).
mock_provider "aws" {
  mock_resource "aws_cloudfront_function" {
    defaults = {
      arn = "arn:aws:cloudfront::123456789012:function/uc15-test-mock"
    }
  }
  mock_resource "aws_cloudfront_distribution" {
    defaults = {
      arn         = "arn:aws:cloudfront::123456789012:distribution/EDFDVBD6EXAMPLE"
      domain_name = "d111111abcdef8.cloudfront.net"
      id          = "EDFDVBD6EXAMPLE"
    }
  }
}

variables {
  name_prefix = "uc15-test"
  region      = "ap-south-1"
  buckets = {
    site       = { id = "uc15-test-site-123456789012", regional_domain_name = "uc15-test-site-123456789012.s3.ap-south-1.amazonaws.com" }
    thumbnails = { id = "uc15-test-thumbnails-123456789012", regional_domain_name = "uc15-test-thumbnails-123456789012.s3.ap-south-1.amazonaws.com" }
    runs       = { id = "uc15-test-runs-123456789012", regional_domain_name = "uc15-test-runs-123456789012.s3.ap-south-1.amazonaws.com" }
  }
  originals_bucket_id = "uc15-test-originals-123456789012"
  api_endpoint        = "https://abc123.execute-api.ap-south-1.amazonaws.com"
  api_enabled         = true
  ws_url              = "wss://xyz789.execute-api.ap-south-1.amazonaws.com/dev"
  stations = {
    queue   = { visibility_timeout_s = 120, max_receive_count = 3, dlq_retention_days = 14 }
    workers = { cpu = 512, memory = 1024, arch = "ARM64", capacity = "FARGATE_SPOT:3,FARGATE:1", min = 0, max = 10, scaling_mode = "step_visible", steps = "+1/+2/+4/+8" }
    upload  = { max_bytes = 15728640, types = ["image/jpeg", "image/png", "image/webp"] }
    gate    = { enabled = false }
  }
  pricing = {
    fargate_arm_vcpu_hour = 0.03238
    fargate_arm_gb_hour   = 0.00356
    spot_discount_assumed = 0.7
  }
}

run "https_only_and_default_cert" {
  command = apply

  assert {
    condition = alltrue([
      for b in concat(tolist(aws_cloudfront_distribution.this[0].default_cache_behavior), tolist(aws_cloudfront_distribution.this[0].ordered_cache_behavior)) :
      b.viewer_protocol_policy != "allow-all"
    ])
    error_message = "No behaviour may allow plain HTTP."
  }

  assert {
    condition     = one(aws_cloudfront_distribution.this[0].default_cache_behavior).viewer_protocol_policy == "redirect-to-https"
    error_message = "The default behaviour must redirect to HTTPS."
  }

  assert {
    condition     = one(aws_cloudfront_distribution.this[0].viewer_certificate).cloudfront_default_certificate
    error_message = "Default *.cloudfront.net certificate (no custom domain in scope)."
  }

  # Documented deviation: with the default *.cloudfront.net certificate AWS pins the security policy to TLSv1 and the
  # provider only accepts a TLSv1.2_2021 floor with an ACM/IAM certificate (custom domain, out of scope).
  assert {
    condition     = one(aws_cloudfront_distribution.this[0].viewer_certificate).minimum_protocol_version == "TLSv1"
    error_message = "Default certificate: minimum_protocol_version is AWS-forced TLSv1; anything else is a perpetual diff or an API error."
  }

  assert {
    condition     = aws_cloudfront_distribution.this[0].price_class == "PriceClass_200" && aws_cloudfront_distribution.this[0].http_version == "http2and3"
    error_message = "PriceClass_200 and HTTP/2+3 per architecture §12."
  }
}

run "hsts_response_headers_policy_on_every_behaviour" {
  command = apply

  assert {
    condition     = one(one(aws_cloudfront_response_headers_policy.security.security_headers_config).strict_transport_security).access_control_max_age_sec >= 31536000
    error_message = "HSTS max-age must be at least one year."
  }

  assert {
    condition = alltrue([
      for b in concat(tolist(aws_cloudfront_distribution.this[0].default_cache_behavior), tolist(aws_cloudfront_distribution.this[0].ordered_cache_behavior)) :
      b.response_headers_policy_id == aws_cloudfront_response_headers_policy.security.id
    ])
    error_message = "Every behaviour must attach the security headers policy."
  }
}

run "oac_on_every_s3_origin" {
  command = apply

  assert {
    condition     = toset(keys(aws_cloudfront_origin_access_control.s3)) == toset(["site", "thumbnails", "runs"])
    error_message = "One OAC per S3 origin (site, thumbnails, runs)."
  }

  assert {
    condition = alltrue([
      for o in aws_cloudfront_origin_access_control.s3 :
      o.signing_behavior == "always" && o.signing_protocol == "sigv4" && o.origin_access_control_origin_type == "s3"
    ])
    error_message = "OAC must sign every request with SigV4."
  }

  assert {
    condition = length([for o in aws_cloudfront_distribution.this[0].origin : o if o.origin_id != "api"]) == 3 && alltrue([
      for o in aws_cloudfront_distribution.this[0].origin :
      o.origin_id == "api" || (o.origin_access_control_id != "" && o.origin_access_control_id != null)
    ])
    error_message = "Every S3 origin must reference an origin access control."
  }

  assert {
    condition = alltrue([
      for o in aws_cloudfront_distribution.this[0].origin :
      o.origin_id != "api" || (o.origin_access_control_id == "" || o.origin_access_control_id == null)
    ])
    error_message = "The API origin is a custom origin, not an OAC origin."
  }

  assert {
    condition = alltrue([
      for o in aws_cloudfront_distribution.this[0].origin :
      o.origin_id != "api" || (one(o.custom_origin_config).origin_protocol_policy == "https-only" && o.domain_name == "abc123.execute-api.ap-south-1.amazonaws.com")
    ])
    error_message = "The API origin must be https-only and use the bare host of api_endpoint."
  }
}

run "path_routing_and_functions" {
  command = apply

  assert {
    condition     = toset([for b in aws_cloudfront_distribution.this[0].ordered_cache_behavior : b.path_pattern]) == toset(["/t/*", "/runs/*", "/api/*"])
    error_message = "Ordered behaviours must be exactly /t/*, /runs/* and /api/*."
  }

  assert {
    condition = alltrue([
      for b in aws_cloudfront_distribution.this[0].ordered_cache_behavior :
      b.path_pattern != "/t/*" || (length(b.function_association) == 0 && b.target_origin_id == "thumbnails")
    ])
    error_message = "/t/* must go to the thumbnails origin with no function: a missing key stays 403/404, never index.html."
  }

  assert {
    condition = alltrue([
      for b in aws_cloudfront_distribution.this[0].ordered_cache_behavior :
      b.path_pattern != "/runs/*" || length(b.function_association) == 0
    ])
    error_message = "/runs/* must not rewrite."
  }

  assert {
    condition     = length(one(aws_cloudfront_distribution.this[0].default_cache_behavior).function_association) == 1 && one(one(aws_cloudfront_distribution.this[0].default_cache_behavior).function_association).event_type == "viewer-request"
    error_message = "The default behaviour carries exactly the viewer-request SPA function."
  }

  assert {
    condition     = one(aws_cloudfront_distribution.this[0].default_cache_behavior).target_origin_id == "site"
    error_message = "The default behaviour serves the site bucket."
  }

  assert {
    condition = alltrue([
      for b in aws_cloudfront_distribution.this[0].ordered_cache_behavior :
      b.path_pattern != "/api/*" || (b.target_origin_id == "api" && b.viewer_protocol_policy == "https-only" && length(b.allowed_methods) == 7)
    ])
    error_message = "/api/* targets the API origin, https-only, all methods (POST uploads)."
  }

  assert {
    condition     = length(aws_cloudfront_distribution.this[0].custom_error_response) == 0
    error_message = "No custom error responses: they would mask real 403/404s on /t/*."
  }
}

run "spa_function_never_rewrites_thumbnails_or_api" {
  command = apply

  assert {
    condition     = strcontains(aws_cloudfront_function.spa_rewrite.code, "/index.html") && strcontains(aws_cloudfront_function.spa_rewrite.code, "indexOf('/t/') === 0") && strcontains(aws_cloudfront_function.spa_rewrite.code, "indexOf('/api/') === 0")
    error_message = "The SPA function must short-circuit /t/* and /api/* before rewriting."
  }

  assert {
    condition     = aws_cloudfront_function.spa_rewrite.runtime == "cloudfront-js-2.0" && aws_cloudfront_function.spa_rewrite.publish
    error_message = "SPA function: cloudfront-js-2.0, published."
  }
}

run "cors_on_originals_post_only" {
  command = apply

  assert {
    condition     = aws_s3_bucket_cors_configuration.originals[0].bucket == "uc15-test-originals-123456789012"
    error_message = "CORS belongs on the originals bucket."
  }

  assert {
    condition = length(aws_s3_bucket_cors_configuration.originals[0].cors_rule) == 1 && alltrue([
      for r in aws_s3_bucket_cors_configuration.originals[0].cors_rule :
      toset(r.allowed_methods) == toset(["POST"]) && toset(r.allowed_origins) == toset(["https://d111111abcdef8.cloudfront.net"]) && toset(r.allowed_headers) == toset(["*"]) && r.max_age_seconds == 3000
    ])
    error_message = "CORS: POST only, origin https://<distribution domain>, headers *, MaxAge 3000."
  }
}

run "config_json_matches_contract" {
  command = apply

  assert {
    condition     = aws_s3_object.config.bucket == "uc15-test-site-123456789012" && aws_s3_object.config.key == "config.json" && aws_s3_object.config.content_type == "application/json"
    error_message = "config.json lives in the site bucket."
  }

  assert {
    condition     = toset(keys(jsondecode(aws_s3_object.config.content))) == toset(["region", "api_base", "cdn_base", "ws_url", "stations", "pricing"])
    error_message = "config.json top-level keys must match 02-contracts §12."
  }

  assert {
    condition = (
      jsondecode(aws_s3_object.config.content).region == "ap-south-1"
      && jsondecode(aws_s3_object.config.content).api_base == "/api"
      && jsondecode(aws_s3_object.config.content).cdn_base == ""
      && jsondecode(aws_s3_object.config.content).ws_url == "wss://xyz789.execute-api.ap-south-1.amazonaws.com/dev"
    )
    error_message = "region, api_base (/api), cdn_base (same origin) and ws_url must carry the real values."
  }

  assert {
    condition = (
      toset(keys(jsondecode(aws_s3_object.config.content).stations)) == toset(["queue", "workers", "upload", "gate"])
      && toset(keys(jsondecode(aws_s3_object.config.content).stations.queue)) == toset(["visibility_timeout_s", "max_receive_count", "dlq_retention_days"])
      && toset(keys(jsondecode(aws_s3_object.config.content).stations.workers)) == toset(["cpu", "memory", "arch", "capacity", "min", "max", "scaling_mode", "steps"])
      && toset(keys(jsondecode(aws_s3_object.config.content).stations.upload)) == toset(["max_bytes", "types"])
      && toset(keys(jsondecode(aws_s3_object.config.content).stations.gate)) == toset(["enabled"])
    )
    error_message = "stations.* keys must match 02-contracts §12."
  }

  assert {
    condition = (
      toset(keys(jsondecode(aws_s3_object.config.content).pricing)) == toset(["fargate_arm_vcpu_hour", "fargate_arm_gb_hour", "spot_discount_assumed"])
      && jsondecode(aws_s3_object.config.content).stations.workers.max == 10
    )
    error_message = "pricing keys and station values must come from the inputs."
  }

  assert {
    condition     = !can(regex("[0-9]{12}", aws_s3_object.config.content))
    error_message = "config.json must carry no account IDs."
  }
}

run "placeholder_index_is_owned_by_ui_deploy" {
  command = apply

  assert {
    condition     = aws_s3_object.index.key == "index.html" && aws_s3_object.index.bucket == "uc15-test-site-123456789012"
    error_message = "Placeholder index.html in the site bucket."
  }
}

run "without_api_there_is_no_api_behaviour" {
  command = apply

  variables {
    api_endpoint = null
    api_enabled  = false
  }

  assert {
    condition     = toset([for b in aws_cloudfront_distribution.this[0].ordered_cache_behavior : b.path_pattern]) == toset(["/t/*", "/runs/*"])
    error_message = "api_endpoint = null must drop the /api/* behaviour."
  }

  assert {
    condition     = length(aws_cloudfront_distribution.this[0].origin) == 3 && length(aws_cloudfront_function.api_prefix) == 0
    error_message = "No API origin and no prefix function without an endpoint."
  }

  assert {
    condition     = jsondecode(aws_s3_object.config.content).api_base == null
    error_message = "config.json api_base must be null without an API."
  }
}

run "rejects_bucket_map_without_runs" {
  command = plan

  variables {
    buckets = {
      site       = { id = "a", regional_domain_name = "a.s3.amazonaws.com" }
      thumbnails = { id = "b", regional_domain_name = "b.s3.amazonaws.com" }
    }
  }

  expect_failures = [var.buckets]
}

run "rejects_api_endpoint_with_path" {
  command = plan

  variables {
    api_endpoint = "https://abc123.execute-api.ap-south-1.amazonaws.com/dev"
  }

  expect_failures = [var.api_endpoint]
}

run "distribution_off_keeps_site_objects" {
  command = plan

  variables {
    distribution_enabled = false
    extra_cors_origins   = ["http://localhost:5173"]
  }

  assert {
    condition     = length(aws_cloudfront_distribution.this) == 0 && output.distribution_arn == null && output.base_url == null
    error_message = "with the distribution off, nothing CloudFront-billable is created and outputs are null"
  }

  assert {
    condition     = one(aws_s3_bucket_cors_configuration.originals[0].cors_rule).allowed_origins == toset(["http://localhost:5173"])
    error_message = "extra origins still get POST CORS while the distribution is off"
  }
}
