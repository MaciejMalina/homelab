#!/bin/bash
# Aktualizacja serwera Debian 12 -> 13, etap 1b (sudo, po 1-przygotowanie.sh, przez SSH):
#  1) pobiera pakiety Debiana 13 do OSOBNEGO katalogu /var/tmp/apt-trixie (system zostaje na Debianie 12:
#     wlasne listy, wlasny cache i katalog na .deb - /etc/apt i /var/lib/apt/lists nie sa ruszane),
#     2-aktualizacja.sh kopiuje je potem do /var/cache/apt/archives, wiec w dniu aktualizacji apt nie pobiera ich od nowa,
#  2) kopia /etc, /opt/jarvis, crontabow i listy pakietow na /mnt/telemetry (dodatkowo do obrazu Clonezilli).
# Bezpieczne do ponownego uruchomienia (pobiera tylko brakujace pliki).
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Uruchom przez sudo"; exit 1; }
[ -f /etc/jarvis-no-autoshutdown ] || { echo "Brak blokady usypiania - najpierw 1-przygotowanie.sh"; exit 1; }
krok() { echo; echo "=== $* ==="; }

D=/var/tmp/apt-trixie
krok "1. Pakiety Debiana 13 do $D (system bez zmian)"
mkdir -p "$D/lists/partial" "$D/archives/partial" "$D/etc/sources.list.d"
sed -e 's/bookworm/trixie/g' -e '/^deb-src/d' /etc/apt/sources.list > "$D/etc/sources.list"
for f in /etc/apt/sources.list.d/*.list; do sed -e 's/bookworm/trixie/g' -e '/^deb-src/d' "$f" > "$D/etc/sources.list.d/$(basename "$f")"; done
grep -rh '^deb ' "$D/etc/"
APT=(-o Dir::Etc::SourceList="$D/etc/sources.list" -o Dir::Etc::SourceParts="$D/etc/sources.list.d"
     -o Dir::State::Lists="$D/lists" -o Dir::Cache::Archives="$D/archives"
     -o Dir::Cache::pkgcache="$D/pkgcache.bin" -o Dir::Cache::srcpkgcache="$D/srcpkgcache.bin"
     -o DPkg::Lock::Timeout=600)
apt-get "${APT[@]}" update
apt-get "${APT[@]}" -y --download-only full-upgrade
echo "OK: pobrane $(ls "$D"/archives/*.deb 2>/dev/null | wc -l) pakietow, $(du -sh "$D/archives" | cut -f1)"
grep -q 'nvidia-driver_550' <(ls "$D/archives") && echo "OK: jest nvidia-driver 550" || echo "UWAGA: brak nvidia-driver 550 w pobranych"
ls "$D/archives" | grep -E '^linux-image-6\.12' | head -2

krok "2. Kopia konfiguracji na /mnt/telemetry"
K=/mnt/telemetry/backups/przed-debian13-$(date +%F)
mkdir -p "$K"
tar czf "$K/etc.tgz" /etc
tar czf "$K/opt-jarvis.tgz" --exclude='*.log' /opt/jarvis
tar czf "$K/cron.tgz" /var/spool/cron 2>/dev/null || true
dpkg --get-selections > "$K/pakiety-debian12.txt"
cp -p /etc/fstab /etc/mdadm/mdadm.conf "$K/"
ls -lh "$K"
echo; echo "GOTOWE. Mozna zdjac blokade do niedzieli: rm /etc/jarvis-no-autoshutdown && systemctl start unattended-upgrades"
