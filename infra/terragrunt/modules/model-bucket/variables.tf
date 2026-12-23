variable "name" {
  description = "The bucket is <name>-<account ID>, because bucket names are shared by all of AWS."
  type        = string
}

variable "saver_name" {
  description = "Name of the role for the machine that copies models in. `ai save` finds it by this."
  type        = string
}

variable "permissions_boundary_name" {
  type = string
}
