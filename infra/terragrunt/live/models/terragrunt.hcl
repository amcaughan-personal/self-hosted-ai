# The bucket of saved models. servers/saved-models.txt says what goes in it.
include "root" {
  path = find_in_parent_folders("root.hcl")
}

terraform {
  source = "${get_repo_root()}/infra/terragrunt/modules/model-bucket"
}

inputs = {
  name       = "self-hosted-ai-models"
  saver_name = "self-hosted-ai-model-saver"
}
