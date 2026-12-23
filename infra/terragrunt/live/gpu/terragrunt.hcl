# What servers/gpu.sh starts a rented GPU machine from. No machine runs because of this.
include "root" {
  path = find_in_parent_folders("root.hcl")
}

terraform {
  source = "${get_repo_root()}/infra/terragrunt/modules/gpu-machine"
}

inputs = {
  name          = "self-hosted-ai-gpu"
  disk_gb       = 200
  models_bucket = "self-hosted-ai-models"
}
