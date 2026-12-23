#!/usr/bin/env python3
"""Test wybudzania PC przez Wake-on-LAN (etap 1) za pośrednictwem HTTP API panelu."""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

DOMYSLNY_PANEL = "http://127.0.0.1:8084"
DOMYSLNY_PC = "gaming"
DOMYSLNY_CSV = "wyniki/wybudzanie.csv"
KOLUMNY_CSV = ["data", "tryb", "proba", "czas_s", "pakiety", "stabilny", "udana", "uwagi"]

KOD_SUKCES = 0
KOD_BLAD = 1
KOD_ODMOWA = 2
_EPS = 1e-9


class BladPanelu(Exception):
    """Błąd komunikacji z panelem lub błąd zwrócony przez API panelu."""


@dataclass
class StanPC:
    """Wynik odczytu stanu PC z panelu."""

    status: str  # "online" | "offline" | "nieznany"
    gpu_obciazenie: Optional[float] = None
    wol: Optional[bool] = None
    szczegoly: str = ""


@dataclass
class WynikProby:
    """Wynik pojedynczej próby wybudzania."""

    data: str
    tryb: str
    proba: int
    czas_s: Optional[float]
    pakiety: int
    stabilny: bool
    udana: bool
    uwagi: str


def czy_pora_nocna_wol(teraz: datetime) -> bool:
    """Zwraca True w godzinach 23:00–7:00 czasu lokalnego (zakaz wysyłania WoL)."""
    return teraz.hour >= 23 or teraz.hour < 7


def czy_zakaz_startu_cyklu(teraz: datetime) -> bool:
    """Zwraca True przed 7:00 lub od 22:45 (zakaz startu nowej próby w trybie cykle)."""
    minuty = teraz.hour * 60 + teraz.minute
    return minuty < 7 * 60 or minuty >= 22 * 60 + 45


def parsuj_stan_pc(dane: Any, pc_id: str) -> StanPC:
    """Zamienia odpowiedź JSON z GET /api/tab/pc na ustandaryzowany StanPC.

    Brak świeżych danych (ok=false, stale=true, brak wpisu) to zawsze 'nieznany',
    nigdy 'offline'.
    """
    if not isinstance(dane, dict):
        return StanPC("nieznany", szczegoly="nieprawidłowy format odpowiedzi JSON")
    if dane.get("stale") is True:
        return StanPC("nieznany", szczegoly="dane panelu oznaczone jako nieświeże (stale)")

    pcs = dane.get("pcs")
    if not isinstance(pcs, dict):
        return StanPC("nieznany", szczegoly="brak sekcji 'pcs' w odpowiedzi panelu")
    if pcs.get("ok") is not True:
        return StanPC("nieznany", szczegoly="panel zgłosił ok=false dla danych PC")
    if pcs.get("stale") is True:
        return StanPC("nieznany", szczegoly="dane sekcji 'pcs' są nieświeże (stale)")

    lista = pcs.get("data")
    if not isinstance(lista, list):
        return StanPC("nieznany", szczegoly="brak listy 'pcs.data'")

    wpis = next((el for el in lista if isinstance(el, dict) and el.get("id") == pc_id), None)
    if wpis is None:
        return StanPC("nieznany", szczegoly=f"nie znaleziono PC '{pc_id}' na liście panelu")
    if wpis.get("stale") is True:
        return StanPC("nieznany", szczegoly=f"dane dla PC '{pc_id}' są nieświeże (stale)")

    online = wpis.get("online")
    wol = wpis.get("wol") if isinstance(wpis.get("wol"), bool) else None

    if online is False:
        err = wpis.get("error")
        szczegoly = str(err) if err else "PC nie odpowiada"
        return StanPC("offline", wol=wol, szczegoly=szczegoly)

    if online is True:
        gpu_obc: Optional[float] = None
        stan = wpis.get("stan")
        if isinstance(stan, dict):
            gpu = stan.get("gpu")
            if isinstance(gpu, dict):
                val = gpu.get("obciazenie")
                if isinstance(val, (int, float)) and not isinstance(val, bool):
                    gpu_obc = float(val)
        return StanPC("online", gpu_obciazenie=gpu_obc, wol=wol)

    return StanPC("nieznany", szczegoly="brak poprawnego pola 'online' w danych PC")


class KlientPanelu:
    """Prosty klient HTTP dla API panelu (wyłącznie biblioteka standardowa)."""

    def __init__(self, bazowy_url: str, token: Optional[str] = None, timeout: float = 10.0) -> None:
        self._bazowy_url = bazowy_url.rstrip("/")
        # Token przechowywany wyłącznie w pamięci; nigdy nie jest logowany ani zapisywany.
        self._token = token if token else None
        self._timeout = timeout

    def _naglowki(self, json_body: bool = False) -> dict[str, str]:
        naglowki: dict[str, str] = {"Accept": "application/json"}
        if json_body:
            naglowki["Content-Type"] = "application/json"
        if self._token:
            naglowki["X-Panel-Token"] = self._token
        return naglowki

    def pobierz_stan(self, pc_id: str) -> StanPC:
        url = f"{self._bazowy_url}/api/tab/pc"
        req = urllib.request.Request(url, headers=self._naglowki(json_body=False), method="GET")
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                if resp.status < 200 or resp.status >= 300:
                    return StanPC("nieznany", szczegoly=f"kod HTTP {resp.status}")
                surowe = resp.read()
        except urllib.error.HTTPError as exc:
            return StanPC("nieznany", szczegoly=f"błąd HTTP {exc.code} przy odczycie stanu")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return StanPC("nieznany", szczegoly=f"błąd połączenia z panelem: {exc}")

        try:
            dane = json.loads(surowe.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return StanPC("nieznany", szczegoly=f"niepoprawny JSON z panelu: {exc}")

        return parsuj_stan_pc(dane, pc_id)

    def wyslij_post(self, sciezka: str) -> None:
        url = f"{self._bazowy_url}{sciezka}"
        req = urllib.request.Request(
            url,
            data=b"{}",
            headers=self._naglowki(json_body=True),
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                if resp.status < 200 or resp.status >= 300:
                    raise BladPanelu(f"panel zwrócił kod HTTP {resp.status} dla {sciezka}")
                tresc = resp.read()
        except urllib.error.HTTPError as exc:
            raise BladPanelu(f"błąd HTTP {exc.code} dla POST {sciezka}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise BladPanelu(f"błąd połączenia przy POST {sciezka}: {exc}") from None

        if tresc.strip():
            try:
                odp = json.loads(tresc.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return
            if isinstance(odp, dict) and odp.get("ok") is False:
                powod = odp.get("error") or odp.get("message") or "ok=false"
                raise BladPanelu(f"panel odrzucił POST {sciezka}: {powod}")

    def wyslij_wol(self, pc_id: str) -> None:
        self.wyslij_post(f"/api/pc/{urllib.parse.quote(pc_id, safe='')}/wol")

    def wyslij_zasilanie(self, pc_id: str, akcja: str) -> None:
        self.wyslij_post(f"/api/pc/{urllib.parse.quote(pc_id, safe='')}/zasilanie/{akcja}")


def zapisz_wiersz_csv(sciezka: Path, wynik: WynikProby) -> None:
    """Dopisuje pojedynczy wynik do pliku CSV (tworzy katalog i nagłówek tylko raz)."""
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    plik_pusty = not sciezka.exists() or sciezka.stat().st_size == 0
    with sciezka.open("a", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        if plik_pusty:
            writer.writerow(KOLUMNY_CSV)
        writer.writerow(
            [
                wynik.data,
                wynik.tryb,
                wynik.proba,
                f"{wynik.czas_s:.2f}" if wynik.czas_s is not None else "",
                wynik.pakiety,
                "tak" if wynik.stabilny else "nie",
                "tak" if wynik.udana else "nie",
                wynik.uwagi,
            ]
        )
        f.flush()


def wypisz_podsumowanie(wyniki: Sequence[WynikProby]) -> None:
    """Wypisuje zwięzłe podsumowanie serii prób."""
    wszystkie = len(wyniki)
    udane = sum(1 for w in wyniki if w.udana)
    czasy = [w.czas_s for w in wyniki if w.czas_s is not None]
    print(f"\nPodsumowanie: udane {udane}/{wszystkie}")
    if czasy:
        sredni = sum(czasy) / len(czasy)
        print(f"Czas wybudzania [s]: min={min(czasy):.2f}, średni={sredni:.2f}, maks={max(czasy):.2f}")
    else:
        print("Czas wybudzania [s]: brak udanych pomiarów")


def wypisz_co_sprawdzic(powod: str) -> None:
    """Wypisuje wskazówki diagnostyczne po błędzie próby."""
    print(f"[PRZERWANO] {powod}")
    print("Co sprawdzić przed kolejnym testem:")
    print("  1. Czy panel działa i poprawnie komunikuje się z PC (GET /api/tab/pc).")
    print("  2. BIOS PC: 'PCIE Devices Power On' = Enabled, ErP / Deep Sleep = Disabled.")
    print("  3. Windows: Fast Startup wyłączone (HiberbootEnabled = 0) oraz Wake on Magic Packet włączone.")
    print("  4. Jeśli PC sam zasnął po ~2 min: ustawienie Windows 'System unattended sleep timeout'.")


class KontekstWykonania:
    """Skupia zależności czasowe i śledzenie bieżącego stanu PC (do obsługi Ctrl+C)."""

    def __init__(
        self,
        klient: KlientPanelu,
        pc_id: str,
        csv_sciezka: Path,
        now_fn: Callable[[], datetime],
        monotonic_fn: Callable[[], float],
        sleep_fn: Callable[[float], None],
    ) -> None:
        self.klient = klient
        self.pc_id = pc_id
        self.csv_sciezka = csv_sciezka
        self.now_fn = now_fn
        self.monotonic_fn = monotonic_fn
        self.sleep_fn = sleep_fn
        self.stan_roboczy = "nieznany (nie odpytano jeszcze panelu)"

    def znacznik_czasu(self) -> str:
        return self.now_fn().strftime("%Y-%m-%dT%H:%M:%S")


def czekaj_na_offline(
    ctx: KontekstWykonania,
    limit_s: float,
    co_odczyt_s: float,
) -> bool:
    """Czeka, aż panel zgłosi jednoznaczny stan 'offline' (ignorując 'nieznany')."""
    koniec = ctx.monotonic_fn() + limit_s
    while True:
        stan = ctx.klient.pobierz_stan(ctx.pc_id)
        if stan.status == "offline":
            ctx.stan_roboczy = "offline"
            return True
        if stan.status == "nieznany":
            print(f"  [uwaga] Stan nieznany podczas czekania na offline ({stan.szczegoly}); czekam dalej...")
        pozostalo = koniec - ctx.monotonic_fn()
        if pozostalo <= _EPS:
            return False
        ctx.sleep_fn(min(co_odczyt_s, pozostalo))


def wybudz_i_sprawdz(
    ctx: KontekstWykonania,
    tryb: str,
    proba: int,
    *,
    interwal_wol: float,
    limit_wol: float,
    prog_sukcesu: float,
    stabilnosc: float,
    co_stabilnosc: float,
    co_odczyt: float,
    opis_uwag: str = "",
) -> tuple[Optional[WynikProby], int]:
    """Wysyła WoL, mierzy czas wybudzenia i sprawdza stabilność.

    Zwraca parę (WynikProby lub None przy odmowie nocnej przed 1. pakietem, kod_wyjscia).
    """
    if czy_pora_nocna_wol(ctx.now_fn()):
        print("[ODMOWA] Pora nocna (23:00–7:00) — nie wysyłam pakietu WoL.")
        return None, KOD_ODMOWA

    start = ctx.monotonic_fn()
    pakiety = 0
    uwagi_lista = [opis_uwag] if opis_uwag else []

    def dodaj_uwage(tekst: str) -> str:
        elementy = [*uwagi_lista, tekst] if tekst else list(uwagi_lista)
        return "; ".join(e for e in elementy if e)

    try:
        ctx.klient.wyslij_wol(ctx.pc_id)
        pakiety = 1
        ostatni_wol = start
        ctx.stan_roboczy = "wysłano WoL (oczekiwanie na wybudzenie)"
        print(f"  Wysłano pakiet WoL #{pakiety}...")
    except BladPanelu as exc:
        wynik = WynikProby(
            data=ctx.znacznik_czasu(),
            tryb=tryb,
            proba=proba,
            czas_s=None,
            pakiety=0,
            stabilny=False,
            udana=False,
            uwagi=dodaj_uwage(f"błąd panelu przy WoL: {exc}"),
        )
        zapisz_wiersz_csv(ctx.csv_sciezka, wynik)
        wypisz_co_sprawdzic(f"Błąd panelu przy wysyłaniu WoL: {exc}")
        return wynik, KOD_BLAD

    czas_wybudzenia: Optional[float] = None
    koniec = start + limit_wol
    nastepny_wol = ostatni_wol + interwal_wol
    while True:
        stan = ctx.klient.pobierz_stan(ctx.pc_id)
        teraz_m = ctx.monotonic_fn()
        if stan.status == "online":
            czas_wybudzenia = max(0.0, teraz_m - start)
            ctx.stan_roboczy = "online (okno stabilności)"
            print(f"  PC online po {czas_wybudzenia:.2f} s (pakiety WoL: {pakiety}).")
            break

        if koniec - teraz_m <= _EPS:
            break

        if nastepny_wol - teraz_m <= _EPS:
            if czy_pora_nocna_wol(ctx.now_fn()):
                wynik = WynikProby(
                    data=ctx.znacznik_czasu(),
                    tryb=tryb,
                    proba=proba,
                    czas_s=None,
                    pakiety=pakiety,
                    stabilny=False,
                    udana=False,
                    uwagi=dodaj_uwage("przerwano ponawianie WoL — nastała pora nocna"),
                )
                zapisz_wiersz_csv(ctx.csv_sciezka, wynik)
                print("[ODMOWA] Nastała pora nocna (23:00–7:00) — przerwano ponawianie WoL.")
                return wynik, KOD_ODMOWA
            try:
                ctx.klient.wyslij_wol(ctx.pc_id)
                pakiety += 1
                nastepny_wol = ctx.monotonic_fn() + interwal_wol
                print(f"  Ponowiono pakiet WoL #{pakiety}...")
            except BladPanelu as exc:
                wynik = WynikProby(
                    data=ctx.znacznik_czasu(),
                    tryb=tryb,
                    proba=proba,
                    czas_s=None,
                    pakiety=pakiety,
                    stabilny=False,
                    udana=False,
                    uwagi=dodaj_uwage(f"błąd panelu przy ponowieniu WoL: {exc}"),
                )
                zapisz_wiersz_csv(ctx.csv_sciezka, wynik)
                wypisz_co_sprawdzic(f"Błąd panelu przy ponowieniu WoL: {exc}")
                return wynik, KOD_BLAD

        teraz_m = ctx.monotonic_fn()
        do_konca = koniec - teraz_m
        do_wol = nastepny_wol - teraz_m
        if do_konca <= _EPS:
            break
        pauza = min(co_odczyt, do_konca, do_wol)
        if pauza > _EPS:
            ctx.sleep_fn(pauza)

    if czas_wybudzenia is None:
        ctx.stan_roboczy = "offline (brak wybudzenia po WoL)"
        wynik = WynikProby(
            data=ctx.znacznik_czasu(),
            tryb=tryb,
            proba=proba,
            czas_s=None,
            pakiety=pakiety,
            stabilny=False,
            udana=False,
            uwagi=dodaj_uwage(f"brak wybudzenia w limicie {limit_wol:.0f} s"),
        )
        zapisz_wiersz_csv(ctx.csv_sciezka, wynik)
        wypisz_co_sprawdzic(f"PC nie wybudził się w limicie {limit_wol:.0f} s (wysłano {pakiety} pakietów WoL).")
        return wynik, KOD_BLAD

    # Okno stabilności: sprawdzamy, czy PC sam nie zasnął.
    stabilny = True
    uwaga_stab = ""
    if stabilnosc > 0:
        print(f"  Sprawdzanie stabilności przez {stabilnosc:.1f} s (co {co_stabilnosc:.1f} s)...")
        start_stab = ctx.monotonic_fn()
        koniec_stab = start_stab + stabilnosc
        while True:
            pozostalo_stab = koniec_stab - ctx.monotonic_fn()
            if pozostalo_stab <= _EPS:
                break
            ctx.sleep_fn(min(co_stabilnosc, pozostalo_stab))
            stan = ctx.klient.pobierz_stan(ctx.pc_id)
            if stan.status == "offline":
                stabilny = False
                po_ilu = ctx.monotonic_fn() - start_stab
                ctx.stan_roboczy = "offline (PC sam zasnął w oknie stabilności)"
                uwaga_stab = f"PC sam zasnął w oknie stabilności po {po_ilu:.1f} s"
                break
            if stan.status == "nieznany":
                print(f"  [uwaga] Stan nieznany w oknie stabilności ({stan.szczegoly}); kontynuuję obserwację.")

    przekroczony_czas = czas_wybudzenia > prog_sukcesu
    if przekroczony_czas:
        uwaga_czas = f"czas wybudzenia {czas_wybudzenia:.1f} s > limit sukcesu {prog_sukcesu:.0f} s"
        uwaga_koncowa = "; ".join(x for x in (uwaga_czas, uwaga_stab) if x)
    else:
        uwaga_koncowa = uwaga_stab

    udana = (not przekroczony_czas) and stabilny
    if udana:
        ctx.stan_roboczy = "online (stabilny)"

    wynik = WynikProby(
        data=ctx.znacznik_czasu(),
        tryb=tryb,
        proba=proba,
        czas_s=czas_wybudzenia,
        pakiety=pakiety,
        stabilny=stabilny,
        udana=udana,
        uwagi=dodaj_uwage(uwaga_koncowa),
    )
    zapisz_wiersz_csv(ctx.csv_sciezka, wynik)

    if not udana:
        wypisz_co_sprawdzic(uwaga_koncowa or "Próba nieudana.")
        return wynik, KOD_BLAD
    return wynik, KOD_SUKCES


def wykonaj_cykle(ctx: KontekstWykonania, args: argparse.Namespace) -> int:
    """Realizuje podkomendę 'cykle'."""
    if not args.potwierdzam:
        akcja_txt = "uśpiony" if args.tryb == "uspij" else "wyłączony"
        print(
            f"[ODMOWA] PC '{ctx.pc_id}' zostanie {akcja_txt} ({args.proby} razy). "
            "Aby uruchomić test, dodaj flagę --potwierdzam (upewnij się, że nikt nie używa PC)."
        )
        return KOD_ODMOWA

    if args.proby < 1:
        print("[ODMOWA] Liczba prób (--proby) musi być >= 1.")
        return KOD_ODMOWA

    wyniki: list[WynikProby] = []
    kod_wyjscia = KOD_SUKCES

    for proba in range(1, args.proby + 1):
        teraz = ctx.now_fn()
        if czy_zakaz_startu_cyklu(teraz):
            print(
                f"[ODMOWA] Godzina {teraz.strftime('%H:%M')} — nie rozpoczynam próby {proba}/{args.proby} "
                "przed 7:00 ani od 22:45."
            )
            kod_wyjscia = KOD_ODMOWA
            break

        print(f"\n=== Próba {proba}/{args.proby} (tryb: {args.tryb}) ===")
        stan = ctx.klient.pobierz_stan(ctx.pc_id)
        ctx.stan_roboczy = stan.status

        if stan.status != "online":
            print(
                f"[ODMOWA] Oczekiwano świeżego stanu 'online', a otrzymano '{stan.status}' "
                f"({stan.szczegoly}). Przerywam dla bezpieczeństwa — nie wysyłam poleceń zasilania."
            )
            kod_wyjscia = KOD_ODMOWA
            break

        if stan.gpu_obciazenie is None:
            if not args.pomin_gpu:
                print(
                    "[ODMOWA] Brak odczytu obciążenia GPU (stan.gpu.obciazenie) — "
                    "w razie wątpliwości zakładam, że PC jest zajęty. Użyj --pomin-gpu, aby pominąć."
                )
                kod_wyjscia = KOD_ODMOWA
                break
            print("  [uwaga] Brak odczytu obciążenia GPU, ale podano --pomin-gpu — kontynuuję.")
        elif stan.gpu_obciazenie > args.prog_gpu:
            print(
                f"[ODMOWA] Karta GPU jest zajęta ({stan.gpu_obciazenie:.1f}% > {args.prog_gpu:.0f}%). "
                "Ktoś używa PC — przerywam całą serię bez wysyłania poleceń."
            )
            kod_wyjscia = KOD_ODMOWA
            break

        try:
            ctx.klient.wyslij_zasilanie(ctx.pc_id, args.tryb)
            ctx.stan_roboczy = f"wysłano polecenie '{args.tryb}' (PC w trakcie przechodzenia w offline)"
            print(f"  Wysłano polecenie zasilania: {args.tryb}. Czekam na stan offline (limit {args.limit_offline:.0f} s)...")
        except BladPanelu as exc:
            wynik = WynikProby(
                data=ctx.znacznik_czasu(),
                tryb=args.tryb,
                proba=proba,
                czas_s=None,
                pakiety=0,
                stabilny=False,
                udana=False,
                uwagi=f"błąd panelu przy poleceniu {args.tryb}: {exc}",
            )
            zapisz_wiersz_csv(ctx.csv_sciezka, wynik)
            wyniki.append(wynik)
            wypisz_co_sprawdzic(f"Błąd panelu przy wysyłaniu polecenia {args.tryb}: {exc}")
            kod_wyjscia = KOD_BLAD
            break

        if not czekaj_na_offline(ctx, args.limit_offline, args.co_odczyt):
            wynik = WynikProby(
                data=ctx.znacznik_czasu(),
                tryb=args.tryb,
                proba=proba,
                czas_s=None,
                pakiety=0,
                stabilny=False,
                udana=False,
                uwagi=f"PC nie przeszedł w stan offline w limicie {args.limit_offline:.0f} s",
            )
            zapisz_wiersz_csv(ctx.csv_sciezka, wynik)
            wyniki.append(wynik)
            wypisz_co_sprawdzic(f"PC nie przeszedł w stan offline w limicie {args.limit_offline:.0f} s.")
            kod_wyjscia = KOD_BLAD
            break

        print(f"  PC offline. Odczekuję {args.odstep_przed_wol:.1f} s na dokończenie procesu...")
        if args.odstep_przed_wol > 0:
            ctx.sleep_fn(args.odstep_przed_wol)

        wynik, kod_proby = wybudz_i_sprawdz(
            ctx,
            args.tryb,
            proba,
            interwal_wol=args.interwal_wol,
            limit_wol=args.limit_wol,
            prog_sukcesu=args.prog_sukcesu,
            stabilnosc=args.stabilnosc,
            co_stabilnosc=args.co_stabilnosc,
            co_odczyt=args.co_odczyt,
        )
        if wynik is not None:
            wyniki.append(wynik)
        if kod_proby != KOD_SUKCES:
            kod_wyjscia = kod_proby
            break

    if wyniki:
        wypisz_podsumowanie(wyniki)
    return kod_wyjscia


def wykonaj_budzenie(ctx: KontekstWykonania, args: argparse.Namespace) -> int:
    """Realizuje podkomendę 'budzenie' (pojedyncza próba na PC, który już jest offline)."""
    teraz = ctx.now_fn()
    if czy_pora_nocna_wol(teraz):
        print(f"[ODMOWA] Godzina {teraz.strftime('%H:%M')} (pora nocna 23:00–7:00) — nie wysyłam WoL.")
        return KOD_ODMOWA

    stan = ctx.klient.pobierz_stan(ctx.pc_id)
    ctx.stan_roboczy = stan.status
    if stan.status != "offline":
        print(
            f"[ODMOWA] Podkomenda 'budzenie' wymaga stanu 'offline', a obecny stan to '{stan.status}' "
            f"({stan.szczegoly}). Nie wysyłam WoL."
        )
        return KOD_ODMOWA

    opis = args.opis or ""
    print(f"=== Pojedyncze wybudzenie PC '{ctx.pc_id}'" + (f" ({opis})" if opis else "") + " ===")
    wynik, kod = wybudz_i_sprawdz(
        ctx,
        "budzenie",
        1,
        interwal_wol=args.interwal_wol,
        limit_wol=args.limit_wol,
        prog_sukcesu=args.prog_sukcesu,
        stabilnosc=args.stabilnosc,
        co_stabilnosc=args.co_stabilnosc,
        co_odczyt=args.co_odczyt,
        opis_uwag=opis,
    )
    if wynik is not None:
        wypisz_podsumowanie([wynik])
    return kod


def wykonaj_obserwuj(ctx: KontekstWykonania, args: argparse.Namespace) -> int:
    """Realizuje podkomendę 'obserwuj' (pasywne wykrywanie samoczynnych wybudzeń)."""
    czas_calkowity = max(0.0, args.godziny * 3600.0)
    print(
        f"=== Obserwacja PC '{ctx.pc_id}' przez {args.godziny:g} h (co {args.co:g} s) — "
        "tryb pasywny (bez wysyłania poleceń) ==="
    )

    koniec = ctx.monotonic_fn() + czas_calkowity
    ostatni_znany: Optional[str] = None
    wybudzenia = 0

    while True:
        stan = ctx.klient.pobierz_stan(ctx.pc_id)
        ts = ctx.znacznik_czasu()

        if stan.status == "nieznany":
            print(f"[{ts}] Stan nieznany ({stan.szczegoly}) — pomijam zmianę stanu.")
        else:
            ctx.stan_roboczy = stan.status
            if ostatni_znany is None:
                print(f"[{ts}] Stan początkowy PC: {stan.status}.")
            elif ostatni_znany == "offline" and stan.status == "online":
                wybudzenia += 1
                print(f"[{ts}] [WYKRYTO] Samoczynne wybudzenie #{wybudzenia}: offline -> online!")
            elif ostatni_znany == "online" and stan.status == "offline":
                print(f"[{ts}] Zmiana stanu: online -> offline.")
            ostatni_znany = stan.status

        pozostalo = koniec - ctx.monotonic_fn()
        if pozostalo <= _EPS:
            break
        ctx.sleep_fn(min(args.co, pozostalo))

    print(f"\nPodsumowanie obserwacji: samoczynne wybudzenia = {wybudzenia}")
    return KOD_SUKCES if wybudzenia == 0 else KOD_BLAD


def zbuduj_parser() -> argparse.ArgumentParser:
    """Tworzy parser argumentów CLI z opcjami wspólnymi dostępnymi przed i po podkomendzie."""
    def dodaj_wspolne(p: argparse.ArgumentParser, domyslne: bool) -> None:
        def d(val: Any) -> Any:
            return val if domyslne else argparse.SUPPRESS

        p.add_argument("--panel", default=d(DOMYSLNY_PANEL), help=f"Adres URL panelu (domyślnie {DOMYSLNY_PANEL})")
        p.add_argument("--pc", default=d(DOMYSLNY_PC), help=f"Identyfikator PC w panelu (domyślnie {DOMYSLNY_PC})")
        p.add_argument("--csv", default=d(DOMYSLNY_CSV), help=f"Plik wynikowy CSV (domyślnie {DOMYSLNY_CSV})")
        p.add_argument("--limit-offline", type=float, default=d(90.0), help="Limit czekania na offline [s] (domyślnie 90)")
        p.add_argument("--odstep-przed-wol", type=float, default=d(60.0), help="Przerwa po offline przed WoL [s] (domyślnie 60)")
        p.add_argument("--interwal-wol", type=float, default=d(30.0), help="Odstęp ponawiania WoL [s] (domyślnie 30)")
        p.add_argument("--limit-wol", type=float, default=d(300.0), help="Całkowity limit czekania na wybudzenie [s] (domyślnie 300)")
        p.add_argument("--prog-sukcesu", type=float, default=d(180.0), help="Maksymalny czas wybudzenia dla sukcesu [s] (domyślnie 180)")
        p.add_argument("--stabilnosc", type=float, default=d(300.0), help="Okno sprawdzania stabilności [s] (domyślnie 300)")
        p.add_argument("--co-stabilnosc", type=float, default=d(30.0), help="Odstęp sprawdzeń stabilności [s] (domyślnie 30)")
        p.add_argument("--co-odczyt", type=float, default=d(2.0), help="Odstęp odpytywania stanu podczas czekania [s] (domyślnie 2)")
        p.add_argument("--limit-http", type=float, default=d(10.0), help="Timeout pojedynczego zapytania HTTP [s] (domyślnie 10)")
        p.add_argument("--prog-gpu", type=float, default=d(30.0), help="Maks. dopuszczalne obciążenie GPU [%%] (domyślnie 30)")

    parser = argparse.ArgumentParser(
        prog="test_wybudzania.py",
        description="Test wybudzania PC przez WoL za pośrednictwem HTTP API panelu.",
    )
    dodaj_wspolne(parser, domyslne=True)

    wspolny_rodzic = argparse.ArgumentParser(add_help=False)
    dodaj_wspolne(wspolny_rodzic, domyslne=False)

    sub = parser.add_subparsers(dest="komenda", required=True)

    p_cykle = sub.add_parser("cykle", parents=[wspolny_rodzic], help="Seria cykli uśpij/wyłącz + WoL + stabilność")
    p_cykle.add_argument("--tryb", choices=["uspij", "wylacz"], required=True, help="Polecenie zasilania: uspij lub wylacz")
    p_cykle.add_argument("--proby", type=int, default=5, help="Liczba prób w serii (domyślnie 5)")
    p_cykle.add_argument("--potwierdzam", action="store_true", help="Potwierdzenie, że PC zostanie uśpiony/wyłączony")
    p_cykle.add_argument("--pomin-gpu", action="store_true", help="Pozwól kontynuować, gdy brak odczytu obciążenia GPU")

    p_budzenie = sub.add_parser("budzenie", parents=[wspolny_rodzic], help="Pojedyncze wybudzenie PC, który już śpi")
    p_budzenie.add_argument("--opis", default="", help="Opis próby zapisywany w kolumnie uwagi CSV")

    p_obs = sub.add_parser("obserwuj", parents=[wspolny_rodzic], help="Pasywna obserwacja samoczynnych wybudzeń")
    p_obs.add_argument("--godziny", type=float, default=24.0, help="Czas trwania obserwacji w godzinach (domyślnie 24)")
    p_obs.add_argument("--co", type=float, default=60.0, help="Odstęp między sprawdzeniami [s] (domyślnie 60)")

    return parser


def main(
    argv: Optional[Sequence[str]] = None,
    *,
    now_fn: Callable[[], datetime] = datetime.now,
    monotonic_fn: Callable[[], float] = time.monotonic,
    sleep_fn: Callable[[float], None] = time.sleep,
    env: Optional[Mapping[str, str]] = None,
) -> int:
    """Punkt wejścia programu (z możliwością wstrzyknięcia zegara i środowiska w testach)."""
    parser = zbuduj_parser()
    args = parser.parse_args(argv)

    srodowisko = os.environ if env is None else env
    token = srodowisko.get("PANEL_TOKEN")
    klient = KlientPanelu(args.panel, token=token, timeout=args.limit_http)
    ctx = KontekstWykonania(
        klient=klient,
        pc_id=args.pc,
        csv_sciezka=Path(args.csv),
        now_fn=now_fn,
        monotonic_fn=monotonic_fn,
        sleep_fn=sleep_fn,
    )

    try:
        if args.komenda == "cykle":
            return wykonaj_cykle(ctx, args)
        if args.komenda == "budzenie":
            return wykonaj_budzenie(ctx, args)
        if args.komenda == "obserwuj":
            return wykonaj_obserwuj(ctx, args)
        return KOD_ODMOWA
    except KeyboardInterrupt:
        print(f"\n[PRZERWANO] Otrzymano Ctrl+C. Ostatni znany stan PC '{ctx.pc_id}': {ctx.stan_roboczy}.")
        return KOD_BLAD


if __name__ == "__main__":
    sys.exit(main())
