#!/bin/bash
# Aktualizacja serwera Debian 12 -> 13, etap 3: sprawdzenie po restarcie (bez sudo).
ok() { printf '  %-22s %s\n' "$1" "$2"; }
echo "Debian:  $(cat /etc/debian_version)   jądro: $(uname -r)"
grep -q '\[UU\]' /proc/mdstat && ok "RAID md0" "OK [UU]" || ok "RAID md0" "BŁĄD: $(grep -A1 ^md0 /proc/mdstat | tr '\n' ' ')"
for m in /mnt/data /mnt/telemetry; do findmnt -n "$m" >/dev/null && ok "$m" "zamontowany" || ok "$m" "BŁĄD: niezamontowany"; done
G=$(nvidia-smi --query-gpu=driver_version,name --format=csv,noheader 2>/dev/null) && ok "Sterownik NVIDIA" "$G" || ok "Sterownik NVIDIA" "BŁĄD: nvidia-smi nie działa"
if [ -f ~/kontenery-przed.txt ]; then
  R=$(docker ps --format '{{.Names}}' | sort | diff ~/kontenery-przed.txt - || true)
  [ -z "$R" ] && ok "Kontenery" "OK ($(wc -l < ~/kontenery-przed.txt) jak przed)" || { ok "Kontenery" "RÓŻNICA:"; echo "$R" | sed 's/^/    /'; }
fi
docker exec ai_ollama ollama run qwen3.5:4b "Odpowiedz jednym słowem: działa?" >/dev/null 2>&1
P=$(docker exec ai_ollama ollama ps 2>/dev/null | awk 'NR==2{for(i=1;i<=NF;i++) if($i ~ /GPU|CPU/) print $(i-1), $i}')
case "$P" in *GPU*) ok "Ollama" "OK: $P";; *) ok "Ollama" "BŁĄD: ${P:-brak odpowiedzi} (oczekiwane 100% GPU)";; esac
tailscale status --self=true --peers=false 2>/dev/null | head -n1 | sed 's/^/  Tailscale              /'
echo; echo "Jeśli wszystko OK: sudo rm /etc/jarvis-no-autoshutdown && sudo systemctl start unattended-upgrades"
