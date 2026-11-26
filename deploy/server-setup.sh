#!/usr/bin/env bash
# Подготовка чистого сервера Ubuntu/Debian: проверка связи с Telegram и установка Docker.
# Запуск:  sudo bash server-setup.sh
set -euo pipefail

echo "== Проверка связи с Telegram (серверы MTProto)"
ok=0
for host in 149.154.167.51 149.154.175.53 91.108.56.130; do
  if timeout 6 bash -c "</dev/tcp/$host/443" 2>/dev/null; then
    echo "  OK   $host:443"
    ok=1
  else
    echo "  FAIL $host:443"
  fi
done
if [ "$ok" -eq 0 ]; then
  echo "С этого сервера Telegram недоступен. Монитор здесь не заработает: возьмите сервер в другой стране."
  exit 1
fi

echo "== Установка Docker"
if ! command -v docker >/dev/null 2>&1; then
  curl -fsSL https://get.docker.com | sh
fi
systemctl enable --now docker
docker --version
docker compose version

echo "== Готово. Дальше: скопируйте проект на сервер и выполните 'docker compose up -d --build'"
