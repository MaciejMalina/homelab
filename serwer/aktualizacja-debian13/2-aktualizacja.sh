#!/bin/bash
# Aktualizacja serwera Debian 12 -> 13, etap 2: aktualizacja (sudo). PO obrazie Clonezillą.
# Przy monitorze albo przez SSH w tmux. Log: /root/aktualizacja-debian13.log
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Uruchom przez sudo"; exit 1; }
[ -f /etc/jarvis-no-autoshutdown ] || { echo "Brak blokady usypiania — najpierw 1-przygotowanie.sh"; exit 1; }
grep -q '^ARRAY' /etc/mdadm/mdadm.conf || { echo "Brak ARRAY w mdadm.conf — najpierw 1-przygotowanie.sh"; exit 1; }
# (2026-11-29) obraz na RAID albo telemetry; musi miec znacznik OBRAZ-SPRAWDZONY (zstd -t przeszedl) - sam katalog nie wystarcza,
# bo 29.11 Clonezilla zapisala obraz na dysk WDC z uszkodzonym sektorem i obraz byl nie do odtworzenia.
OBRAZ=$(ls -d /mnt/data/serwer-debian12-* /mnt/telemetry/serwer-debian12-* 2>/dev/null | head -1 || true)
[ -n "$OBRAZ" ] || { echo "Nie widze obrazu Clonezilli (serwer-debian12-* na /mnt/data lub /mnt/telemetry). Bez obrazu nie ruszam."; exit 1; }
[ -f "$OBRAZ/OBRAZ-SPRAWDZONY" ] || { echo "Obraz $OBRAZ nie ma znacznika OBRAZ-SPRAWDZONY (test zstd -t). Bez sprawdzonego obrazu nie ruszam."; exit 1; }
echo "OK: sprawdzony obraz $OBRAZ"
exec > >(tee -a /root/aktualizacja-debian13.log) 2>&1
echo "=== $(date) start ==="
# (2026-11-24) Automatyczne aktualizacje nie moga wejsc w srodek: timery apt-daily/apt-daily-upgrade wracaja po kazdym
# starcie (np. po Clonezilli), a unattended-upgrades z Automatic-Reboot planuje restart o 22:00. Po restarcie na Debianie 13
# timery wracaja same. dpkg --configure -a domyka ewentualnie przerwana instalacje pakietu.
systemctl stop apt-daily.timer apt-daily-upgrade.timer apt-daily.service apt-daily-upgrade.service unattended-upgrades 2>/dev/null || true
shutdown -c 2>/dev/null || true
dpkg --configure -a
# (2026-11-27) Pakiety Debiana 13 pobrane wczesniej przez 1b-pakiety-i-kopia.sh - apt nie pobiera ich drugi raz
if ls /var/tmp/apt-trixie/archives/*.deb >/dev/null 2>&1; then
  cp -n /var/tmp/apt-trixie/archives/*.deb /var/cache/apt/archives/
  echo "OK: skopiowane $(ls /var/tmp/apt-trixie/archives/*.deb | wc -l) pakietow z /var/tmp/apt-trixie"
fi
[ -d /root/apt-bak-debian12 ] || cp -a /etc/apt /root/apt-bak-debian12
sed -i 's/bookworm/trixie/g' /etc/apt/sources.list /etc/apt/sources.list.d/docker.list /etc/apt/sources.list.d/tailscale.list
grep -rh '^deb' /etc/apt/sources.list /etc/apt/sources.list.d/
apt-get update
export DEBIAN_FRONTEND=noninteractive
OPT=(-y -o DPkg::Lock::Timeout=600 -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold)
apt-get "${OPT[@]}" upgrade --without-new-pkgs
apt-get "${OPT[@]}" full-upgrade
echo "=== jądra i sterownik ==="
ls /boot | grep vmlinuz
dkms status
if dkms status | grep -qE 'nvidia[-a-z]*/5[0-9]{2}.*6\.12.*installed'; then echo "OK: sterownik NVIDIA zbudowany dla 6.12"; else echo "UWAGA: sterownik NVIDIA nie zbudował się dla 6.12 — serwer wstanie bez GPU. Zapisz to i i tak zrób restart."; fi
echo "=== $(date) koniec. Teraz: sudo reboot ==="
