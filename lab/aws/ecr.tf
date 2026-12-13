resource "aws_ecr_repository" "faulty_app" {
  name                 = var.ecr_repository_name
  image_tag_mutability = "MUTABLE"

  # Lab teardown must not be blocked by leftover images.
  force_delete = true

  image_scanning_configuration {
    scan_on_push = true
  }

  encryption_configuration {
    encryption_type = "AES256"
  }
}

resource "aws_ecr_lifecycle_policy" "faulty_app" {
  repository = aws_ecr_repository.faulty_app.name

  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Keep only the 10 most recent images"
      selection = {
        tagStatus   = "any"
        countType   = "imageCountMoreThan"
        countNumber = 10
      }
      action = {
        type = "expire"
      }
    }]
  })
}
