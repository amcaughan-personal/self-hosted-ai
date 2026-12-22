variable "name" {
  type = string
}

variable "keep_images" {
  description = "How many images to keep: the current one and those before it to roll back to."
  type        = number
  default     = 2
}
