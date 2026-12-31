#!/bin/sh
# Wdrożenie panelu na malince: z laptopa `git push`, potem `ssh macmal@malinka panel/deploy.sh`.
set -e
cd "$(dirname "$0")"
grep -q 'kalendarz/sync' app.py || { echo "BŁĄD: brak trasy /api/kalendarz/sync (worker YTFactory jej wymaga)"; exit 1; }
docker compose up -d --build panel
port=$(sed -n 's/^PORT=//p' .env | tr -d '\r'); port=${port:-8084}
for i in $(seq 1 30); do
  curl -fsS "http://127.0.0.1:$port/api/health" >/dev/null 2>&1 && { echo "panel działa"; exit 0; }
  sleep 2
done
echo "BŁĄD: panel nie odpowiada"; exit 1
