output "public_ip" {
  value = aws_eip.bot.public_ip
}

output "instance_id" {
  value = aws_instance.bot.id
}

output "shell" {
  description = "Open a shell on the instance (no SSH)."
  value       = "aws ssm start-session --region ${var.region} --target ${aws_instance.bot.id}"
}

output "deploy_role_arn" {
  description = "Set as the AWS_DEPLOY_ROLE_ARN repository variable in GitHub."
  value       = var.github_repo != "" ? aws_iam_role.deploy[0].arn : null
}
