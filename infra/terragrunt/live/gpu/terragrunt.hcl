# What servers/gpu.sh starts a rented GPU machine from. No machine runs because of this.
include "root" {
  path = find_in_parent_folders("root.hcl")
}

terraform {
  source = "${get_repo_root()}/infra/terragrunt/modules/gpu-machine"
}

inputs = {
  name          = "self-hosted-ai-gpu"
  instance_type = "g6.xlarge" # one 24 GB NVIDIA L4, about $0.80 an hour
  disk_gb       = 100
}
