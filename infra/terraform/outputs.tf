output "app_url" {
  description = "The site: free HTTPS hostname that resolves to the server's IP."
  value       = "https://${replace(aws_eip.app.public_ip, ".", "-")}.sslip.io"
}

output "instance_id" {
  value = aws_instance.app.id
}

output "github_deploy_role_arn" {
  value = aws_iam_role.github_deploy.arn
}

output "region" {
  value = var.region
}
