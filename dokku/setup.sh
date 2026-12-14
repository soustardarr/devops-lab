#!/usr/bin/env bash
# Однократная установка на чистой ВМ. Запускать через sudo.
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "Требуется sudo" >&2; exit 1; }
# shellcheck source=/dev/null
source /etc/os-release
[[ "$ID" == ubuntu && "$VERSION_ID" == 24.04 ]] || { echo "Нужна Ubuntu 24.04" >&2; exit 1; }
if command -v dokku >/dev/null; then
  echo "Dokku уже установлен. Во избежание перезаписи используйте чистую ВМ." >&2
  exit 1
fi

case "${1:-}" in
  --temporary) account="${SUDO_USER:?Запускайте через sudo на GitHub-hosted runner}" ;;
  "") account=gh-runner
      useradd --create-home --user-group --shell /bin/bash "$account" ;;
  *) echo "Неизвестный параметр" >&2; exit 1 ;;
esac
[[ "$account" != root ]] || { echo "Runner не должен работать от root" >&2; exit 1; }

export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l
apt-get -o Acquire::Retries=3 update -qq
apt-get install -y --no-install-recommends ca-certificates curl wget git jq \
  openssh-server netcat-openbsd libicu74 libssl3t64
ssh-keygen -A
systemctl start ssh.service

version=v0.38.34
bootstrap=$(mktemp)
trap 'rm -f "$bootstrap"' EXIT
curl -fsSL --retry 3 "https://dokku.com/install/$version/bootstrap.sh" -o "$bootstrap"
echo "9ed3f7dab19724b940fc0eae040430e9078032fb7c3826f2d2942be4a0e1c57b  $bootstrap" | sha256sum -c -
echo 'dokku dokku/install_default_site boolean false' | debconf-set-selections
DOKKU_TAG="$version" DOKKU_SKIP_KEY_FILE=true DOKKU_KEY_FILE=/dev/null \
  DOKKU_VHOST_ENABLE=true DOKKU_HOSTNAME=lab.test \
  DOKKU_NO_INSTALL_RECOMMENDS=--no-install-recommends bash "$bootstrap"

# Приватный ключ создаёт сам runner. Эталонный ключ сервера берём локально.
cd /
sudo -u "$account" -H bash -eu <<'KEYS'
umask 077
mkdir -p "$HOME/.ssh"
ssh-keygen -q -t ed25519 -N '' -C gh-runner -f "$HOME/.ssh/dokku_ed25519"
awk '{print "127.0.0.1", $1, $2}' /etc/ssh/ssh_host_ed25519_key.pub > "$HOME/.ssh/dokku_known_hosts"
KEYS
sudo -u "$account" -H bash -c 'cat "$HOME/.ssh/dokku_ed25519.pub"' | dokku ssh-keys:add gh-runner
dokku domains:set-global lab.test
dokku apps:create notes
dokku git:set notes deploy-branch main
dokku builder:set notes selected dockerfile
dokku domains:set notes notes.lab.test
dokku nginx:set notes bind-address-ipv4 127.0.0.1
dokku nginx:set notes bind-address-ipv6 ::1
dokku ports:set notes http:18080:8080
dokku config:set --no-restart notes PORT=8080
dokku version
