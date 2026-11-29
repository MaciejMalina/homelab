#!/bin/bash
# Sterownik NVIDIA 580 (repo NVIDIA debian12) - instalacja (sudo), po 4-sterownik-580-przygotowanie.sh.
# Ponownie weryfikuje podpis listy (gpgv), instaluje, sprawdza modul dla biezacych jader, WYLACZA zrodlo NVIDIA.
# Log: /root/sterownik-580.log
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Uruchom przez sudo"; exit 1; }
exec > >(tee -a /root/sterownik-580.log) 2>&1
echo "=== $(date) start ==="
KEY=/usr/share/keyrings/cuda-archive-keyring.gpg
SRC=/etc/apt/sources.list.d/cuda-debian12-x86_64.list
wylacz_zrodlo() { sed -i 's/^deb/# WYLACZONE po instalacji 580 (wlaczac tylko przez 4-sterownik-580-przygotowanie.sh) deb/' "$SRC"; apt-get update -q >/dev/null 2>&1 || true; echo "Zrodlo NVIDIA wylaczone."; }
trap wylacz_zrodlo EXIT
L=$(ls /var/lib/apt/lists/developer.download.nvidia.com_compute_cuda_repos_debian12_x86*_Release /var/lib/apt/lists/developer.download.nvidia.com_compute_cuda_repos_debian12_x86*_InRelease 2>/dev/null | head -1 || true)
P=$(ls /var/lib/apt/lists/developer.download.nvidia.com_compute_cuda_repos_debian12_x86*_Packages 2>/dev/null | head -1 || true)
[ -n "$L" ] && [ -n "$P" ] || { echo "BLAD: brak list NVIDIA - najpierw 4-sterownik-580-przygotowanie.sh"; exit 1; }
gpgv --keyring "$KEY" "$L" 2>&1 | grep -qE 'Poprawny podpis|Good signature' || { echo "BLAD: podpis nie zweryfikowany"; exit 1; }
HP=$(sha256sum "$P" | cut -d' ' -f1)
awk '/^SHA256:/{s=1;next} /^[A-Za-z]/{s=0} s' "$L" | grep -qE "^ $HP +[0-9]+ Packages$" || { echo "BLAD: suma Packages niezgodna"; exit 1; }
echo "OK: lista NVIDIA zweryfikowana (gpgv + sha256)"
export DEBIAN_FRONTEND=noninteractive
apt-get -y -o DPkg::Lock::Timeout=600 -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold \
  install nvidia-driver nvidia-kernel-dkms nvidia-driver-cuda
# confold zostawia nowy plik jako .dpkg-new - bez niego nouveau zajmuje karte po restarcie
if [ -f /etc/modprobe.d/nvidia.conf.dpkg-new ] && [ ! -e /etc/modprobe.d/nvidia.conf ]; then
  mv /etc/modprobe.d/nvidia.conf.dpkg-new /etc/modprobe.d/nvidia.conf
  echo "OK: wgrany /etc/modprobe.d/nvidia.conf (blacklist nouveau)"
fi
grep -q '^blacklist nouveau' /etc/modprobe.d/*.conf || echo "UWAGA: nouveau nie jest zablokowany"
update-initramfs -u -k all
echo "=== dkms ==="; dkms status
for v in /boot/vmlinuz-*; do
  k=${v#/boot/vmlinuz-}
  if dkms status | grep -E '^nvidia[-a-z]*/580' | grep -qF ", $k, x86_64: installed"; then echo "OK: modul 580 dla $k"; else echo "UWAGA: brak modulu 580 dla $k"; fi
done
echo "=== $(date) koniec - teraz restart ==="
