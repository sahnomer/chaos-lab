output "cluster_name" {
  description = "EKS cluster name."
  value       = module.eks.cluster_name
}

output "cluster_endpoint" {
  description = "EKS API server endpoint."
  value       = module.eks.cluster_endpoint
}

output "region" {
  description = "AWS region of the lab."
  value       = var.region
}

output "network_mode" {
  description = "Selected network mode (single-nat or public-nodes)."
  value       = var.network_mode
}

output "configure_kubectl" {
  description = "Command that writes a kubeconfig context for the lab cluster."
  value       = "aws eks update-kubeconfig --region ${var.region} --name ${module.eks.cluster_name} --alias ${var.name}"
}

output "ecr_repository_url" {
  description = "ECR repository URL for the faulty-app image."
  value       = aws_ecr_repository.faulty_app.repository_url
}

output "ecr_login_command" {
  description = "Command that logs docker into the lab's ECR registry."
  value       = "aws ecr get-login-password --region ${var.region} | docker login --username AWS --password-stdin ${split("/", aws_ecr_repository.faulty_app.repository_url)[0]}"
}

output "account_id" {
  description = "AWS account the lab was created in."
  value       = data.aws_caller_identity.current.account_id
}

output "destroy_reminder" {
  description = "This lab costs money every hour it exists."
  value       = "REMEMBER: run `terraform destroy` in lab/aws when you are done. The lab costs money every hour."
}
