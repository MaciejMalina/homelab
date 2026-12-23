#!/bin/bash
# Aktualizacja serwera Debian 12 -> 13, etap 1: przygotowanie (sudo). Można dzień wcześniej, przez SSH.
# Bezpieczne do ponownego uruchomienia. Instrukcja: Claude Docs „Serwer JARVIS: aktualizacja Debian 12 → 13”.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Uruchom przez sudo"; exit 1; }
# shellcheck disable=SC1091
[ -r /etc/jarvis.env ] && . /etc/jarvis.env
USR="${SUDO_USER:-${PI_USER:-root}}"
DOM=$(getent passwd "$USR" | cut -d: -f6)
krok() { echo; echo "=== $* ==="; }

krok "1. Blokada usypiania i automatycznych aktualizacji"
touch /etc/jarvis-no-autoshutdown
systemctl stop unattended-upgrades || true
echo "OK: /etc/jarvis-no-autoshutdown jest, unattended-upgrades zatrzymane"

krok "2. Debian 12 do końca zaktualizowany"
apt-get update -q
DEBIAN_FRONTEND=noninteractive apt-get -y -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold full-upgrade
[ -f /run/reboot-required ] && echo "UWAGA: wymagany restart (nowe jądro) — zrób 'sudo reboot' przed etapem 2" || echo "OK: restart niepotrzebny"

krok "3. RAID md0 na sztywno w mdadm.conf"
if grep -q '^ARRAY' /etc/mdadm/mdadm.conf; then echo "OK: ARRAY już jest"; else
  cp -p /etc/mdadm/mdadm.conf /etc/mdadm/mdadm.conf.bak-debian13
  mdadm --detail --scan >> /etc/mdadm/mdadm.conf
  update-initramfs -u
  echo "OK: dopisane: $(grep '^ARRAY' /etc/mdadm/mdadm.conf)"; fi

krok "4. Zdublowane wpisy w fstab"
DUP=$(grep -vE '^[[:space:]]*(#|$)' /etc/fstab | sort | uniq -d | wc -l)
if [ "$DUP" = 0 ]; then echo "OK: brak duplikatów"; else
  cp -p /etc/fstab /etc/fstab.bak-debian13
  awk '/^[[:space:]]*(#|$)/ || !seen[$0]++' /etc/fstab.bak-debian13 > /etc/fstab
  echo "Usunięte duplikaty: $DUP"; fi
findmnt --verify && echo "OK: fstab poprawny"

krok "5. Stan przed aktualizacją"
dpkg --get-selections > "$DOM/pakiety-debian12.txt"
docker ps --format '{{.Names}}' | sort > "$DOM/kontenery-przed.txt"
chown "$USR:" "$DOM/pakiety-debian12.txt" "$DOM/kontenery-przed.txt"
echo "OK: kontenerów działa $(wc -l < "$DOM/kontenery-przed.txt") (zapisane w ~/kontenery-przed.txt)"
cat /proc/mdstat | grep -A1 '^md0'
echo; echo "GOTOWE. Następnie: obraz dysku Clonezillą (sekcja w instrukcji), potem 2-aktualizacja.sh."
