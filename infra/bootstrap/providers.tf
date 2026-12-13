provider "aws" {
  region              = var.region
  allowed_account_ids = [var.expected_account_id]

  default_tags {
    tags = {
      Project   = var.project
      Env       = "bootstrap"
      ManagedBy = "terraform"
      Repo      = var.github_repo
    }
  }
}
