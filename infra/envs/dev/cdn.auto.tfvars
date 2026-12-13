# CloudFront is refused on this AWS account until AWS Support verifies it ("Your account must be verified before
# you can add new CloudFront resources"). Flip to true once the case is resolved (ADR-035). Committed so CI agrees.
cdn_distribution   = false
extra_cors_origins = ["http://localhost:5173", "http://localhost:4173", "http://13.203.195.160:8080"] # last: UI host task IP (ADR-038)
