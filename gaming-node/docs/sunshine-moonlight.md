# Etap 2: Sunshine (PC) + Moonlight (drugie urządzenie)

Sunshine działa na PC gamingowym i wysyła obraz, Moonlight go odbiera i oddaje sterowanie. Około 20 minut.

## Stan (22.12)
Sunshine `2026.914.233613` i `ViGEmBus` są zainstalowane na PC, zapora zawężona, panel dostępny tylko z PC,
Moonlight zainstalowany na laptopie. Log pokazuje `h264_nvenc` i `hevc_nvenc`, więc
[błąd Pascala z Linuksa](https://github.com/LizardByte/Sunshine/issues/5725) tu nie występuje.
**Zostaje:** hasło do panelu (punkt 2), parowanie (punkt 4) i testy (punkty 5–7).

## 1. Instalacja na PC
PowerShell jako administrator:

```powershell
winget install -e --id LizardByte.Sunshine
winget install -e --id ViGEm.ViGEmBus
```

Uruchom PC ponownie. `ViGEmBus` to sterownik wirtualnego pada (w grach widać pada Xbox 360). Nie jest już
rozwijany; płatna alternatywa nie jest potrzebna, żeby zacząć.

## 2. Zapora i panel Sunshine
Instalator wpuszcza `sunshine.exe` z dowolnego adresu, a Twoja sieć Ethernet ma w Windows profil „publiczny”.
Ogranicz reguły do domu i Tailscale (PowerShell jako administrator):

```powershell
$r = Get-NetFirewallRule -DisplayName 'Sunshine*'
$r | Set-NetFirewallRule -RemoteAddress <LAN_CIDR>,100.64.0.0/10
$r | Get-NetFirewallAddressFilter | Select-Object RemoteAddress
```

Ostatnia linia powinna pokazać oba zakresy. Jeśli nic nie pokaże, reguła ma inną nazwę; napisz mi.
Po aktualizacji Sunshine sprawdź to ponownie. **Nie przekierowuj portów na routerze** i zostaw UPnP wyłączone.

Na PC otwórz `https://localhost:47990` (ostrzeżenie o certyfikacie jest normalne):
1. Ustaw nazwę i hasło do panelu (inne niż do Windows).
2. **Configuration → Network → Web UI Allowed:** `localhost` (panel tylko z samego PC). Zapisz i zastosuj.

## 3. Sprawdzenie kodowania na karcie
W panelu: **Troubleshooting → Logs**, poszukaj `encoder`. Ma być:

```
Found H.264 encoder: h264_nvenc
Found HEVC encoder: hevc_nvenc
```

Jeśli widzisz błędy `nvenc` albo `libx264` (kodowanie procesorem), **zatrzymaj się i wklej mi log**. Nie instaluj
sam starszej wersji: ma znane luki w parowaniu, więc to osobna decyzja.

## 4. Moonlight i parowanie (w domu)
Na laptopie: `winget install -e --id MoonlightGameStreamingProject.Moonlight` (są też wersje na telefon i TV).

1. Moonlight powinien sam znaleźć `gaming`. Jeśli nie: **Add PC** → `<PC_IP>`.
2. Kliknij PC, pojawi się PIN.
3. Na PC w panelu Sunshine: **PIN**, wpisz go i nazwij urządzenie.
4. Uruchom **Desktop** albo **Steam Big Picture**.

Ustawienia na start: 1080p, 60 FPS, 20–30 Mb/s, kodek automatyczny. Najlepiej po kablu albo Wi-Fi 5 GHz.

Skróty w trakcie (`Ctrl+Alt+Shift` + litera): `Q` rozłącz (gra zostaje uruchomiona), `S` statystyki,
`Z` uwolnij mysz i klawiaturę, `X` pełny ekran.

## 5. Poza domem (Tailscale)
W Moonlight: **Add PC** → `<PC_TAILSCALE_IP>`. Potrzebne jest połączenie bezpośrednie: `tailscale ping gaming`
ma pokazać `via <adres IP>`, a nie `via DERP` (przez przekaźnik obraz będzie się zacinał).

## 6. Budzenie przed połączeniem
1. W panelu Jarvisa: **Obudź** przy `gaming`.
2. Po uśpieniu odczekaj ok. 10 s, po wyłączeniu ok. 40 s.
3. Połącz w Moonlight. Jeśli widzisz ekran blokady, wpisz PIN lub hasło przez Moonlight.

„Wake PC” w Moonlight działa tylko w domu, więc poza domem używaj panelu.

## 7. Wyłączony monitor
Sunshine przechwytuje obraz tylko z ekranu, który Windows widzi. „Dobranoc” odcina prąd monitorowi, więc
sprawdź: uśpij PC, **wyłącz monitor z gniazda**, obudź i połącz.
- Obraz jest: nic nie rób.
- Czarny ekran albo błąd przechwytywania: najprościej włożyć w kartę **atrapę HDMI** („HDMI dummy plug”).

## Gotowe, gdy
- [ ] log pokazuje `h264_nvenc` i `hevc_nvenc`,
- [ ] grasz z laptopa w domu, pad działa,
- [ ] grasz przez Tailscale spoza domu (np. z hotspotu telefonu),
- [ ] po wybudzeniu z uśpienia łączysz się bez dotykania PC,
- [ ] wiesz, czy działa z wyłączonym monitorem.

Źródła: [Sunshine: start](https://docs.lizardbyte.dev/projects/sunshine/latest/md_docs_2getting__started.html),
[konfiguracja](https://docs.lizardbyte.dev/projects/sunshine/latest/md_docs_2configuration.html),
[Moonlight: instalacja](https://github.com/moonlight-stream/moonlight-docs/wiki/Setup-Guide).
