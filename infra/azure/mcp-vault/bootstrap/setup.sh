#!/usr/bin/env bash
set -euo pipefail
[[ $EUID == 0 ]] || exit 1
[[ $(dpkg --print-architecture) == amd64 ]] || exit 1
. /etc/os-release
[[ "$ID" == ubuntu && "$VERSION_ID" == 24.04 ]] || exit 1
# Apt must not start Docker before the retained disk is mounted and guarded.
systemctl mask docker.service docker.socket
/usr/local/lib/guildit-demo/mount-data.sh
export DEBIAN_FRONTEND=noninteractive
apt-get -o Acquire::Retries=5 -o DPkg::Lock::Timeout=300 update
apt-get -o Acquire::Retries=5 -o DPkg::Lock::Timeout=300 install -y --no-install-recommends docker.io docker-compose-v2 docker-buildx python3 ca-certificates openssl
install -d /etc/systemd/system/docker.service.d
cat > /etc/systemd/system/docker.service.d/guildit-data.conf <<'EOF'
[Unit]
RequiresMountsFor=/srv/guildit-demo
ConditionPathIsMountPoint=/srv/guildit-demo
EOF
systemctl daemon-reload
systemctl unmask docker.service docker.socket
systemctl enable --now docker
docker compose version
