# A container registry for one image. Each build pushes an immutable tag (the commit); older
# images are deleted, keeping the newest var.keep_images to roll back to.

resource "aws_ecr_repository" "this" {
  #checkov:skip=CKV_AWS_136:AWS-managed encryption (AES-256) is enough; a customer-managed KMS key adds cost and key management
  name                 = var.name
  image_tag_mutability = "IMMUTABLE"

  image_scanning_configuration {
    scan_on_push = true
  }

  # Images can always be rebuilt from the repo, so destroying the stack may delete them.
  force_delete = true
}

# Images are multi-architecture: an index (tagged with the commits that use it) and an untagged
# image per platform. ECR won't expire an image an index still references, so: keep the newest
# var.keep_images tagged images (indexes, however many commit tags each has), and clear untagged
# ones a day after push (the platform images of indexes already gone).
resource "aws_ecr_lifecycle_policy" "this" {
  repository = aws_ecr_repository.this.name
  policy = jsonencode({
    rules = [
      {
        rulePriority = 1
        description  = "Keep the newest ${var.keep_images} tagged images"
        selection = {
          tagStatus      = "tagged"
          tagPatternList = ["*"]
          countType      = "imageCountMoreThan"
          countNumber    = var.keep_images
        }
        action = { type = "expire" }
      },
      {
        rulePriority = 2
        description  = "Clear untagged images (platform images of expired indexes) after a day"
        selection = {
          tagStatus   = "untagged"
          countType   = "sinceImagePushed"
          countUnit   = "days"
          countNumber = 1
        }
        action = { type = "expire" }
      },
    ]
  })
}
