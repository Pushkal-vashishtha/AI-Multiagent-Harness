variable "region" {
  description = "AWS region to deploy into."
  type        = string
  default     = "ap-southeast-2"
}

variable "project" {
  description = "Name used for tags and resource names."
  type        = string
  default     = "pushkal-ai"
}

variable "instance_type" {
  description = "Free-tier eligible: t3.micro (or t2.micro on older accounts)."
  type        = string
  default     = "t3.micro"
}

variable "github_repo" {
  description = "owner/name of the GitHub repo allowed to deploy (OIDC)."
  type        = string
  default     = "Pushkal-vashishtha/AI-Multiagent-Harness"
}

variable "create_github_oidc_provider" {
  description = "false if this AWS account already has the GitHub OIDC provider."
  type        = bool
  default     = true
}

variable "alert_email" {
  description = "Where AWS Budgets sends the cost alerts."
  type        = string
}

variable "monthly_budget_usd" {
  description = "Monthly usage (before credits) that triggers the alert emails. One t3.micro with its IP and disk is about $15."
  type        = string
  default     = "15"
}

variable "github_oidc_sub_prefix" {
  description = <<-EOT
    The start of the OIDC "sub" claim GitHub sends for this repo. Newer repos use
    immutable subjects with numeric ids (owner@id/repo@id), so a renamed or
    re-registered name can't deploy. See:
      gh api repos/<owner>/<repo>/actions/oidc/customization/sub
  EOT
  type        = string
  default     = "repo:Pushkal-vashishtha@96442318/AI-Multiagent-Harness@1494696448"
}
