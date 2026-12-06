#!/system/bin/sh
# JARVIS panel (Redmi Note 9 Pro) — watchdog + cotygodniowy restart.
# Instalacja: /data/adb/service.d/jarvis-watchdog.sh (chmod 755), Magisk odpala go przy każdym starcie.
#
# 1) Restart tygodniowy: niedziela 4:00–4:09, gdy telefon chodzi > 6 h (raz na dobę).
# 2) Watchdog: 4.12.2026 mediaserver/cameraserver/media.codec padały co ~5 s (abort w binderze) przez kilka godzin,
#    ekran nie wstawał, pomógł dopiero twardy restart. Tu: co 10 s PID-y tych usług; jeśli zmieniły się
#    >= PROG_ZMIAN razy w ciągu OKNO_S → restart telefonu.
#    Bezpieczniki: nie w pierwszych 10 min po starcie, maks. 1 restart watchdoga na dobę.
# Log: /data/adb/jarvis-watchdog/log (ostatnie ~500 linii).

KAT=/data/adb/jarvis-watchdog
LOG=$KAT/log
CO_S=10
OKNO_S=300
PROG_ZMIAN=15        # 4.12 petla co ~5 s dawala ~30 zmian/5 min (probka co 10 s); 6 lapalo zwykle nocne zdarzenia
GRACE_S=600
MAKS_NA_DOBE=1       # po restarcie trzeba odblokowac telefon - najwyzej 1 restart watchdoga na dobe
USLUGI="cameraserver mediaserver media.codec"

mkdir -p $KAT

# jedna kopia naraz (Magisk przy starcie + ręczne odpalenie)
if [ -f $KAT/pid ] && kill -0 "$(cat $KAT/pid)" 2>/dev/null; then exit 0; fi
echo $$ > $KAT/pid

log() {
  echo "$(date '+%Y-%m-%d %H:%M:%S') $*" >> $LOG
  if [ "$(wc -l < $LOG)" -gt 600 ]; then tail -n 500 $LOG > $LOG.tmp && mv $LOG.tmp $LOG; fi
}
uptime_s() { cut -d. -f1 /proc/uptime; }
teraz() { date +%s; }
pidy() { for u in $USLUGI; do printf '%s:%s ' "$u" "$(pidof $u)"; done; }

restart() {
  log "RESTART: $*"
  echo "$(teraz) $*" >> $KAT/restarty
  sync
  sleep 2
  svc power reboot jarvis-watchdog 2>/dev/null || reboot
}

log "start (uptime $(uptime_s) s)"
poprz="$(pidy)"
zmiany=""

while true; do
  sleep $CO_S
  t=$(teraz)
  up=$(uptime_s)

  # --- 1) restart tygodniowy
  if [ "$(date +%u)" = 7 ] && [ "$(date +%H)" = 04 ] && [ "$(date +%M)" -lt 10 ] && [ "$up" -gt 21600 ]; then
    dzis=$(date +%Y-%m-%d)
    if [ "$(cat $KAT/tydzien 2>/dev/null)" != "$dzis" ]; then
      echo "$dzis" > $KAT/tydzien
      restart "tygodniowy (uptime $up s)"
    fi
  fi

  # --- 2) watchdog usług media/kamery
  teraz_pidy="$(pidy)"
  if [ "$teraz_pidy" != "$poprz" ]; then
    zmiany="$zmiany $t"
    [ "$up" -gt "$GRACE_S" ] && log "zmiana PID-ów: $teraz_pidy"
    poprz="$teraz_pidy"
  fi
  nowe=""; n=0
  for z in $zmiany; do
    if [ $((t - z)) -le $OKNO_S ]; then nowe="$nowe $z"; n=$((n + 1)); fi
  done
  zmiany="$nowe"

  if [ "$up" -gt "$GRACE_S" ] && [ "$n" -ge "$PROG_ZMIAN" ]; then
    ost=0
    if [ -f $KAT/restarty ]; then
      while read -r rt reszta; do
        [ $((t - rt)) -le 86400 ] && ost=$((ost + 1))
      done < $KAT/restarty
    fi
    if [ "$ost" -lt "$MAKS_NA_DOBE" ]; then
      restart "watchdog: $n restartów usług media/kamery w $OKNO_S s"
    else
      log "watchdog: $n restartów usług, ale już $ost restartów w 24 h — czekam"
      zmiany=""
    fi
  fi
done
