# Etap 1: Test wybudzania PC przez Wake-on-LAN

Krótka instrukcja weryfikacji niezawodnego wybudzania PC `gaming` przez panel HTTP na Raspberry Pi.

> **Ważne:** Nie uruchamiaj testów `cykle`, gdy korzystasz z PC! Skrypt usypia i wyłącza komputer (ma wprawdzie zabezpieczenie na obciążenie GPU > 30% oraz ciszę nocną 23:00–7:00, ale traktuj je wyłącznie jako bezpiecznik).

---

## Krok 1: Preflight na PC gamingowym (tylko odczyt)

Skopiuj skrypt z laptopa (PC musi być włączony):

```powershell
scp scripts/wake-preflight.ps1 <PC_USER>@<PC_IP>:
```

Potem na PC, w PowerShell **jako administrator** (bez tego `powercfg /lastwake` może odmówić); skrypt niczego nie zmienia:

```powershell
powershell -ExecutionPolicy Bypass -File $HOME\wake-preflight.ps1
```

Czego szukać w wyniku:
- **`powercfg /a`**: dostępny stan uśpienia (S3 Standby lub Modern Standby S0) bez nieoczekiwanych blokad.
- **`powercfg /devicequery wake_armed`**: powinna tam być **tylko karta sieciowa (Ethernet)** — **mysz i klawiatura NIE powinny** znajdować się na liście (częsta przyczyna samoczynnych wybudzeń).
- **`HiberbootEnabled`**: musi wynosić **`0`** (Fast Startup / Szybkie uruchamianie wyłączone — przy `1` wybudzanie po wyłączeniu często nie działa).
- **`AutoAdminLogon`**: informacyjnie (czy system loguje się automatycznie; skrypt nigdy nie odczytuje hasła).
- **Fizyczne karty sieciowe i `Get-NetAdapterPowerManagement`**: `WakeOnMagicPacket = Enabled` na karcie fizycznej; zanotuj jej adres MAC.
- **Sterownik GPU (`Win32_VideoController`)**: zanotuj wersję sterownika jako punkt odniesienia.

---

## Krok 2: Skopiowanie skryptu na Raspberry Pi i uruchomienie testów

Skopiuj `scripts/test_wybudzania.py` na Raspberry Pi (np. przez `scp`, jeśli repozytorium nie jest tam jeszcze sklonowane):

```bash
scp scripts/test_wybudzania.py <PI_USER>@<PI_IP>:~/test_wybudzania.py
```

Jeśli panel wymaga tokena uwierzytelniającego, wyeksportuj go w bieżącej powłoce (nie zapisuj go w skryptach ani w logach):

```bash
export PANEL_TOKEN="<twój_token>"
```

Domyślnie skrypt łączy się z `http://127.0.0.1:8084` (można zmienić przez `--panel`). Wyniki dopisują się automatycznie do `wyniki/wybudzanie.csv`.

### 2.1. Seria uśpij (5 prób)
```bash
python3 test_wybudzania.py cykle --tryb uspij --proby 5 --potwierdzam
```

### 2.2. Seria wyłącz (5 prób)
```bash
python3 test_wybudzania.py cykle --tryb wylacz --proby 5 --potwierdzam
```

### 2.3. Próby „po całej nocy” dla obu trybów
1. **Tryb uśpij:** wieczorem uśpij PC normalnie przez panel (lub system). Następnego dnia **rano po 7:00** uruchom na Pi:
   ```bash
   python3 test_wybudzania.py budzenie --opis "po nocy (uspij)"
   ```
2. **Tryb wyłącz:** kolejnego wieczoru wyłącz PC. Następnego dnia **rano po 7:00** uruchom na Pi:
   ```bash
   python3 test_wybudzania.py budzenie --opis "po nocy (wylacz)"
   ```

### 2.4. Obserwacja dobowa (samoczynne wybudzenia)
Gdy PC jest uśpiony lub wyłączony i nikt z niego nie korzysta, uruchom pasywną obserwację na 24 godziny (skrypt nic nie wysyła):

```bash
nohup python3 -u test_wybudzania.py obserwuj --godziny 24 > obserwacja.log 2>&1 &
# po dobie:
tail obserwacja.log
```

### Podgląd wyników
Wszystkie próby (`cykle` i `budzenie`) zapisują się od razu po zakończeniu każdej próby do pliku CSV:

```bash
cat wyniki/wybudzanie.csv
```

---

## Krok 3: Kryteria „gotowe” (zaliczenie etapu 1)

Etap 1 uznajemy za zaliczony, gdy spełnione są wszystkie poniższe warunki:
- **6/6 udanych prób dla trybu `uspij`** (5 w serii + 1 po całej nocy),
- **6/6 udanych prób dla trybu `wylacz`** (5 w serii + 1 po całej nocy),
- **czas wybudzenia < 3 min (<= 180 s)** w każdej próbie,
- **PC pozostaje stabilny przez całe okno 5 min** po wybudzeniu (sam nie zasypia),
- **0 samoczynnych wybudzeń** w trakcie 24-godzinnej obserwacji (`obserwuj --godziny 24`).

---

## Krok 4: Co robić przy porażce

Skrypt celowo przerywa serię przy pierwszej nieudanej próbie — nie ponawiaj testów w ciemno przed sprawdzeniem przyczyny.

> **Uwaga:** Przerwanie serii z komunikatem **„PC sam zasnął w oknie stabilności”** to bardzo ważny wynik diagnostyczny! Windows po wybudzeniu przez sieć (bez ruchu myszy/klawiatury) potrafi automatycznie uśpić się z powrotem po ok. **2 minutach** (ustawienie *System unattended sleep timeout*).

Lista rzeczy do sprawdzenia w razie problemów:
1. **BIOS / UEFI:**
   - `PCIE Devices Power On` (lub `Power On By PCI-E` / `Resume by PCI-E Device`) = **Enabled**,
   - **ErP / ErP Ready / Deep Sleep** = **Disabled** (wyłączone, inaczej płyta odcina zasilanie karty sieciowej po wyłączeniu PC).
2. **Windows:**
   - **Fast Startup (Szybkie uruchamianie)** = **Wyłączone** (`HiberbootEnabled = 0`),
   - w razie samoczynnych wybudzeń: odznacz *Zezwalaj temu urządzeniu na wznawianie pracy komputera* dla myszy/klawiatury w Menedżerze urządzeń (sprawdź ponownie `powercfg /devicequery wake_armed` oraz `powercfg /lastwake`),
   - jeśli PC sam zasypia po ~2 min od WoL: zwiększ lub wyłącz *System unattended sleep timeout* w planie zasilania Windows.
3. **Karta sieciowa (zwłaszcza Realtek):**
   - w zaawansowanych właściwościach sterownika karty wyłącz **Power Saving Mode** (Oszczędzanie energii) oraz **Energy-Efficient Ethernet (EEE)**,
   - upewnij się, że **Wake on Magic Packet** oraz **Shutdown Wake-On-Lan** są ustawione na **Enabled**.
