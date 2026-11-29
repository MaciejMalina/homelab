#!/bin/bash
# Sterownik NVIDIA 580 z repozytorium NVIDIA (debian12) na Debianie 13 - etap przygotowania (sudo).
# Problem: repo debian12 jest podpisane kluczem 3bf863cc z wiazaniem SHA1, ktore sqv w Debianie 13 odrzuca (od 2026-02).
# Rozwiazanie: zrodlo z trusted=yes TYLKO na czas instalacji + wlasna weryfikacja InRelease przez gpgv
# (gpgv akceptuje ten klucz). Apt sprawdza sumy Packages i .deb wzgledem InRelease, wiec lancuch jest zweryfikowany.
# Ten skrypt: kopia /etc, zrodlo, weryfikacja, pinning 580, SYMULACJA instalacji. Sterownik 550 zostaje nietkniety.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Uruchom przez sudo"; exit 1; }
K=/mnt/data/backups-przed-580-$(date +%F)
mkdir -p "$K"
[ -f "$K/etc.tgz" ] || tar czf "$K/etc.tgz" /etc 2>/dev/null
[ -f "$K/pakiety.txt" ] || dpkg --get-selections > "$K/pakiety.txt"
[ -f "$K/pakiety-nvidia-550.txt" ] || dpkg -l | awk '$1=="ii" && $2 ~ /nvidia|libcuda|libnv|glx/ {print $2, $3}' > "$K/pakiety-nvidia-550.txt"
echo "OK: kopia w $K"

KEY=/usr/share/keyrings/cuda-archive-keyring.gpg
[ -f "$KEY" ] || { echo "Brak $KEY (pakiet cuda-keyring)"; exit 1; }
SRC=/etc/apt/sources.list.d/cuda-debian12-x86_64.list
echo "deb [signed-by=$KEY trusted=yes] https://developer.download.nvidia.com/compute/cuda/repos/debian12/x86_64/ /" > "$SRC"
apt-get update -q 2>&1 | grep -vE '^(Było|Hit|Pobr|Get):' || true

wylacz() { sed -i 's/^deb/# WYLACZONE (podpis nie zweryfikowany) deb/' "$SRC"; apt-get update -q >/dev/null 2>&1 || true; echo "BLAD: $1 - zrodlo NVIDIA wylaczone, nic nie instaluje"; exit 1; }
# apt przy trusted=yes zapisuje podpisany InRelease pod nazwa ..._Release (x86_64 jako x86%5f64)
L=$(ls /var/lib/apt/lists/developer.download.nvidia.com_compute_cuda_repos_debian12_x86*_InRelease \
       /var/lib/apt/lists/developer.download.nvidia.com_compute_cuda_repos_debian12_x86*_Release 2>/dev/null | head -1 || true)
P=$(ls /var/lib/apt/lists/developer.download.nvidia.com_compute_cuda_repos_debian12_x86*_Packages 2>/dev/null | head -1 || true)
[ -n "$L" ] && [ -n "$P" ] || wylacz "brak plikow listy NVIDIA w /var/lib/apt/lists"
gpgv --keyring "$KEY" "$L" 2>&1 | grep -qE 'Poprawny podpis|Good signature' || wylacz "podpis $L nie zweryfikowany przez gpgv"
echo "OK: $(basename "$L") ma poprawny podpis NVIDIA (gpgv): $(gpgv --keyring "$KEY" "$L" 2>&1 | grep -oE '(Podpisano|Signature made).*' | head -1)"
HP=$(sha256sum "$P" | cut -d' ' -f1)
awk '/^SHA256:/{s=1;next} /^[A-Za-z]/{s=0} s' "$L" | grep -qE "^ $HP +[0-9]+ Packages$" || wylacz "suma Packages nie zgadza sie z podpisanym plikiem"
echo "OK: indeks Packages zgodny z podpisanym plikiem (sha256 $HP)"

apt-get install -y nvidia-driver-pinning-580
echo "[pinning]"; grep -hE 'Package|Pin' /etc/apt/preferences.d/*nvidia* 2>/dev/null | head -8
echo "[kandydaci]"; apt-cache policy nvidia-driver nvidia-kernel-dkms libcuda1 | grep -E '^[a-z]|Kandydat|Candidate|Zainstalowana|Installed'
apt-get -s -V install nvidia-driver nvidia-kernel-dkms nvidia-driver-cuda > /tmp/sterownik-580-symulacja.txt 2>&1 || true
chmod 644 /tmp/sterownik-580-symulacja.txt
echo "[symulacja]"; grep -E 'aktualizowanych|upgraded|^E:' /tmp/sterownik-580-symulacja.txt || true
echo "GOTOWE (symulacja, bez zmian w sterowniku)."
