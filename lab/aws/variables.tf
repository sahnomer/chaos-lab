variable "region" {
  description = "AWS region for the lab."
  type        = string
  default     = "eu-west-1"
}

variable "name" {
  description = "Name prefix for the lab (EKS cluster name, VPC name, ...)."
  type        = string
  default     = "chaos-lab"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,30}[a-z0-9]$", var.name))
    error_message = "name must be 3-32 chars of lowercase letters, digits and hyphens, starting with a letter."
  }
}

variable "owner" {
  description = "Owner tag value (who to ask before deleting these resources)."
  type        = string

  validation {
    condition     = length(trimspace(var.owner)) > 0
    error_message = "owner must not be empty."
  }
}

variable "tags" {
  description = "Extra tags merged into the provider default_tags."
  type        = map(string)
  default     = {}
}

variable "network_mode" {
  description = <<-EOT
    How worker nodes reach the internet:
      single-nat   - nodes in private subnets, one NAT gateway shared by both AZs (~$0.045/h + data).
      public-nodes - no NAT; nodes in public subnets with public IPv4 addresses (cheaper, less isolated).
  EOT
  type        = string
  default     = "single-nat"

  validation {
    condition     = contains(["single-nat", "public-nodes"], var.network_mode)
    error_message = "network_mode must be \"single-nat\" or \"public-nodes\"."
  }
}

variable "vpc_cidr" {
  description = "CIDR block for the lab VPC."
  type        = string
  default     = "10.42.0.0/16"

  validation {
    condition     = can(cidrhost(var.vpc_cidr, 0)) && try(tonumber(split("/", var.vpc_cidr)[1]) <= 18, false)
    error_message = "vpc_cidr must be a valid IPv4 CIDR of /18 or larger (it is split into four /22+ subnets)."
  }
}

variable "kubernetes_version" {
  description = "EKS Kubernetes version. Stay on a version in standard support to avoid extended-support fees ($0.60/h)."
  type        = string
  default     = "1.35"

  validation {
    condition     = can(regex("^1\\.[0-9]{2}$", var.kubernetes_version))
    error_message = "kubernetes_version must look like \"1.35\"."
  }
}

variable "cluster_endpoint_public_access_cidrs" {
  description = "CIDRs allowed to reach the public EKS API endpoint. Narrow this to your own IP (x.x.x.x/32)."
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "node_instance_types" {
  description = "Graviton (arm64) instance types for the spot node group. Several types improve spot availability."
  type        = list(string)
  default     = ["t4g.medium", "t4g.large", "m7g.medium", "m6g.medium"]

  validation {
    condition     = alltrue([for t in var.node_instance_types : can(regex("^[a-z]+[0-9]+g[a-z]*\\.", t))])
    error_message = "node_instance_types must be Graviton types (family ends in 'g', e.g. t4g, m7g, c7gn); the AMI is arm64."
  }
}

variable "node_capacity_type" {
  description = "SPOT (default, ~60-70% cheaper, can be reclaimed) or ON_DEMAND."
  type        = string
  default     = "SPOT"

  validation {
    condition     = contains(["SPOT", "ON_DEMAND"], var.node_capacity_type)
    error_message = "node_capacity_type must be SPOT or ON_DEMAND."
  }
}

variable "node_min_size" {
  description = "Minimum nodes in the managed node group."
  type        = number
  default     = 1
}

variable "node_desired_size" {
  description = "Desired nodes in the managed node group."
  type        = number
  default     = 2
}

variable "node_max_size" {
  description = "Maximum nodes in the managed node group."
  type        = number
  default     = 3

  validation {
    condition     = var.node_max_size >= 1 && var.node_max_size <= 10
    error_message = "node_max_size must be between 1 and 10 (this is a lab, keep the blast radius on your bill small)."
  }
}

variable "enable_ebs_csi_driver" {
  description = "Install the aws-ebs-csi-driver addon (needed for PVC scenarios such as pods-pending/pvc-az-mismatch)."
  type        = bool
  default     = false
}

variable "ecr_repository_name" {
  description = "ECR repository for the faulty-app image."
  type        = string
  default     = "faulty-app"
}

variable "budget_limit_usd" {
  description = "Monthly cost budget for the account, in USD. Alerts fire at 50/80/100% (actual) and 100% (forecast)."
  type        = number
  default     = 20

  validation {
    condition     = var.budget_limit_usd > 0
    error_message = "budget_limit_usd must be positive."
  }
}

variable "budget_alert_email" {
  description = "Email address that receives AWS Budgets alerts (confirm the subscription email AWS sends)."
  type        = string

  validation {
    condition     = can(regex("^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$", var.budget_alert_email))
    error_message = "budget_alert_email must be a valid email address."
  }
}
