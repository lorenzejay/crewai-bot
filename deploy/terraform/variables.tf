variable "region" {
  description = "AWS region."
  type        = string
  default     = "us-east-1"
}

variable "name" {
  description = "Name prefix for every resource."
  type        = string
  default     = "crewai-bot"
}

variable "instance_type" {
  description = "Graviton instance. The bot idles at ~310 MB, so 1 GB (t4g.micro) is enough."
  type        = string
  default     = "t4g.micro"
}

variable "bot_image" {
  description = "Container image to run, e.g. ghcr.io/you/crewai-bot:latest. CI deploys pin a commit SHA."
  type        = string
}

variable "domain" {
  description = "Hostname for the webhook (point an A record at the elastic IP). Empty: use <ip>.sslip.io."
  type        = string
  default     = ""
}

variable "ssm_prefix" {
  description = "SSM Parameter Store path holding the bot's secrets. Must start and end with /."
  type        = string
  default     = "/crewai-bot/"
  validation {
    condition     = can(regex("^/.+/$", var.ssm_prefix))
    error_message = "ssm_prefix must start and end with a slash, e.g. /crewai-bot/."
  }
}

variable "github_repo" {
  description = "owner/repo allowed to deploy from its main branch via GitHub OIDC. Empty: no deploy role."
  type        = string
  default     = ""
}

variable "github_subject_prefix" {
  description = "OIDC subject prefix GitHub sends for the repo, e.g. repo:owner@123/repo@456 (immutable subject). Empty: repo:<github_repo>."
  type        = string
  default     = ""
}

variable "create_github_oidc_provider" {
  description = "Create the GitHub OIDC provider. Set false if your account already has one."
  type        = bool
  default     = true
}
