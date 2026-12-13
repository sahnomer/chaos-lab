# chaos-lab on AWS (EKS, Graviton spot)

> [!CAUTION]
> **THIS COSTS REAL MONEY EVERY HOUR IT EXISTS (~$0.14–0.18/h, ~$100–130/month if forgotten).**
> When you are done:
>
> ```bash
> terraform destroy
> ```
>
> Then check the console (EC2 → Load Balancers, EBS → Volumes) for anything created from
> inside Kubernetes (`Service type=LoadBalancer`, dynamically provisioned PVCs). Terraform
> does not know about those; delete them **before** `terraform destroy`
> (`kubectl delete svc,pvc --all -A` for chaos namespaces) or they keep billing.

A small, disposable EKS cluster to reproduce scenarios that only exist on AWS
(e.g. `pods-pending/vpc-cni-ip-exhaustion`, `crashloop-startup/exec-format-error` on arm64 nodes).
Everything else runs fine on the free local k3d lab (`make lab-up`).

## What gets created

| Resource | Notes |
|---|---|
| VPC, 2 AZs | 2 private + 2 public `/20` subnets (`terraform-aws-modules/vpc` 6.9.x) |
| NAT gateway | **Only** with `network_mode = "single-nat"`; a single NAT shared by both AZs |
| EKS control plane | `terraform-aws-modules/eks` 21.30.x, public + private endpoint, creator gets cluster-admin via access entry, no control-plane logs, no customer KMS key |
| Managed node group | Graviton (arm64) **spot**: `t4g.medium`, `t4g.large`, `m7g.medium`, `m6g.medium`; AL2023 ARM AMI; min 1 / desired 2 / max 3 |
| Addons | `vpc-cni`, `coredns`, `kube-proxy`, `eks-pod-identity-agent`; optional `aws-ebs-csi-driver` (Pod Identity role) |
| ECR repository | `faulty-app`, scan on push, lifecycle keeps the last 10 images, `force_delete` so destroy never blocks |
| AWS Budgets | Monthly COST budget (default $20) with email alerts at 50/80/100% actual + 100% forecast |

Every resource is tagged through provider `default_tags`:
`Project=devops-ultimate`, `Component=chaos-lab`, `ManagedBy=terraform`, `Owner=<var.owner>`, `Ephemeral=true` (+ `var.tags`).

## Network mode trade-off

| | `single-nat` (default) | `public-nodes` |
|---|---|---|
| Node placement | private subnets | public subnets, public IPv4 per node |
| Egress | one NAT gateway ($0.045/h + $0.045/GB processed) | internet gateway (no processing fee) |
| Inbound exposure | nodes not internet-addressable | nodes internet-addressable; only the EKS-managed security groups stand in the way |
| AZ resilience | NAT is a single point of failure for egress | no shared egress component |
| Production-like? | yes (minus one-NAT-per-AZ) | no — fine for a throwaway lab |

The NAT gateway is the single biggest cost after the control plane, and image pulls
through it are charged per GB. Pick `public-nodes` when cost matters more than realism.
(VPC endpoints for ECR/S3 would avoid NAT data charges but cost ~$0.01/h per interface
endpoint per AZ — more than they save in a short-lived lab.)

## Cost estimate (eu-west-1, on-demand list prices, approximate — check the AWS pricing pages)

| Item | Unit price | `single-nat` | `public-nodes` |
|---|---|---|---|
| EKS control plane (standard support) | $0.10/h | $0.100 | $0.100 |
| NAT gateway | $0.045/h + $0.045/GB | $0.045 | — |
| 2 × spot `t4g.medium` (2 vCPU, 4 GiB) | ~$0.010–0.015/h each | ~$0.025 | ~$0.025 |
| 2 × 20 GiB gp3 node root volumes | $0.088/GB-month | ~$0.005 | ~$0.005 |
| Public IPv4 addresses | $0.005/h each | $0.005 (NAT EIP) | $0.010 (2 nodes) |
| ECR storage, Budgets | ~$0.10/GB-month; first 2 budgets free | ~$0 | ~$0 |
| **Total per hour** | | **≈ $0.18/h** | **≈ $0.14/h** |
| If left running for a month (730 h) | | ≈ $130 | ≈ $100 |

A typical 3-hour demo session therefore costs about **$0.45–0.55**. Spot nodes can be
reclaimed with a 2-minute warning; the node group spreads across several instance types
to keep that rare. Staying on a Kubernetes version in *standard* support matters:
extended support raises the control plane to $0.60/h.

## Usage

```bash
# from the chaos-lab root
cp lab/aws/terraform.tfvars.example lab/aws/terraform.tfvars   # set owner, budget_alert_email, network_mode
terraform -chdir=lab/aws init
terraform -chdir=lab/aws plan -out tfplan      # read it
terraform -chdir=lab/aws apply tfplan          # ~15 minutes

$(terraform -chdir=lab/aws output -raw configure_kubectl)   # kubeconfig context "chaos-lab"
$(terraform -chdir=lab/aws output -raw ecr_login_command)

# Push the faulty-app images (multi-arch 0.1.0, plus the amd64-only tag used by
# crashloop-startup/exec-format-error, which reproduces for real on Graviton nodes)
ECR=$(terraform -chdir=lab/aws output -raw ecr_repository_url)
make push REGISTRY="$ECR"

# Inject a scenario. Pass the repository WITHOUT a tag: chaosctl keeps each
# manifest's tag (0.1.0 / 0.1.0-amd64) and only swaps the repository.
chaosctl inject pod-oomkilled --variant memory-leak --context chaos-lab --image "$ECR"
```

AWS Budgets sends a confirmation email to `budget_alert_email`; alerts only arrive after
you accept it. Budgets **only notify — they never stop spending.**

## Tear down

```bash
chaosctl reset <scenario> --context chaos-lab   # removes LoadBalancers/PVCs created by scenarios
terraform destroy
```

## Validation (no AWS calls)

```bash
terraform fmt -check -recursive
terraform init -backend=false
terraform validate
```

State is local by default (`terraform.tfstate`, git-ignored). See `versions.tf` for an S3
backend snippet with native lockfile locking if you share the lab.
