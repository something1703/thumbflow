# Bucket comes from backend.hcl (git-ignored, written from bootstrap outputs):
#   cp backend.hcl.example backend.hcl && make init ENV=staging
terraform {
  backend "s3" {
    key          = "uc15/staging/terraform.tfstate"
    region       = "ap-south-1"
    encrypt      = true
    use_lockfile = true
  }
}
