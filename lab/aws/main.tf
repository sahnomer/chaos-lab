provider "aws" {
  region = var.region

  # Every taggable resource created by this configuration gets these tags, so
  # the lab is easy to find in Cost Explorer and easy to sweep if a destroy fails.
  default_tags {
    tags = merge(var.tags, {
      Project   = "devops-ultimate"
      Component = "chaos-lab"
      ManagedBy = "terraform"
      Owner     = var.owner
      Ephemeral = "true"
    })
  }
}

data "aws_availability_zones" "available" {
  state = "available"

  # Exclude Local Zones / Wavelength zones.
  filter {
    name   = "opt-in-status"
    values = ["opt-in-not-required"]
  }
}

data "aws_caller_identity" "current" {}

locals {
  azs = slice(data.aws_availability_zones.available.names, 0, 2)

  public_nodes = var.network_mode == "public-nodes"

  # /16 split into /20s: two private (nodes or control-plane ENIs), two public.
  private_subnets = [for i in range(2) : cidrsubnet(var.vpc_cidr, 4, i)]
  public_subnets  = [for i in range(2) : cidrsubnet(var.vpc_cidr, 4, i + 8)]
}
