# Bucket comes from backend.hcl (git-ignored, written from bootstrap outputs):
#   cp backend.hcl.example backend.hcl && make init ENV=dev
terraform {
  backend "s3" {
    key          = "uc15/dev/terraform.tfstate"
    region       = "ap-south-1"
    encrypt      = true
    use_lockfile = true
  }
}
