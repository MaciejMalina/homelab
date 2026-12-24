# Kolejka zadań GPU (etap 4)

Usługa kolejki zadań transkrypcji i generowania napisów (`transkrypcja`, `napisy` w Whisper `large-v3-turbo`) z trwałością w SQLite, budzeniem PC przez Wake-on-LAN oraz wspólnym workerem dla PC (GPU) i serwera (CPU).

## Składniki

- `rdzen.py` — logika kolejki i baza SQLite (dzierżawy, atomowy przydział, reguły CPU, noc 23:00–7:00, walidacja `MEDIA_ROOT`, zapis `.ai.srt` bez nadpisywania).
- `budzik.py` — wątek budzenia PC przez WoL (7:00–23:00, najpierw `GET /api/wezel`, ponawianie pakietów co 20 s do 180 s, `POST /api/wezel/obudzil`, odstęp 30 min między próbami).
- `serwer.py` — serwer HTTP (`ThreadingHTTPServer`), autoryzacja nagłówkiem `X-Token` (wszystko poza `GET /api/health`).
- `worker.py` — wspólny worker (`--rola pc|cpu`); `faster_whisper` importowany wyłącznie w osobnym procesie potomnym (natychmiastowe zwolnienie VRAM po zabiciu procesu).

## Uruchomienie w Dockerze (serwer)

1. Skopiuj konfigurację i uzupełnij wartości (minimum `KOLEJKA_TOKEN`):
   ```bash
   cp kolejka/.env.example kolejka/.env
   ```
2. Zbuduj i uruchom serwer kolejki oraz awaryjnego workera CPU:
   ```bash
   docker compose -f kolejka/docker-compose.yml up -d --build
   ```

Usługi działają w trybie `network_mode: host` (wymagane do rozgłaszania pakietów WoL w LAN), ze strefą `TZ=Europe/Warsaw`.

## Kontenery bez roota i uprawnienia do katalogów

Oba kontenery uruchamiają się jako użytkownik `kolejka` (domyślnie `UID=1000`, `GID=1000`), a nie jako `root`. Aby zachować zapis do wolumenów i pliku blokady:

- Dopasuj `UID` i `GID` w `.env` do właściciela katalogów na hoście przed budowaniem obrazu, albo nadaj uprawnienia zapisu dla tego UID/GID katalogom:
  - `/run/jarvis-locks` (dla `LOCK_PLIK=/run/jarvis-locks/gaming-node-kolejka.lock` używanego przez `kolejka-cpu` i `idle-shutdown.sh`),
  - katalogowi z mediami (`MEDIA_HOST_PATH`), jeśli `kolejka` ma zapisywać napisy `<film>.<jezyk>.ai.srt` obok plików (jeśli katalog jest tylko do odczytu, zapis obok filmu zostanie bezpiecznie pominięty bez psującego się zadania).
- Wolumeny `kolejka_dane` i `kolejka_cache` są tworzone przez Docker i automatycznie przejmują właściciela z obrazu.

## Uruchomienie workera na PC (GPU)

Na PC (bez uprawnień administratora) ustaw zmienne środowiskowe (`KOLEJKA_URL`, `KOLEJKA_TOKEN`, opcjonalnie `AGENT_URL`, `AGENT_TOKEN`) i uruchom:

```bash
uv run --python 3.12 --with faster-whisper --with "av<17" --with nvidia-cublas-cu12 --with "nvidia-cudnn-cu12==9.*" kolejka/worker.py --rola pc
```

Worker pobiera zadanie wyłącznie, gdy `GET /api/wezel` zwraca `stan == "wolny"` i `wlaczony == true`. Co 3 s kontroluje stan w trakcie liczenia — przy każdej zmianie albo braku odpowiedzi natychmiast zabija proces Whispera i zwraca zadanie do kolejki (`zwolnij`).

## Testy

```bash
python -m unittest discover -s tests
```
