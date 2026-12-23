# JARVIS Agent (Windows)

Mały serwer HTTP (.NET 8) dla panelu na telefonie: temperatury i pobór CPU/GPU, RAM/VRAM, ping,
głośność, wyjście audio, mikser aplikacji, „co gra” (Spotify, przeglądarka…), uśpij/wyłącz,
wyciszenie mikrofonu i słuchawek w Discordzie, speedtest. Panel na malince jest jedynym klientem.

```powershell
# laptop (raz): .NET 8 SDK — winget install Microsoft.DotNet.SDK.8
cd jarvis\pc-agent
dotnet publish -c Release
# -> bin\Release\net8.0-windows10.0.19041.0\win-x64\publish\JarvisAgent.exe
```

Instalacja na każdym komputerze: skopiuj `JarvisAgent.exe` + `install.ps1` do jednego folderu i jako administrator:

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -Nazwa gaming -PanelIp <PI_IP>,<PI_TS_IP>                  # gaming PC
powershell -ExecutionPolicy Bypass -File .\install.ps1 -Nazwa laptop -Token <ten sam> -PanelIp <PI_IP>,<PI_TS_IP> # laptop
```

Skrypt kopiuje agenta do `C:\JarvisAgent`, tworzy `agent.json` z tokenem, otwiera port 8765 w zaporze
**tylko dla malinki** (`<PI_IP>` i `<PI_TS_IP>` podanych w `-PanelIp`) i dodaje zadanie „JARVIS Agent” w Harmonogramie
(start po zalogowaniu, najwyższe uprawnienia — czujniki CPU wymagają admina).

API (nagłówek `X-Agent-Token`):

| | |
|---|---|
| `GET /api/stan` | CPU/GPU (temp, obciążenie, W), RAM, VRAM, dyski, ping |
| `GET /api/audio` | urządzenia wyjściowe, głośność, mikser aplikacji |
| `GET /api/media`, `GET /api/media/okladka/{id}` | co gra + okładka |
| `POST /api/audio/glosnosc {wartosc}` / `wycisz {wyciszony?}` / `wyjscie {id}` / `aplikacja {pid, glosnosc?, wyciszona?}` | |
| `POST /api/media/toggle\|nastepny\|poprzedni` | |
| `POST /api/zasilanie/uspij\|wylacz\|restart\|zablokuj` | |
| `POST /api/discord/mikrofon\|sluchawki` | naciska skróty z agent.json — ustaw te same w Discordzie |
| `POST /api/speedtest` | ping + 25 MB w dół / 10 MB w górę (Cloudflare) |
| `GET /api/procesy` | top 8 procesów wg CPU i wg RAM (zgrupowane po nazwie, próbka co 3 s) — od 1.1 |
| `POST /api/procesy/zakoncz {nazwa, pid?}` | kończy jedną instancję (pid) albo wszystkie o tej nazwie; tylko sesja użytkownika, bez chronionych (explorer, dwm, svchost…) — od 1.1 |
| `GET /api/claude/powiadomienia` | powiadomienia aplikacji Claude (desktop) z centrum powiadomień Windows: id, czas, tytuł rozmowy, treść — bez API i tokenów — od 1.2 |
| `GET /api/wezel` | stan węzła GPU (`gra`/`praca`/`wolny`), sesja (`wlasciciel`/`wezel`), powody, tryb gry, włączony, tryb na sucho, bezczynność, czas do uśpienia, blokady, stan `llama-server` — od 1.3 |
| `POST /api/wezel/tryb {trybGry?, wlaczony?}` | przełącza ręczny tryb gry / aktywność węzła (zapisywane trwale w `wezel-stan.json`) — od 1.3 |
| `POST /api/wezel/obudzil {zrodlo}` | przejmuje sesję dla węzła po WoL (< 10 min od wybudzenia, bez wejścia właściciela po 15 s tolerancji, nie podczas gry; inaczej `409`) — od 1.3 |

Uwagi:
- LibreHardwareMonitor czyta czujniki CPU przez sterownik jądra (starsze wersje: WinRing0). Jeśli Windows Defender go zgłosi,
  sprawdź, czy jest nowsza wersja pakietu `LibreHardwareMonitorLib` (projekt odchodzi od WinRing0) — bez sterownika
  agent działa dalej, tylko bez temperatury/poboru CPU.
- Zmiana wyjścia audio używa nieudokumentowanego `IPolicyConfig` (tak robią EarTrumpet/SoundSwitch).
- Log: `C:\JarvisAgent\agent.log`. Aktualizacja: nowy exe + ten sam `install.ps1` (token zostaje).
- Węzeł GPU (od 1.3): sekcja `Wezel` w `agent.json` jest opcjonalna (istniejący `agent.json` działa z wartościami domyślnymi,
  w tym `NaSucho: true` — loguje akcje bez usypiania i bez zatrzymywania/wznawiania `llama-server`). Pola `Wezel`:
  `NaSucho` (`true`), `MinutyDoUspienia` (`20`), `MinutyPoGrze` (`5`), `IgnorowaneAppId` (`[431960]`),
  `FolderyGier`, `IgnorowaneFoldery`, `ProcesyGier`, `ZadanieLlm` (`llama-server`).
- Testy logiki węzła (bez Windows/NuGet): `dotnet run --project pc-agent-testy`.
