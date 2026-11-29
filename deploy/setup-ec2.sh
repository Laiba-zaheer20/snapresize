#!/usr/bin/env bash
# Run ONCE on a fresh Ubuntu EC2 server (24.04 or 22.04):
#   bash setup-ec2.sh
# Installs Docker (with Compose), the AWS CLI and unzip, and adds 2 GB of swap
# so building the images works on a small (1 GB RAM) free-tier instance.
set -euo pipefail

echo "==> Installing basic tools"
sudo apt-get update -y
sudo apt-get install -y unzip curl ca-certificates openssl

echo "==> Installing Docker and Docker Compose"
if ! command -v docker >/dev/null; then
  curl -fsSL https://get.docker.com | sudo sh
fi
sudo usermod -aG docker "$USER"
sudo systemctl enable --now docker

echo "==> Installing the AWS CLI"
if ! command -v aws >/dev/null; then
  sudo snap install aws-cli --classic
fi

echo "==> Adding 2 GB of swap (helps builds on 1 GB RAM)"
if ! swapon --show | grep -q /swapfile; then
  sudo fallocate -l 2G /swapfile
  sudo chmod 600 /swapfile
  sudo mkswap /swapfile
  sudo swapon /swapfile
  echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
fi

sudo mkdir -p /opt/snapresize
sudo chown "$(id -u):$(id -g)" /opt/snapresize

echo
docker --version || sudo docker --version
sudo docker compose version
aws --version
echo
echo "==> Checking that this server can read the S3 bucket (needs the IAM role)"
aws s3 ls >/dev/null 2>&1 && echo "OK: S3 access works" || echo "WARNING: S3 access failed. Attach the IAM role to this instance (see CICD_SETUP.md)."
echo
echo "Setup complete. Log out and back in once so the docker group applies."
