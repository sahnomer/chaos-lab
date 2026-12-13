module "eks" {
  source  = "terraform-aws-modules/eks/aws"
  version = "~> 21.30"

  name               = var.name
  kubernetes_version = var.kubernetes_version

  vpc_id                   = module.vpc.vpc_id
  control_plane_subnet_ids = module.vpc.private_subnets
  subnet_ids               = local.public_nodes ? module.vpc.public_subnets : module.vpc.private_subnets

  endpoint_public_access       = true
  endpoint_public_access_cidrs = var.cluster_endpoint_public_access_cidrs
  endpoint_private_access      = true

  # Access entry granting cluster-admin to whoever runs `terraform apply`.
  enable_cluster_creator_admin_permissions = true

  # Keep the bill predictable: no control-plane logs / CloudWatch log group.
  enabled_log_types           = []
  create_cloudwatch_log_group = false

  # No customer-managed KMS key ($1/month each, plus a 7-30 day deletion window
  # that outlives `terraform destroy`). EKS already envelope-encrypts Secrets
  # with an AWS-owned key by default.
  create_kms_key    = false
  encryption_config = null

  addons = merge(
    {
      vpc-cni = {
        # Must exist before nodes join, otherwise pods never get IPs.
        before_compute = true
        most_recent    = true
      }
      eks-pod-identity-agent = {
        before_compute = true
        most_recent    = true
      }
      kube-proxy = {
        most_recent = true
      }
      coredns = {
        most_recent = true
      }
    },
    var.enable_ebs_csi_driver ? {
      aws-ebs-csi-driver = {
        most_recent = true
        pod_identity_association = [{
          role_arn        = aws_iam_role.ebs_csi[0].arn
          service_account = "ebs-csi-controller-sa"
        }]
      }
    } : {}
  )

  eks_managed_node_groups = {
    graviton-spot = {
      ami_type       = "AL2023_ARM_64_STANDARD"
      instance_types = var.node_instance_types
      capacity_type  = var.node_capacity_type

      min_size     = var.node_min_size
      desired_size = var.node_desired_size
      max_size     = var.node_max_size

      labels = {
        "chaos-lab.dev/pool" = "graviton-spot"
      }
    }
  }
}

# IAM role for the EBS CSI controller, bound through EKS Pod Identity.
data "aws_iam_policy_document" "ebs_csi_assume" {
  count = var.enable_ebs_csi_driver ? 1 : 0

  statement {
    actions = ["sts:AssumeRole", "sts:TagSession"]

    principals {
      type        = "Service"
      identifiers = ["pods.eks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "ebs_csi" {
  count = var.enable_ebs_csi_driver ? 1 : 0

  name               = "${var.name}-ebs-csi"
  assume_role_policy = data.aws_iam_policy_document.ebs_csi_assume[0].json
}

resource "aws_iam_role_policy_attachment" "ebs_csi" {
  count = var.enable_ebs_csi_driver ? 1 : 0

  role       = aws_iam_role.ebs_csi[0].name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonEBSCSIDriverPolicy"
}
