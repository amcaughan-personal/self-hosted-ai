# The registry for the runner image. Workflow images build FROM a tag here, and keep working
# after it expires (the layers are copied into them); the tags kept are for rebuilding.
include "root" {
  path = find_in_parent_folders("root.hcl")
}

terraform {
  source = "${get_repo_root()}/infra/terragrunt/modules/ecr-repository"
}

inputs = {
  name        = "self-hosted-ai-runner"
  keep_images = 10
}
