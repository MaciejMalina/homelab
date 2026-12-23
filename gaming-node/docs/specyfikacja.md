# gaming-node: specyfikacja (wersja 2, do akceptacji)

## Cel i zasady

PC gamingowy jest węzłem GPU homelaba: śpi, budzi go WoL, liczy zadania z serwera i zasypia.

1. **PC jest przede wszystkim Twój.** Gdy sam go uruchomisz, grasz albo go używasz, węzeł nie robi nic: nie liczy i nie usypia. Jedyny wyjątek to LLM na Twoje żądanie.
2. **Gra ma pierwszeństwo przed wszystkim**, także przed LLM.
3. **W razie wątpliwości PC jest Twój.**
4. **W nocy (23:00–7:00) węzeł nie budzi PC** dla zadań z kolejki.
5. Bez nowych portów na routerze. Ruch tylko w LAN i przez Tailscale. Sekrety poza repo.

## Stan zastany

| Element | Stan | Źródło |
|---|---|---|
| PC `gaming` | ASRock B850 Pro-A, adresy w `.env` (`PC_IP`, `PC_TAILSCALE_IP`), Realtek 2.5GbE | notatki z 21.12 |
| WoL z wyłączenia (S5) | zadziałał z malinki, agent odpowiadał po ok. 41 s | test z 21.12 |
| WoL z uśpienia (S3) | 5/5, agent po 7–9 s | [etap1-wyniki.md](etap1-wyniki.md) |
| `pc-agent` 1.2 (C#) | stan sprzętu, uśpij i wyłącz; port 8765 tylko dla malinki; start po zalogowaniu z uprawnieniami admina | repo jarvis |
| Panel | przycisk „Obudź” i polecenia zasilania dla PC już są | repo jarvis |
| `llm-wake-proxy` | budzi PC przy zapytaniu do LLM; niewdrożony jako usługa | |
| Serwer | GTX 960, Ollama, Whisper `small` na CPU, sam się wyłącza po 15 min | repo jarvis |

Auto-logon włączony 22.12; wybudzenie z S5 z agentem 5/5 (38–40 s).

## Architektura

```
malinka (24/7): panel ──WoL, stan──► PC: pc-agent
                                       │ pyta o zadania (połączenie wychodzące z PC)
serwer: kolejka (SQLite) ◄─────────────┘
        └─ worker CPU (awaryjny)
        └─ WoL do PC, gdy są zadania (poza 23–7)
```

PC sam pobiera zadania. Dzięki temu decyzja „PC jest zajęty” zapada lokalnie i działa także przy zerwanej sieci.

## Stany

| Stan | Kiedy | Zadania z kolejki | LLM na żądanie | Auto-usypianie |
|---|---|---|---|---|
| `gra` | dowolny sygnał gry | nie | nie | nigdy |
| `praca` | PC uruchomiony przez Ciebie albo go używasz | nie | tak | nigdy |
| `wolny` | PC obudził węzeł i nikt go nie dotknął | tak | tak | po bezczynności |

`śpi/wyłączony` to stan widziany przez panel, gdy agent nie odpowiada.

**Kto obudził PC.** Stan `wolny` powstaje tylko, gdy po starcie lub wybudzeniu kolejka albo proxy LLM potwierdzi, że to ono właśnie wysłało WoL, a od tego czasu nie było żadnego wejścia. W każdym innym przypadku (przycisk zasilania, klawiatura, „Obudź” w panelu, Sunshine, brak potwierdzenia) stan to `praca`.

**Twoja sesja trwa do uśpienia albo wyłączenia.** Gdy odejdziesz od PC, który sam uruchomiłeś, węzeł nadal go nie rusza. Jeśli usiądziesz przy PC obudzonym przez węzeł, mysz, klawiatura lub pad od razu przełączają stan na `praca`.

**Sygnały gry** (wystarczy jeden, sprawdzane co 3 s):
- ręczny przełącznik „tryb gry” (panel albo PC), który blokuje też LLM,
- Steam zgłasza uruchomioną grę (`RunningAppID`), z listą wyjątków, np. Wallpaper Engine,
- proces z folderów gier (Steam, Epic, Riot, Xbox) albo z ręcznej listy,
- aplikacja pełnoekranowa (także np. film na pełnym ekranie; akceptowany fałszywy alarm),
- aktywna sesja Sunshine.

**Przy wejściu w `gra` lub `praca`:** agent zabija całe drzewo procesów zadania z kolejki, VRAM ma być wolny w **≤ 10 s**, zadanie wraca do kolejki bez liczenia próby. Przy `gra` zabijany jest też LLM.

## Usypianie

Dotyczy **tylko** stanu `wolny`. PC zasypia po **20 min**, gdy:
- nie ma zadania ani zapytania do LLM,
- nie ma sesji SSH,
- nie trwa pobieranie (np. aktualizacja w Steam) i nic nie odtwarza dźwięku,
- żaden program nie zgłasza Windowsowi, że blokuje uśpienie.

Twoich ustawień uśpienia w Windows nie zmieniamy. Po wybudzeniu przez sieć Windows potrafi zasnąć ponownie po ok. 2 min, więc w stanie `wolny` agent sam blokuje uśpienie, dopóki nie spełnią się warunki wyżej.

## Noc (23:00–7:00)
- Kolejka nie budzi PC. Zadanie czeka do 7:00 albo, jeśli jego typ na to pozwala, liczy je CPU serwera.
- Zadanie zaczęte przed 23:00 może się dokończyć; nowych PC nie bierze i zasypia.
- Twoje własne zapytanie do LLM budzi PC także w nocy.

## Etapy

### 1. Test wybudzania
Skrypt na malince, przez istniejące API panelu (uśpij/wyłącz, WoL), z logiem CSV. Uruchamiany tylko za dnia i gdy nie używasz PC.

- Wstępnie na PC: `powercfg /a`, `wake_armed`, Fast Startup, auto-logon. Mysz nie powinna budzić komputera.
- Po 5 prób z uśpienia i z wyłączenia, plus po jednej po całej nocy (PC śpi w nocy, wybudzenie rano po 7:00).
- Pomiar: czas od pakietu do odpowiedzi agenta, stan po 10 min (czy nie zasnął sam), `powercfg /lastwake`.
- **Gotowe:** 6/6 dla każdego trybu, czas < 3 min, zero samoczynnych wybudzeń przez dobę. Wynik rozstrzyga, czy po pracy usypiamy, czy wyłączamy.

### 2. Instrukcja Sunshine + Moonlight
`docs/sunshine-moonlight.md`: instalacja, parowanie, kodek dla 1070 Ti (H.264/HEVC, bez AV1) i zgodność ze sterownikiem Pascala, obraz przy wyłączonym monitorze, zapora tylko LAN i Tailscale, budzenie z panelu przed połączeniem.
- **Gotowe:** przechodzisz instrukcję i grasz z drugiego urządzenia w domu i przez Tailscale po wybudzeniu z uśpienia.

### 3. Agent na PC
Rozbudowa `pc-agent`, nie drugi program: stany, rozpoznanie, kto obudził PC, usypianie, przełącznik, `GET /api/wezel`, `POST /api/wezel/tryb`.
- Zadania działają **bez uprawnień administratora**, choć agent je ma.
- Na start tryb „na sucho”: przez kilka dni tylko log, co by zrobił.
- **Gotowe:** testy logiki stanów; 5 różnych gier (w tym w oknie bez ramek i na padzie) wykrytych; zero uśpień i zero zadań w Twojej sesji.

### 4. Kolejka zadań na serwerze
Najpierw **pomiar**: Whisper i LLM na 1070 Ti oraz na serwerze (CPU i GTX 960). Na podstawie wyników wybierasz typy zadań.

Potem mała usługa w Dockerze (Python, SQLite) z tokenem.
- Stany zadania: `czeka → przydzielone → gotowe | błąd`. Przydział ma dzierżawę z sygnałem życia; po jej wygaśnięciu zadanie wraca. Po 3 prawdziwych błędach: `błąd`.
- Tylko **zdefiniowane typy zadań**, nigdy dowolne polecenia.
- Każdy typ ma regułę CPU: `od razu`, `po N min` albo `nigdy`. CPU serwera bierze zadanie, gdy PC jest w `gra` lub `praca`, nie wstał, trwa noc albo minął czas, z ograniczeniem wątków.
- Serwer budzi PC, gdy czeka zadanie i jest 7:00–23:00. Nie ponawia budzenia w kółko, gdy PC jest zajęty.
- `idle-shutdown.sh` dostaje osobny warunek: nie gasić serwera, gdy zadanie faktycznie się liczy.
- `llm-wake-proxy` pyta najpierw o stan i przy `gra` odmawia od razu, zamiast czekać 300 s.
- **Gotowe:** zadanie przechodzi na GPU; uruchomienie gry w trakcie przenosi je na CPU lub z powrotem do kolejki; restart serwera nie gubi zadań.

### 5. Przycisk w panelu
Na karcie PC: stan (`gra` / `praca` / `wolny` / `śpi`), przełącznik **tryb gry**, przełącznik **węzeł wł./wył.**, liczba zadań w kolejce. „Obudź” i „Uśpij” już istnieją.
- Ręczne „Uśpij/Wyłącz” w stanie `gra` wymaga potwierdzenia.
- „Dobranoc” od 22.12 usypia PC gamingowy (laptop nadal wyłącza). Zostaje: pomijać PC w stanie `gra`.
- **Gotowe:** stan w panelu zmienia się w ≤ 10 s.

## Gdzie będzie kod
`gaming-node`: specyfikacja, instrukcje, skrypt testowy, kolejka i worker. `jarvis`: zmiany w `pc-agent`, panelu i `idle-shutdown.sh`. Każdy etap kończy się Twoim odbiorem; bez commitów i wdrożeń bez zgody.
