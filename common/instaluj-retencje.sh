#!/bin/bash
# JARVIS — konfiguracja retencji logów i cache na hostach (malinka / serwer).
#   sudo bash instaluj-retencje.sh malinka|serwer [--odtworz] [--sprawdz]
#     --odtworz   odtwarza działające projekty compose (kontenery przejmują limit logów z daemon.json)
#     --sprawdz   niczego nie zmienia, wypisuje co by zrobił (w tym nową treść daemon.json)
set -euo pipefail

ROLA="${1:-}"
[ "$ROLA" = malinka ] || [ "$ROLA" = serwer ] || {
  echo "użycie: sudo bash $0 malinka|serwer [--odtworz] [--sprawdz]" >&2
  exit 1
}
[ "$(id -u)" = 0 ] || { echo "uruchom przez sudo" >&2; exit 1; }

# Właściciel ~/backup.log: użytkownik wywołujący sudo (nadpisanie: JARVIS_UZYTKOWNIK).
UZYTKOWNIK="${JARVIS_UZYTKOWNIK:-${SUDO_USER:-}}"
[ -n "$UZYTKOWNIK" ] && [ "$UZYTKOWNIK" != root ] || {
  echo "BŁĄD: nie wiem, czyj jest backup.log — ustaw JARVIS_UZYTKOWNIK" >&2
  exit 1
}
GRUPA="$(id -gn "$UZYTKOWNIK")"
DOM="$(getent passwd "$UZYTKOWNIK" | cut -d: -f6)"

ODTWORZ=0
SPRAWDZ=0
shift
for arg in "$@"; do
  case "$arg" in
    --odtworz) ODTWORZ=1 ;;
    --sprawdz) SPRAWDZ=1 ;;
    *)
      echo "nieznana opcja: $arg" >&2
      echo "użycie: sudo bash $0 malinka|serwer [--odtworz] [--sprawdz]" >&2
      exit 1
      ;;
  esac
done

LOCK="/run/jarvis-no-shutdown"
UTWORZYL_LOCK=0
TMP_DAEMON=""
TMP_LOGROTATE=""
TMP_NIEUDANE=""
TMP_PLIK=""

sprzataj() {
  [ -n "$TMP_DAEMON" ] && [ -f "$TMP_DAEMON" ] && rm -f "$TMP_DAEMON"
  [ -n "$TMP_LOGROTATE" ] && [ -f "$TMP_LOGROTATE" ] && rm -f "$TMP_LOGROTATE"
  [ -n "$TMP_NIEUDANE" ] && [ -f "$TMP_NIEUDANE" ] && rm -f "$TMP_NIEUDANE"
  [ -n "$TMP_PLIK" ] && [ -f "$TMP_PLIK" ] && rm -f "$TMP_PLIK"
  if [ "$UTWORZYL_LOCK" = 1 ] && [ -e "$LOCK" ]; then
    rm -f "$LOCK"
  fi
}
trap sprzataj EXIT

# Zapisuje plik z podaną treścią (idempotentnie); ustawia ZMIENIONO=1 gdy była różnica.
zapisz_plik() {
  local sciezka="$1" tryb="$2" tresc="$3"
  ZMIENIONO=0
  if [ -f "$sciezka" ] && printf '%s\n' "$tresc" | cmp -s "$sciezka" -; then
    echo "  $sciezka: bez zmian"
    return 0
  fi
  ZMIENIONO=1
  if [ "$SPRAWDZ" = 1 ]; then
    echo "  [sprawdz] zapisałby $sciezka (tryb $tryb):"
    printf '%s\n' "$tresc" | sed 's/^/    /'
    return 0
  fi
  install -d -m 755 "$(dirname "$sciezka")"
  TMP_PLIK="$(mktemp)"
  printf '%s\n' "$tresc" > "$TMP_PLIK"
  install -m "$tryb" "$TMP_PLIK" "$sciezka"
  rm -f "$TMP_PLIK"
  TMP_PLIK=""
  echo "  $sciezka: zaktualizowany"
}

# ------------------------------------------------------------------ 1. Docker daemon.json
echo "== 1. /etc/docker/daemon.json =="
DAEMON_JSON="/etc/docker/daemon.json"
DAEMON_WYNIK="$(python3 - "$DAEMON_JSON" <<'PY'
import copy, json, os, sys

sciezka = sys.argv[1]
istnial = os.path.exists(sciezka)
if istnial:
    try:
        with open(sciezka, encoding="utf-8") as f:
            stare = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        print(f"BŁĄD: uszkodzony lub nieczytelny {sciezka}: {e}", file=sys.stderr)
        sys.exit(1)
    if not isinstance(stare, dict):
        print(f"BŁĄD: {sciezka} nie zawiera obiektu JSON", file=sys.stderr)
        sys.exit(1)
else:
    stare = {}

nowe = copy.deepcopy(stare)
nowe["log-driver"] = "json-file"
opts = nowe.get("log-opts")
if opts is None:
    opts = {}
elif not isinstance(opts, dict):
    print(f"BŁĄD: pole log-opts w {sciezka} nie jest obiektem JSON", file=sys.stderr)
    sys.exit(1)
opts["max-size"] = "10m"
opts["max-file"] = "3"
nowe["log-opts"] = opts

zmiana = (not istnial) or (nowe != stare)
print("ZMIANA" if zmiana else "BEZ_ZMIAN")
print(json.dumps(nowe, indent=2, ensure_ascii=False))
PY
)"
DAEMON_STAN="${DAEMON_WYNIK%%$'\n'*}"
DAEMON_NOWY="${DAEMON_WYNIK#*$'\n'}"

if [ "$SPRAWDZ" = 1 ]; then
  if [ "$DAEMON_STAN" = ZMIANA ]; then
    echo "  [sprawdz] zmieniłby $DAEMON_JSON, sprawdził dockerd --validate i zrestartował docker"
  else
    echo "  [sprawdz] $DAEMON_JSON: bez zmian (nie restartowałby dockera)"
  fi
  echo "  [sprawdz] docelowa treść $DAEMON_JSON:"
  printf '%s\n' "$DAEMON_NOWY" | sed 's/^/    /'
elif [ "$DAEMON_STAN" = ZMIANA ]; then
  TMP_DAEMON="$(mktemp)"
  printf '%s\n' "$DAEMON_NOWY" > "$TMP_DAEMON"
  dockerd --validate --config-file "$TMP_DAEMON"
  install -d -m 755 /etc/docker
  if [ -f "$DAEMON_JSON" ]; then
    KOP="${DAEMON_JSON}.bak-$(date +%Y%m%d-%H%M%S)"
    cp -a "$DAEMON_JSON" "$KOP"
    echo "  kopia zapasowa: $KOP"
  fi
  install -m 644 "$TMP_DAEMON" "$DAEMON_JSON"
  rm -f "$TMP_DAEMON"
  TMP_DAEMON=""
  systemctl restart docker
  echo "  $DAEMON_JSON: zaktualizowany i docker zrestartowany"
  if [ "$ODTWORZ" = 0 ]; then
    echo "  uwaga: działające kontenery przejmą nowy limit logów dopiero po uruchomieniu z --odtworz"
  fi
else
  echo "  $DAEMON_JSON: bez zmian (nie restartuję dockera)"
fi

# ------------------------------------------------------------------ 2. Odtworzenie projektów compose
NIEUDANE_PROJEKTY=""
if [ "$ODTWORZ" = 1 ]; then
  echo "== 2. Odtwarzanie działających projektów compose =="
  if [ "$ROLA" = serwer ]; then
    if [ "$SPRAWDZ" = 1 ]; then
      echo "  [sprawdz] na czas odtwarzania utworzyłby $LOCK (jeśli nie istnieje)"
    elif [ -d "$(dirname "$LOCK")" ] && [ ! -e "$LOCK" ]; then
      if ( set -o noclobber; printf 'instaluj-retencje\n' > "$LOCK" ) 2>/dev/null; then
        UTWORZYL_LOCK=1
      fi
    fi
  fi

  if [ "$SPRAWDZ" = 0 ]; then
    TMP_NIEUDANE="$(mktemp)"
  fi
  python3 - "$SPRAWDZ" "$TMP_NIEUDANE" <<'PY'
import json, os, shlex, subprocess, sys

sprawdz = sys.argv[1] == "1"
plik_nieudane = sys.argv[2]

r = subprocess.run(["docker", "ps", "-q", "--no-trunc"], capture_output=True, text=True)
if r.returncode != 0:
    print(f"BŁĄD: docker ps nie działa: {r.stderr.strip()}", file=sys.stderr)
    sys.exit(1)

ids = r.stdout.split()
if not ids:
    print("  brak działających kontenerów")
    sys.exit(0)

r = subprocess.run(["docker", "inspect", *ids], capture_output=True, text=True)
if r.returncode != 0:
    print(f"BŁĄD: docker inspect nie działa: {r.stderr.strip()}", file=sys.stderr)
    sys.exit(1)

projekty = {}
pominiete = set()
for c in json.loads(r.stdout or "[]"):
    lab = (c.get("Config") or {}).get("Labels") or {}
    nazwa = lab.get("com.docker.compose.project")
    usluga = lab.get("com.docker.compose.service")
    if not nazwa or not usluga:
        continue
    if nazwa == "paperless-test":
        pominiete.add(nazwa)
        continue
    p = projekty.setdefault(nazwa, {
        "katalog": lab.get("com.docker.compose.project.working_dir", ""),
        "pliki": [f for f in (lab.get("com.docker.compose.project.config_files") or "").split(",") if f],
        "uslugi": set(),
        "hashe": {},
    })
    p["uslugi"].add(usluga)
    p["hashe"][usluga] = lab.get("com.docker.compose.config-hash")

for nazwa in sorted(pominiete):
    print(f"  pomijam projekt: {nazwa}")

nieudane = []
for nazwa in sorted(projekty):
    p = projekty[nazwa]
    katalog = p["katalog"]
    cmd = ["docker", "compose", "-p", nazwa]
    for f in p["pliki"]:
        cmd += ["-f", f]
    # plik compose zmieniony od utworzenia kontenera -> odtworzenie wdrożyłoby te zmiany po cichu; pomijamy cały
    # projekt (odtworzenie samego gospodarza sieci, np. gluetun, odcięłoby kontener, który z niej korzysta)
    h = subprocess.run(cmd + ["config", "--hash", "*"], cwd=katalog or None, capture_output=True, text=True)
    teraz = dict(l.split() for l in h.stdout.splitlines() if l.strip())
    rozjazd = sorted(u for u in p["uslugi"] if h.returncode != 0 or teraz.get(u) != p["hashe"][u])
    if rozjazd:
        print(f"  pomijam projekt {nazwa}: plik compose różni się od działającego ({', '.join(rozjazd)})")
        continue
    cmd += ["up", "-d", "--force-recreate", "--no-build", "--pull", "never", *sorted(p["uslugi"])]
    if sprawdz:
        print(f"  [sprawdz] (w {katalog or '.'}) {shlex.join(cmd)}")
        continue
    if not katalog or not os.path.isdir(katalog):
        print(f"  BŁĄD [{nazwa}]: brak katalogu working_dir ({katalog!r})", file=sys.stderr)
        nieudane.append(nazwa)
        continue
    print(f"  odtwarzam {nazwa} ({', '.join(sorted(p['uslugi']))})...")
    res = subprocess.run(cmd, cwd=katalog)
    if res.returncode != 0:
        print(f"  BŁĄD [{nazwa}]: docker compose zwrócił kod {res.returncode}", file=sys.stderr)
        nieudane.append(nazwa)

if plik_nieudane:
    with open(plik_nieudane, "w", encoding="utf-8") as f:
        f.write("\n".join(nieudane))
PY
  if [ -n "$TMP_NIEUDANE" ]; then
    NIEUDANE_PROJEKTY="$(cat "$TMP_NIEUDANE")"
    rm -f "$TMP_NIEUDANE"
    TMP_NIEUDANE=""
  fi
fi

# ------------------------------------------------------------------ 3. journald (tylko serwer)
if [ "$ROLA" = serwer ]; then
  echo "== 3. journald (serwer) =="
  JOURNALD_TRESC="# JARVIS (common/instaluj-retencje.sh)
[Journal]
SystemMaxUse=300M"
  zapisz_plik /etc/systemd/journald.conf.d/00-jarvis.conf 644 "$JOURNALD_TRESC"
  if [ "$ZMIENIONO" = 1 ]; then
    if [ "$SPRAWDZ" = 1 ]; then
      echo "  [sprawdz] zrestartowałby systemd-journald"
    else
      systemctl restart systemd-journald
      echo "  systemd-journald zrestartowany"
    fi
  fi
else
  echo "== 3. journald (malinka — pominięty, limit z setup-log2ram.sh) =="
fi

# ------------------------------------------------------------------ 4. logrotate
echo "== 4. /etc/logrotate.d/jarvis =="
LOGROTATE_PLIK="/etc/logrotate.d/jarvis"
LOGROTATE_TRESC="# JARVIS (common/instaluj-retencje.sh)
/var/log/jarvis-backup.log /var/log/jarvis-zdrowie.log {
    weekly
    rotate 8
    compress
    delaycompress
    missingok
    notifempty
    copytruncate
}

$DOM/backup.log {
    su $UZYTKOWNIK $GRUPA
    weekly
    rotate 8
    compress
    delaycompress
    missingok
    notifempty
    copytruncate
}"

LOGROTATE_BIN="$(command -v logrotate || echo /usr/sbin/logrotate)"
if [ "$SPRAWDZ" = 1 ]; then
  zapisz_plik "$LOGROTATE_PLIK" 644 "$LOGROTATE_TRESC"
  echo "  [sprawdz] sprawdziłby konfigurację poleceniem: $LOGROTATE_BIN -d $LOGROTATE_PLIK"
else
  [ -x "$LOGROTATE_BIN" ] || { echo "BŁĄD: brak polecenia logrotate" >&2; exit 1; }
  TMP_LOGROTATE="$(mktemp)"
  printf '%s\n' "$LOGROTATE_TRESC" > "$TMP_LOGROTATE"
  chmod 644 "$TMP_LOGROTATE"
  if ! OUT_LR="$("$LOGROTATE_BIN" -d "$TMP_LOGROTATE" 2>&1)"; then
    echo "BŁĄD: logrotate -d nie przeszedł:" >&2
    printf '%s\n' "$OUT_LR" >&2
    exit 1
  fi
  rm -f "$TMP_LOGROTATE"
  TMP_LOGROTATE=""
  zapisz_plik "$LOGROTATE_PLIK" 644 "$LOGROTATE_TRESC"
  echo "  logrotate -d: OK"
fi

# ------------------------------------------------------------------ 5. apt clean
echo "== 5. /etc/apt/apt.conf.d/52jarvis-clean =="
APT_TRESC='// JARVIS (common/instaluj-retencje.sh)
APT::Periodic::CleanInterval "30";'
zapisz_plik /etc/apt/apt.conf.d/52jarvis-clean 644 "$APT_TRESC"

# ------------------------------------------------------------------ podsumowanie
if [ -n "$NIEUDANE_PROJEKTY" ]; then
  echo "BŁĄD: nie udało się odtworzyć projektów compose:" >&2
  printf '%s\n' "$NIEUDANE_PROJEKTY" | sed 's/^/  - /' >&2
  exit 1
fi

echo "Gotowe ($ROLA)."
