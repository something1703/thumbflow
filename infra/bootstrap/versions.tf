terraform {
  required_version = ">= 1.10"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }

  # Local state by design: this stack creates the remote-state bucket itself.
  # Keep terraform.tfstate out of Git (.gitignore) and back it up after apply.
}
