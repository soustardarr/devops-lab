#!/usr/bin/env bash
set -euo pipefail
[[ "${GITHUB_REPOSITORY:?}" =~ ^[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+$ ]]
[[ "${RUNNER_LABEL:?}" =~ ^notes-[0-9]+-[0-9]+$ ]]
[[ -n "${REGISTRATION:?}" ]]
cd /
printf '%s\n' "$REGISTRATION" | sudo -u gh-runner -H bash -euc '
  umask 077
  read -r registration
  mkdir "$HOME/actions-runner"
  cd "$HOME/actions-runner"
  curl -fsSL --retry 3 https://github.com/actions/runner/releases/download/v2.338.2/actions-runner-linux-x64-2.338.2.tar.gz -o runner.tar.gz
  echo "baebf204307bac6193480852732f0aba2ae97b6c5597c244f4d5558390147c40  runner.tar.gz" | sha256sum -c -
  tar -xzf runner.tar.gz
  ACTIONS_RUNNER_INPUT_TOKEN="$registration" ./config.sh --unattended --ephemeral \
    --url "https://github.com/$1" --name "$2" --labels "dokku-lab,$2" --work _work
  unset registration
  timeout 12m ./run.sh
' bash "$GITHUB_REPOSITORY" "$RUNNER_LABEL"
