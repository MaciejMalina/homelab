# Etap 4: wdrożenie (2026-12-24)

| Gdzie | Co |
|---|---|
| Serwer | `/opt/jarvis/gaming-node/kolejka` (`docker compose`): `kolejka` na porcie 8097 i `kolejka-cpu`; sekrety w `.env` obok |
| PC | `C:\llm\kolejka` + zadanie `kolejka-worker` (przy logowaniu, bez uprawnień administratora); log `worker.log` |
| PC, agent | po 20 min bezczynności w stanie `wolny` **wyłącza** PC (`Wezel.PoBezczynnosci: "wylacz"`); wpuszcza też serwer |
| Malinka | `llm-wake-proxy` po obudzeniu PC zgłasza to agentowi (`AGENT_URL`, `AGENT_TOKEN` w `/etc/llm-wake-proxy.env`) |
| PC | zadanie `llm-auto-shutdown` wyłączone (nie usunięte) |

Kopie sprzed zmian mają końcówkę `.bak-20261224` (exe i `agent.json` na PC, proxy i jego env na malince).

## Dodanie zadania (na serwerze)
```bash
cd /opt/jarvis/gaming-node/kolejka
H="X-Token: $(grep ^KOLEJKA_TOKEN= .env | cut -d= -f2)"
curl -H "$H" --data-binary @nagranie.m4a "http://127.0.0.1:8097/api/zadania?typ=transkrypcja&nazwa=nagranie"
# film z /mnt/data/media, ścieżka względna:
curl -H "$H" -d '{"typ":"napisy","sciezka":"filmy/Film.mkv"}' http://127.0.0.1:8097/api/zadania/z-pliku
curl -H "$H" http://127.0.0.1:8097/api/zadania            # stan
curl -H "$H" http://127.0.0.1:8097/api/zadania/ID/wynik   # wynik
```

## Sprawdzone
Transkrypcja przez kolejkę na CPU serwera; Whisper na GPU z zadania harmonogramu na PC; malinka i serwer widzą agenta.

## Do sprawdzenia (tylko 7:00–23:00)
- [x] PC wyłączony, dodane zadanie: budzi się, stan `wolny`, liczy na GPU, po 20 min się wyłącza (2026-12-24).
- [x] Ruch myszą w trakcie liczenia: zadanie wraca do kolejki (2026-12-24, ruch symulowany programowo; pojedyncze drgnięcie nie przerywa).
- [x] Tryb gry w trakcie liczenia: zadanie wraca do kolejki, model staje, proxy od razu odmawia (2026-12-24).
- [ ] To samo z prawdziwą myszą i prawdziwą grą.
- [x] Zapytanie do LLM przy wyłączonym PC: po 20 min bezczynności PC się wyłącza (2026-12-24).

## Uwagi z testów
- Agent przejmuje sesję węzła dopiero po dwóch wykryciach wejścia w ciągu 60 s (pojedyncze drgnięcie nie liczy się).
- Otwarte połączenie SSH do PC zeruje odliczanie (tak ma być). Przy testach pytać agenta tylko przez API, nie sprawdzać portu 22.

## Dziennik węzła
Na PC: `C:\JarvisAgent\logi\wezel-RRRR-MM-DD.log` (blokady z nazwą programu lub urządzenia, resety licznika, źródło wejścia). Pliki starsze niż 14 dni agent sam kasuje (`Wezel.DniLogow`).
