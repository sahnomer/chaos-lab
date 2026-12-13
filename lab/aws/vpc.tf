# Two-AZ VPC. Cost is driven almost entirely by the NAT gateway, so the
# `network_mode` variable decides whether one exists at all:
#
#   single-nat:   private node subnets + ONE NAT gateway (not one per AZ). If the
#                 NAT's AZ fails, the other AZ loses egress — acceptable for a lab.
#   public-nodes: no NAT. Nodes live in public subnets with public IPv4 addresses;
#                 the node security group (managed by the EKS module) still only
#                 allows inbound traffic from the cluster. Cheaper, but every node
#                 is internet-addressable and pays the $0.005/h public IPv4 charge.
#
# Private subnets are created in both modes: EKS places its control-plane ENIs there.
module "vpc" {
  source  = "terraform-aws-modules/vpc/aws"
  version = "~> 6.9"

  name = var.name
  cidr = var.vpc_cidr
  azs  = local.azs

  private_subnets = local.private_subnets
  public_subnets  = local.public_subnets

  enable_nat_gateway     = !local.public_nodes
  single_nat_gateway     = true
  one_nat_gateway_per_az = false

  # Nodes in public subnets need a public IP to pull images and reach the EKS API.
  map_public_ip_on_launch = local.public_nodes

  enable_dns_hostnames = true
  enable_dns_support   = true

  # Subnet discovery tags for the AWS Load Balancer Controller / in-tree LB.
  public_subnet_tags = {
    "kubernetes.io/role/elb" = "1"
  }
  private_subnet_tags = {
    "kubernetes.io/role/internal-elb" = "1"
  }
}
