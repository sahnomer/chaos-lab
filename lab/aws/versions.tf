terraform {
  required_version = ">= 1.6.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }

  # State stays local by default: the lab is ephemeral and single-user.
  # For shared use, configure an S3 backend with native locking, e.g.:
  #
  # backend "s3" {
  #   bucket       = "my-tfstate-bucket"
  #   key          = "chaos-lab/aws/terraform.tfstate"
  #   region       = "eu-west-1"
  #   use_lockfile = true
  # }
}
