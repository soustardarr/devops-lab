#!/usr/bin/env bash
# Запускать один раз после setup.sh, только на выделенной ВМ.
set -euo pipefail
if [[ $EUID -ne 0 || ! ${1:-} =~ ^[a-zA-Z0-9_-]+/[a-zA-Z0-9_.-]+$ ]]; then
  echo "Запуск: sudo bash dokku/register-runner.sh OWNER/REPO" >&2
  exit 1
fi
cd /home/gh-runner
[[ -f .ssh/dokku_ed25519 && ! -e actions-runner/.runner ]] ||
  { echo "Проверьте настройку ВМ и существующую регистрацию" >&2; exit 1; }
sudo -u gh-runner -H bash -s -- "$1" <<'RUNNER'
set -euo pipefail
umask 077
mkdir -p actions-runner
cd actions-runner
case "$(uname -m)" in
  x86_64) arch=x64 ;;
  aarch64) arch=arm64 ;;
  *) echo "Ожидается x64 или arm64" >&2; exit 1 ;;
esac
# GitHub публикует контрольные суммы в метаданных релиза.
release=$(curl -fsSL --retry 3 https://api.github.com/repos/actions/runner/releases/latest)
asset=$(jq -ce --arg arch "$arch" '.assets[] | select(.name | startswith("actions-runner-linux-" + $arch + "-") and endswith(".tar.gz"))' <<<"$release")
digest=$(jq -er '.digest | select(startswith("sha256:")) | ltrimstr("sha256:")' <<<"$asset")
url=$(jq -er .browser_download_url <<<"$asset")
[[ "$digest" =~ ^[a-f0-9]{64}$ && "$url" == https://github.com/actions/runner/releases/download/* ]] ||
  { echo "Неожиданные метаданные релиза runner" >&2; exit 1; }
archive=$(mktemp)
trap 'rm -f "$archive"' EXIT
curl -fsSL --retry 3 "$url" -o "$archive"
echo "$digest  $archive" | sha256sum -c -
tar -xzf "$archive"

# Токен регистрации передаётся только процессу конфигурации, без записи в историю.
read -rs -p "Одноразовый токен регистрации runner из GitHub: " token </dev/tty
echo
ACTIONS_RUNNER_INPUT_TOKEN="${token:?Нужен токен}" ./config.sh --unattended \
  --url "https://github.com/$1" --name notes-dokku --labels dokku-lab --work _work
unset token
RUNNER
cd actions-runner
./svc.sh install gh-runner
./svc.sh start
