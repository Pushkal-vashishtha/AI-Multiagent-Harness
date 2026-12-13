# One small server: Ubuntu 24.04 running docker compose (API, UI, Postgres,
# Caddy for HTTPS). No SSH: it is managed through SSM Session Manager.

data "aws_ssm_parameter" "ubuntu_ami" {
  name = "/aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id"
}

data "aws_vpc" "default" {
  default = true
}

resource "aws_security_group" "app" {
  name        = "${var.project}-web"
  description = "HTTP and HTTPS in (Caddy); no SSH"
  vpc_id      = data.aws_vpc.default.id

  ingress {
    description = "HTTP, redirected to HTTPS and used for the ACME challenge"
    from_port   = 80
    to_port     = 80
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"] #checkov:skip=CKV_AWS_260:Public website; Caddy redirects HTTP to HTTPS
  }

  ingress {
    description = "HTTPS"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  egress {
    description = "Model APIs, image pulls, OS updates, SSM"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"] #checkov:skip=CKV_AWS_382:Needs outbound internet for LLM APIs and updates
  }
}

resource "aws_instance" "app" {
  #checkov:skip=CKV_AWS_126:Detailed monitoring is a paid feature; basic monitoring is enough
  #checkov:skip=CKV2_AWS_41:An IAM instance profile is attached (false positive with data-built role)
  ami                    = nonsensitive(data.aws_ssm_parameter.ubuntu_ami.value)
  instance_type          = var.instance_type
  iam_instance_profile   = aws_iam_instance_profile.app.name
  vpc_security_group_ids = [aws_security_group.app.id]
  ebs_optimized          = true
  monitoring             = false

  user_data = templatefile("${path.module}/user_data.sh.tftpl", {
    repo_url = "https://github.com/${var.github_repo}.git"
  })

  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required" # IMDSv2 only
    http_put_response_hop_limit = 1          # containers can't reach instance credentials
  }

  root_block_device {
    volume_size = 20 # OS + images fit easily; less disk = fewer credits used
    volume_type = "gp3"
    encrypted   = true
  }

  tags = { Name = "${var.project}-app" }

  lifecycle {
    ignore_changes = [ami, user_data] # don't replace the server when Ubuntu publishes a new AMI
  }
}

resource "aws_eip" "app" {
  instance = aws_instance.app.id
  domain   = "vpc"
  tags     = { Name = "${var.project}-ip" }
}
