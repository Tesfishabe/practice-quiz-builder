#!/usr/bin/env bash
# One-time host setup for a fresh Ubuntu 24.04 EC2 instance (m7i-flex.large).
#   bash scripts/ec2-setup.sh      then log out and back in (for the docker group)
set -euo pipefail

echo "== CPU check: vLLM's CPU image needs AVX-512 =="
if grep -q avx512f /proc/cpuinfo; then echo "AVX-512: yes"; else echo "WARNING: no AVX-512 on this CPU; use m7i-flex.large or c7i-flex.large"; fi

echo "== Installing Docker Engine + Compose plugin =="
if ! command -v docker >/dev/null; then
  curl -fsSL https://get.docker.com | sudo sh
fi
sudo usermod -aG docker "$USER"

echo "== Adding 4 GiB swap (safety margin while the model loads) =="
if ! swapon --show | grep -q /swapfile; then
  sudo fallocate -l 4G /swapfile
  sudo chmod 600 /swapfile
  sudo mkswap /swapfile
  sudo swapon /swapfile
  echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
fi

echo "== Creating .env with random secrets (if missing) =="
if [ ! -f .env ]; then
  cp .env.example .env
  sed -i "s|<random-db-password>|$(openssl rand -hex 24)|" .env
  sed -i "s|<random-vllm-api-key>|$(openssl rand -hex 24)|" .env
  sed -i "s|<random-flask-secret>|$(openssl rand -hex 32)|" .env
  chmod 600 .env
  echo ".env created"
fi

echo "Done. Log out and SSH back in, then run:  docker compose up -d --build"
