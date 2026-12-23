variable "name" {
  description = "Name of the launch template and everything it uses. servers/gpu.sh finds them by it."
  type        = string
}

variable "models_bucket" {
  description = "Name of the bucket of saved models, without the account ID it ends with."
  type        = string
}

variable "disk_gb" {
  description = "Room for the operating system, the model server's image and the model."
  type        = number
}

variable "permissions_boundary_name" {
  type = string
}
