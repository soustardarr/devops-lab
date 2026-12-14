#!/usr/bin/env bash
set -euo pipefail
fail() { echo "$1" >&2; exit 1; }
[[ "$(git rev-parse HEAD)" == "${GITHUB_SHA:?Отсутствует SHA коммита}" ]] || fail "Другой коммит в рабочей папке"
[[ -f "$HOME/.ssh/dokku_ed25519" && -f "$HOME/.ssh/dokku_known_hosts" ]] || fail "Проверьте настройку SSH на ВМ"
ssh_cmd=(ssh -F /dev/null -i "$HOME/.ssh/dokku_ed25519" -o BatchMode=yes -o IdentitiesOnly=yes
  -o HostKeyAlgorithms=ssh-ed25519 -o StrictHostKeyChecking=yes
  -o "UserKnownHostsFile=$HOME/.ssh/dokku_known_hosts")
printf -v GIT_SSH_COMMAND '%q ' "${ssh_cmd[@]}"
export GIT_SSH_COMMAND
# Без --force. Повторный запуск для того же SHA проверяет уже работающую версию.
git push dokku@127.0.0.1:notes HEAD:refs/heads/main
deployed=$("${ssh_cmd[@]}" dokku@127.0.0.1 config:get notes GIT_REV)
[[ "$deployed" == "$GITHUB_SHA" ]] || fail "SHA в Dokku не совпал"

url=http://127.0.0.1:18080
http=(curl -fsS --noproxy '*' --max-time 5 -H 'Host: notes.lab.test')
body=$(mktemp)
trap 'rm -f "$body"' EXIT
for endpoint in healthz readyz; do
  code=$("${http[@]}" --retry 10 --retry-connrefused --retry-delay 2 \
    -o /dev/null -w '%{http_code}' "$url/$endpoint")
  [[ "$code" == 200 ]] || fail "GET /$endpoint вернул $code"
done
note="dokku-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"
payload=$(jq -nc --arg text "$note" '{text: $text}')
code=$("${http[@]}" -H 'Content-Type: application/json' --data "$payload" \
  -o "$body" -w '%{http_code}' "$url/notes")
[[ "$code" == 201 ]] || fail "POST /notes вернул $code"
id=$(jq -er --arg text "$note" 'select(.text == $text) | .id | numbers' "$body")
code=$("${http[@]}" -o "$body" -w '%{http_code}' "$url/notes")
[[ "$code" == 200 ]] || fail "GET /notes вернул $code"
jq -e --arg text "$note" --argjson id "$id" 'any(.[]; .id == $id and .text == $text)' "$body"
{
  echo "### Dokku на Ubuntu 24.04 ($VM_TYPE)"
  printf 'GitHub и Dokku подтверждают один коммит `%s`.\n' "$deployed"
  echo
  echo "| Запрос | Результат |"
  echo "|---|---|"
  echo "| GET /healthz и /readyz | 200 |"
  echo "| POST /notes | 201, id = $id |"
  echo "| GET /notes | 200, запись найдена по id и тексту |"
  if [[ "$VM_TYPE" == github-hosted ]]; then
    echo
    echo "GitHub удалит временную ВМ после выполнения задания."
  fi
} | tee -a "$GITHUB_STEP_SUMMARY"
