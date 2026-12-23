# Etap 1: wyniki (2026-12-22)

## Uśpienie (S3): 5/5
| Próba | 1 | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|
| Od pakietu do odpowiedzi agenta [s] | 7,7 | 9,4 | 6,9 | 8,2 | 8,2 |

Każda próba: jeden pakiet, PC nie zasnął ponownie przez 5 min.

## Wyłączenie (S5): 0/1 (agent nie wstał)
Sam WoL zadziałał: PC wyłączony o 14:44:34 uruchomił się o 14:45:46, około 15 s po pierwszym pakiecie. Agent nie
wystartował, bo nikt się nie zalogował (auto-logon wyłączony, a zadanie „JARVIS Agent” startuje przy logowaniu).
Zadanie `llama-server` startuje przy starcie systemu i wstało. Serię przerwano po pierwszej próbie.

## Wyłączenie (S5) po włączeniu auto-logonu: 5/5
| Próba | 1 | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|
| Od pierwszego pakietu do odpowiedzi agenta [s] | 39,8 | 38,1 | 38,1 | 39,4 | 39,7 |

PC nie zasnął przez 5 min. „2 pakiety” w CSV to ponowienie po 30 s, gdy system jeszcze się uruchamiał.

## Ustawienia PC
- Dostępne S3 i hibernacja, Fast Startup wyłączony, `WakeOnMagicPacket` włączony.
- `wake_armed`: karta sieciowa, **mysz i dwie klawiatury** (ryzyko przypadkowych wybudzeń; niezmienione).
- Po wybudzeniu przez WoL `powercfg /lastwake` pokazuje „Power Button”, więc nie nadaje się do rozpoznania, kto obudził PC.

## Zostało
- Próba po całej nocy (z uśpienia i z wyłączenia) i 24 h obserwacji samoczynnych wybudzeń.

## Decyzje (22.12)
„Dobranoc” usypia PC gamingowy (wdrożone na malince) i włączamy auto-logon. Mysz i klawiatury zostają w `wake_armed`.
