# Etap 3: agent węzła (pc-agent 1.3)

Od 23.12 działa **naprawdę** (`NaSucho: false`): na czas gry zatrzymuje `llama-server` i wznawia go po niej.
Kod: repo `jarvis`, `pc-agent/`. Poprzednia wersja: `C:\JarvisAgent\JarvisAgent-1.3.exe.bak`.
Powrót do trybu na sucho: `"Wezel": { "NaSucho": true }` w `C:\JarvisAgent\agent.json` i restart zadania „JARVIS Agent”.

## Log
`C:\JarvisAgent\agent.log`, wpisy `Węzeł:` (zmiany stanu z powodem).

## Sprawdzone na żywo (23.12)
- Gry ze Steama (w tym Euro Truck Simulator 2) dają `-> gra`, po 5 min od wyjścia wraca `praca`.
- Ręczny tryb gry zatrzymuje i wznawia `llama-server`.
- Fałszywy „pełny ekran (zajęty)” po starcie: ignorowany przez pierwszą minutę (do potwierdzenia po restarcie PC).

## Do sprawdzenia przy okazji
- [ ] gra spoza Steama w oknie bez ramek,
- [ ] sesja Moonlight daje `gra`,
- [ ] zwykła praca na pulpicie (przeglądarka, Wallpaper Engine) **nie** daje `gra`; film na pełnym ekranie może.

## Jeszcze nie działa
- Stan `wolny` włączy się dopiero, gdy ktoś zgłosi agentowi, że to on obudził PC (`POST /api/wezel/obudzil`).
  Zrobi to kolejka z etapu 4; wcześniej można to sprawdzić ręcznie z malinki po wybudzeniu.
- Zadania bez uprawnień administratora: etap 4.
- Przełącznik w panelu: etap 5.
