#!/bin/bash
# Diagnoza po bledzie kontroli obrazu Clonezilli (2026-11-29). TYLKO ODCZYT. Uruchom: sudo ~/aktualizacja-debian13/diag-obraz.sh
# Wynik: /tmp/diag-obraz.txt (czytelny bez sudo). Test obrazu czyta caly plik ~38 GB z dysku WDC (ok. 5-10 min).
[ "$(id -u)" = 0 ] || { echo "Uruchom przez sudo"; exit 1; }
OUT=/tmp/diag-obraz.txt
WDC=$(ls /dev/disk/by-id/ata-WDC_WD5000BPVT* 2>/dev/null | grep -v part | head -1)
{
  echo "=== $(date) ==="
  echo "=== SMART WDC ($WDC -> $(readlink -f "$WDC")) ==="
  smartctl -H -A -l error "$WDC" 2>&1 | grep -vE '^(smartctl|Copyright|$)'
  echo "=== dmesg: bledy dyskow przed testem ==="
  dmesg -T | grep -iE 'I/O error|blk_update|medium error|ata[0-9.]+: (exception|failed|error)|UNC|hard resetting' | tail -30
  echo "=== test obrazow (zstd -t) ==="
  for f in /mnt/telemetry/serwer-debian12-*/sdc*.zst; do
    echo "--- $f ($(du -h "$f" | cut -f1))"
    zstd -t "$f" 2>&1 | tr '\r' '\n' | tail -2
    echo "kod: ${PIPESTATUS[0]}"
  done
  echo "=== dmesg: bledy dyskow po tescie ==="
  dmesg -T | grep -iE 'I/O error|blk_update|medium error|ata[0-9.]+: (exception|failed|error)|UNC|hard resetting' | tail -30
  echo "=== koniec $(date) ==="
} > "$OUT" 2>&1
chmod 644 "$OUT"
echo "GOTOWE: $OUT"
tail -25 "$OUT"
