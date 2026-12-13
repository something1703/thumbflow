# CloudFront is refused on this AWS account until AWS Support verifies it ("Your account must be verified before
# you can add new CloudFront resources"). Flip to true once the case is resolved (ADR-035). Committed so CI agrees.
cdn_distribution   = false
extra_cors_origins = ["http://localhost:5173", "http://localhost:4173", "http://*:8080"] # last: UI host task; its public IP changes on every replacement (ADR-038)
