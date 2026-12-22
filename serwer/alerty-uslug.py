#!/usr/bin/env python3
"""JARVIS — alerty usług na serwerze (Discord webhook).

Serwer często śpi (idle-shutdown), więc sprawdzanie działa lokalnie na samym
serwerze (cron roota co minutę), gdy maszyna jest uruchomiona.

Instalacja na serwerze:
  sudo install -m 0755 alerty-uslug.py /usr/local/bin/

Cron roota (/etc/crontab lub `sudo crontab -e`):
  * * * * * /usr/local/bin/alerty-uslug.py

Opcje:
  alerty-uslug.py            sprawdza usługi, aktualizuje stan i wysyła alerty
  alerty-uslug.py --dry-run  wypisuje stan usług na stdout, nic nie wysyła,
                             nie zapisuje stanu i ignoruje warunek 10 minut po starcie

Zmienne środowiskowe:
  ALERT_HOST       adres bazowy sprawdzanych usług (domyślnie 172.17.0.1)
  ALERT_STATE      plik ze stanem między uruchomieniami (domyślnie /run/jarvis-alerty.json)
  DISCORD_WEBHOOK  URL webhooka Discord (jeśli brak, czytany z ALERT_ENV)
  ALERT_ENV        plik .env z DISCORD_WEBHOOK (domyślnie /etc/jarvis/backup-malinka.env)
"""
import argparse
import http.client
import json
import os
import sys
import tempfile
import urllib.error
import urllib.request

# Lista monitorowanych usług: (nazwa, port, ścieżka)
USLUGI = [
    ("ollama", 11434, "/"),
    ("n8n", 5678, "/healthz"),
    ("paperless", 8010, "/"),
    ("vikunja", 3456, "/"),
    ("ytf-worker", 8787, "/health"),
]

# WAŻNE: NIE wolno pytać usług przez 127.0.0.1 ani adres LAN serwera!
# serwer/idle-shutdown.sh liczyłby takie połączenia jako aktywność użytkownika
# i serwer nigdy by nie zasnął (skrypt ignoruje źródła z sieci Dockera 172.16-31.x).
DOMYSLNY_HOST = "172.17.0.1"
DOMYSLNY_STAN = "/run/jarvis-alerty.json"
DOMYSLNY_ENV = "/etc/jarvis/backup-malinka.env"
LOCK_PLIK = "/run/jarvis-no-shutdown"
PROC_UPTIME = "/proc/uptime"

MIN_UPTIME_S = 600      # pierwsze 10 minut po starcie nic nie sprawdzamy
TIMEOUT_S = 5           # timeout pojedynczego sprawdzenia usługi
PROG_BLEDOW = 3         # liczba kolejnych błędów wymagana do wysłania alertu
KOLOR_AWARIA = 15158332
KOLOR_OK = 3066993
# Discord (Cloudflare) odrzuca domyślny User-Agent Pythona (403) — przedstawiamy się jak bot
USER_AGENT = "DiscordBot (jarvis-alerty-uslug, 1.0)"


def odczytaj_uptime(sciezka=PROC_UPTIME):
    """Zwraca uptime systemu w sekundach z /proc/uptime albo None, gdy brak odczytu."""
    try:
        with open(sciezka, encoding="utf-8") as f:
            tekst = f.read().strip()
        return float(tekst.split()[0])
    except (OSError, ValueError, IndexError):
        return None


def wczytaj_klucz_z_env_pliku(sciezka, szukany_klucz):
    """Czyta wartość KLUCZ=WARTOSC z pliku .env (obsługuje komentarze i cudzysłowy)."""
    try:
        with open(sciezka, encoding="utf-8") as f:
            linie = f.readlines()
    except OSError:
        return None
    for surowa in linie:
        linia = surowa.strip()
        if not linia or linia.startswith("#"):
            continue
        if linia.startswith("export "):
            linia = linia[7:].lstrip()
        if "=" not in linia:
            continue
        klucz, _, wartosc = linia.partition("=")
        if klucz.strip() != szukany_klucz:
            continue
        wartosc = wartosc.strip()
        if len(wartosc) >= 2 and wartosc[0] == wartosc[-1] and wartosc[0] in ('"', "'"):
            wartosc = wartosc[1:-1]
        return wartosc or None
    return None


def wczytaj_webhook(env=None):
    """Pobiera DISCORD_WEBHOOK ze środowiska, a gdy go brak — z pliku ALERT_ENV."""
    srodowisko = os.environ if env is None else env
    webhook = (srodowisko.get("DISCORD_WEBHOOK") or "").strip()
    if webhook:
        return webhook
    sciezka_env = (srodowisko.get("ALERT_ENV") or "").strip() or DOMYSLNY_ENV
    return wczytaj_klucz_z_env_pliku(sciezka_env, "DISCORD_WEBHOOK")


def sprawdz_usluge(host, port, sciezka, timeout=TIMEOUT_S):
    """Sprawdza pojedynczą usługę przez HTTP bez śledzenia przekierowań.

    Status < 500 (w tym 3xx, 401, 403, 404) oznacza, że usługa odpowiada (OK).
    Status >= 500, timeout albo błąd połączenia to awaria.
    """
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request("GET", sciezka, headers={"User-Agent": USER_AGENT})
        resp = conn.getresponse()
        kod = resp.status
    except TimeoutError:
        return False, f"timeout ({timeout} s)"
    except (OSError, http.client.HTTPException) as e:
        return False, f"błąd połączenia: {e}"
    finally:
        conn.close()
    if kod < 500:
        return True, f"HTTP {kod}"
    return False, f"HTTP {kod}"


def wczytaj_stan(sciezka):
    """Wczytuje poprzedni stan usług z JSON; brak pliku lub błąd = pusty stan."""
    try:
        with open(sciezka, encoding="utf-8") as f:
            dane = json.load(f)
        return dane if isinstance(dane, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def zapisz_stan(sciezka, stan):
    """Zapisuje stan atomowo (plik tymczasowy w tym samym katalogu + os.replace)."""
    katalog = os.path.dirname(os.path.abspath(sciezka))
    if katalog:
        os.makedirs(katalog, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=katalog, prefix=".jarvis-alerty-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(stan, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, sciezka)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def przelicz_stan(stan, wyniki, prog=PROG_BLEDOW):
    """Wylicza nowy stan usług oraz listy zdarzeń (awarie, powroty) do zgłoszenia.

    Flaga `zgloszona` NIE jest tu jeszcze zmieniana — zmienia się dopiero po
    udanej wysyłce na Discord, dzięki czemu nieudana wysyłka zostanie ponowiona.
    """
    nowy_stan = {}
    awarie = []
    powroty = []
    for nazwa, ok, opis in wyniki:
        poprz = stan.get(nazwa) if isinstance(stan.get(nazwa), dict) else {}
        bledy = int(poprz.get("bledy", 0) or 0)
        zgloszona = bool(poprz.get("zgloszona", False))
        if ok:
            if zgloszona:
                powroty.append((nazwa, opis))
            nowy_stan[nazwa] = {"bledy": 0, "zgloszona": zgloszona}
        else:
            nowe_bledy = bledy + 1
            if nowe_bledy >= prog and not zgloszona:
                awarie.append((nazwa, opis, nowe_bledy))
            nowy_stan[nazwa] = {"bledy": nowe_bledy, "zgloszona": zgloszona, "blad": opis}
    return nowy_stan, awarie, powroty


def oznacz_wyslane(stan, awarie, powroty):
    """Aktualizuje flagi `zgloszona` po potwierdzonej wysyłce powiadomienia."""
    for nazwa, _, _ in awarie:
        stan[nazwa]["zgloszona"] = True
    for nazwa, _ in powroty:
        stan[nazwa]["zgloszona"] = False


def zbuduj_wiadomosc(awarie, powroty, porty=None):
    """Buduje jeden zbiorczy payload Discord (embeds) dla wszystkich zdarzeń z przebiegu."""
    mapa_portow = porty or {nazwa: port for nazwa, port, _ in USLUGI}
    embeds = []
    if awarie:
        if len(awarie) == 1:
            tytul = f"⚠️ Serwer: awaria — {awarie[0][0]}"
        else:
            tytul = f"⚠️ Serwer: awaria {len(awarie)} usług"
        linie = []
        for nazwa, opis, bledy in awarie:
            port = mapa_portow.get(nazwa)
            prefiks = f"**{nazwa}** (:{port})" if port else f"**{nazwa}**"
            linie.append(f"- {prefiks} — {opis} ({bledy}x)")
        embeds.append({"title": tytul, "description": "\n".join(linie)[:4000], "color": KOLOR_AWARIA})
    if powroty:
        if len(powroty) == 1:
            tytul = f"✅ Serwer: wróciło — {powroty[0][0]}"
        else:
            tytul = f"✅ Serwer: wróciło {len(powroty)} usług"
        linie = []
        for nazwa, opis in powroty:
            port = mapa_portow.get(nazwa)
            prefiks = f"**{nazwa}** (:{port})" if port else f"**{nazwa}**"
            linie.append(f"- {prefiks} — wróciło ({opis})")
        embeds.append({"title": tytul, "description": "\n".join(linie)[:4000], "color": KOLOR_OK})
    return {"embeds": embeds}


def wyslij_discord(webhook, payload, timeout=15, err=None):
    """Wysyła payload JSON na webhook Discord. Nigdy nie wypisuje URL webhooka."""
    strumien_bledow = sys.stderr if err is None else err
    dane = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        webhook,
        data=dane,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout):
            return True
    except urllib.error.HTTPError as e:
        print(f"alerty-uslug: błąd wysyłki na Discord (HTTP {e.code})", file=strumien_bledow)
        return False
    except (urllib.error.URLError, OSError) as e:
        print(f"alerty-uslug: błąd wysyłki na Discord ({type(e).__name__})", file=strumien_bledow)
        return False


def uruchom(
    dry_run=False,
    env=None,
    uslugi=None,
    lock_plik=LOCK_PLIK,
    sciezka_uptime=PROC_UPTIME,
    sprawdz=sprawdz_usluge,
    wyslij=wyslij_discord,
    out=None,
    err=None,
):
    """Główna logika pojedynczego przebiegu; zwraca kod wyjścia (0 lub 1)."""
    srodowisko = os.environ if env is None else env
    lista_uslug = USLUGI if uslugi is None else uslugi
    strumien_wy = sys.stdout if out is None else out
    strumien_bledow = sys.stderr if err is None else err

    # W trakcie backupu (/run/jarvis-no-shutdown) nic nie sprawdzamy
    if lock_plik and os.path.exists(lock_plik):
        if dry_run:
            print(f"Pomijam sprawdzanie: istnieje plik blokady {lock_plik}", file=strumien_wy)
        return 0

    # Przez pierwsze 10 minut po starcie nic nie sprawdzamy (poza --dry-run)
    if not dry_run:
        czas_pracy = odczytaj_uptime(sciezka_uptime)
        if czas_pracy is not None and czas_pracy < MIN_UPTIME_S:
            return 0

    webhook = None
    if not dry_run:
        webhook = wczytaj_webhook(srodowisko)
        if not webhook:
            print(
                "alerty-uslug: brak DISCORD_WEBHOOK w środowisku i w pliku konfiguracji",
                file=strumien_bledow,
            )
            return 1

    host = (srodowisko.get("ALERT_HOST") or "").strip() or DOMYSLNY_HOST
    sciezka_stanu = (srodowisko.get("ALERT_STATE") or "").strip() or DOMYSLNY_STAN

    wyniki = []
    for nazwa, port, sciezka in lista_uslug:
        ok, opis = sprawdz(host, port, sciezka)
        wyniki.append((nazwa, ok, opis))
        if dry_run:
            status = "OK  " if ok else "FAIL"
            print(f"{nazwa:<12} {status} ({host}:{port}{sciezka} -> {opis})", file=strumien_wy)

    if dry_run:
        return 0

    stan = wczytaj_stan(sciezka_stanu)
    nowy_stan, awarie, powroty = przelicz_stan(stan, wyniki)

    if awarie or powroty:
        porty = {nazwa: port for nazwa, port, _ in lista_uslug}
        payload = zbuduj_wiadomosc(awarie, powroty, porty=porty)
        if wyslij(webhook, payload):
            oznacz_wyslane(nowy_stan, awarie, powroty)

    zapisz_stan(sciezka_stanu, nowy_stan)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Sprawdza usługi na serwerze i wysyła alerty na Discord."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="wypisuje stan usług na stdout, nic nie wysyła, nie zapisuje stanu i ignoruje warunek 10 minut",
    )
    args = parser.parse_args(argv)
    return uruchom(dry_run=args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
