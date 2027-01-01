#!/usr/bin/env bash
# Сводка по сервисам Render: статус, последний деплой, адреса.
# Ключ берётся ТОЛЬКО из переменной окружения — в файлы и в git не попадает.
#
#   RENDER_API_KEY=rnd_xxx bash tools/render_report.sh
#
# Нужен curl и jq (brew install jq / apt install jq).
set -u

: "${RENDER_API_KEY:?Задай RENDER_API_KEY в окружении: RENDER_API_KEY=rnd_xxx bash tools/render_report.sh}"
API="https://api.render.com/v1"
command -v curl >/dev/null || { echo "нет curl"; exit 1; }
HAVE_JQ=1; command -v jq >/dev/null || HAVE_JQ=0

get() { curl -sS -m 20 -H "Authorization: Bearer $RENDER_API_KEY" -H "Accept: application/json" "$API$1"; }

services=$(get "/services?limit=100") || exit 1
case "$services" in
  *'"message"'*|"")
    echo "Render ответил ошибкой:"; echo "$services" | head -c 400; echo; exit 1;;
esac

if [ "$HAVE_JQ" = 0 ]; then
  echo "jq не установлен — вот сырой ответ /v1/services:"; echo "$services"; exit 0
fi

echo "Сервисы Render (owner $RENDER_API_KEY***):"
echo
echo "$services" | jq -r '.[] | .service | [.id, .name, .type, (.suspended|tostring), .serviceDetails.url, .serviceDetails.repo, .serviceDetails.branch] | @tsv' |
while IFS=$'\t' read -r id name type susp url repo branch; do
  deploy=$(get "/services/$id/deploys?limit=1")
  d=$(echo "$deploy" | jq -r '.[0].deploy // {} | [.status, .commit.message, .finishedAt] | @tsv' 2>/dev/null)
  printf '• %s [%s]%s\n' "$name" "$type" "$([ "$susp" = "true" ] && echo ' — ПРИОСТАНОВЛЕН')"
  printf '   url:    %s\n' "${url:-—}"
  printf '   repo:   %s %s\n' "${repo:-—}" "${branch:+($branch)}"
  printf '   деплой: %s\n' "${d:-—}"
  echo
done
