"""Rdzeń kolejki zadań GPU: stan w SQLite, dzierżawy, reguły CPU i pory nocnej.

Moduł nie używa HTTP i przyjmuje wstrzykiwany zegar, dzięki czemu cała logika
jest deterministycznie testowalna.
"""

from __future__ import annotations

import logging
import os
import re
import secrets
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

logger = logging.getLogger(__name__)

DOZWOLONE_TYPY = ("transkrypcja", "napisy")
DOZWOLONE_STANY = ("czeka", "przydzielone", "gotowe", "blad")
DOZWOLENI_WORKERZY = ("pc", "cpu")

DOMYSLNA_DZIERZAWA_S = 60.0
DOMYSLNE_MAX_PROB = 3
DOMYSLNE_CPU_PO_MIN: dict[str, Optional[float]] = {
    "transkrypcja": 30.0,
    "napisy": 360.0,
}

_WZORZEC_JEZYKA = re.compile(r"^[a-z]{2,3}$")


class BladKolejki(Exception):
    """Bazowy błąd operacji na kolejce."""


class BladWalidacji(BladKolejki):
    """Nieprawidłowe dane wejściowe (np. zły typ, ścieżka poza MEDIA_ROOT, zły język)."""


class BrakZadania(BladKolejki):
    """Nie znaleziono zadania o podanym identyfikatorze."""


class KonfliktPrzydzialu(BladKolejki):
    """Nieaktualny lub niezgodny identyfikator przydziału (HTTP 409)."""


class BrakWyniku(BladKolejki):
    """Zadanie nie ma jeszcze gotowego wyniku (HTTP 409)."""


def czy_pora_nocna(teraz: datetime) -> bool:
    """Zwraca True w godzinach 23:00–7:00 czasu lokalnego."""
    return teraz.hour >= 23 or teraz.hour < 7


def waliduj_jezyk(jezyk: Optional[str]) -> Optional[str]:
    """Waliduje opcjonalny kod języka (2–3 małe litery ASCII)."""
    if jezyk is None or jezyk == "":
        return None
    if not isinstance(jezyk, str) or not _WZORZEC_JEZYKA.match(jezyk):
        raise BladWalidacji("Kod języka musi składać się z 2–3 małych liter (np. 'pl', 'en').")
    return jezyk


def parsuj_regule_cpu(wartosc: Optional[str], domyslna: Optional[float]) -> Optional[float]:
    """Parsuje zmienną środowiskową CPU_PO_MIN_*.

    Zwraca liczbę minut (float >= 0) albo None dla wartości 'nigdy'.
    """
    if wartosc is None or wartosc.strip() == "":
        return domyslna
    tekst = wartosc.strip().lower()
    if tekst == "nigdy":
        return None
    try:
        minuty = float(tekst)
    except ValueError as exc:
        raise BladWalidacji(f"Nieprawidłowa wartość reguły CPU: {wartosc!r}") from exc
    if minuty < 0:
        raise BladWalidacji(f"Reguła CPU nie może być ujemna: {wartosc!r}")
    return minuty


def _jest_sciezka_bezwzgledna(sciezka: str) -> bool:
    """Sprawdza ścieżki bezwzględne niezależnie od systemu (POSIX i Windows)."""
    if not sciezka:
        return True
    if sciezka.startswith(("/", "\\")):
        return True
    if len(sciezka) >= 2 and sciezka[1] == ":":
        return True
    return Path(sciezka).is_absolute()


@dataclass(frozen=True)
class KonfiguracjaKolejki:
    """Parametry pracy rdzenia kolejki."""

    katalog_danych: Path
    media_root: Optional[Path] = None
    dzierzawa_s: float = DOMYSLNA_DZIERZAWA_S
    max_prob: int = DOMYSLNE_MAX_PROB
    cpu_po_min_transkrypcja: Optional[float] = DOMYSLNE_CPU_PO_MIN["transkrypcja"]
    cpu_po_min_napisy: Optional[float] = DOMYSLNE_CPU_PO_MIN["napisy"]

    @classmethod
    def z_env(cls, env: Mapping[str, str]) -> "KonfiguracjaKolejki":
        katalog = Path(env.get("DATA_DIR") or env.get("KATALOG_DANYCH") or "dane")
        media_raw = (env.get("MEDIA_ROOT") or "").strip()
        media_root = Path(media_raw) if media_raw else None
        dzierzawa_s = float(env.get("DZIERZAWA_S") or DOMYSLNA_DZIERZAWA_S)
        max_prob = int(env.get("MAX_PROB") or DOMYSLNE_MAX_PROB)
        cpu_tr = parsuj_regule_cpu(
            env.get("CPU_PO_MIN_TRANSKRYPCJA"),
            DOMYSLNE_CPU_PO_MIN["transkrypcja"],
        )
        cpu_nap = parsuj_regule_cpu(
            env.get("CPU_PO_MIN_NAPISY"),
            DOMYSLNE_CPU_PO_MIN["napisy"],
        )
        return cls(
            katalog_danych=katalog,
            media_root=media_root,
            dzierzawa_s=dzierzawa_s,
            max_prob=max_prob,
            cpu_po_min_transkrypcja=cpu_tr,
            cpu_po_min_napisy=cpu_nap,
        )

    def cpu_po_min(self, typ: str) -> Optional[float]:
        if typ == "transkrypcja":
            return self.cpu_po_min_transkrypcja
        if typ == "napisy":
            return self.cpu_po_min_napisy
        return None


class Kolejka:
    """Trwała kolejka zadań oparta o SQLite."""

    def __init__(
        self,
        konfig: KonfiguracjaKolejki,
        *,
        now_fn: Callable[[], datetime] = datetime.now,
    ) -> None:
        self._konfig = konfig
        self._now_fn = now_fn
        self._lock = threading.Lock()
        self._ostatni_kontakt_pc: Optional[float] = None

        self._katalog_danych = Path(konfig.katalog_danych)
        self._katalog_plikow = self._katalog_danych / "pliki"
        self._katalog_wynikow = self._katalog_danych / "wyniki"
        self._katalog_danych.mkdir(parents=True, exist_ok=True)
        self._katalog_plikow.mkdir(parents=True, exist_ok=True)
        self._katalog_wynikow.mkdir(parents=True, exist_ok=True)

        self._sciezka_db = self._katalog_danych / "kolejka.db"
        self._conn = sqlite3.connect(
            str(self._sciezka_db),
            timeout=30.0,
            isolation_level=None,
            check_same_thread=False,
        )
        self._conn.row_factory = sqlite3.Row
        self._inicjalizuj_baze()

    @property
    def konfig(self) -> KonfiguracjaKolejki:
        return self._konfig

    @property
    def katalog_plikow(self) -> Path:
        return self._katalog_plikow

    @property
    def katalog_wynikow(self) -> Path:
        return self._katalog_wynikow

    @property
    def ostatni_kontakt_pc(self) -> Optional[float]:
        with self._lock:
            return self._ostatni_kontakt_pc

    def zamknij(self) -> None:
        with self._lock:
            self._conn.close()

    def _teraz(self) -> tuple[datetime, float]:
        dt = self._now_fn()
        return dt, dt.timestamp()

    def _inicjalizuj_baze(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA busy_timeout=30000")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS zadania (
                    id TEXT PRIMARY KEY,
                    typ TEXT NOT NULL,
                    stan TEXT NOT NULL,
                    nazwa TEXT NOT NULL,
                    jezyk TEXT,
                    zrodlo TEXT NOT NULL,
                    sciezka_pliku TEXT NOT NULL,
                    sciezka_wyniku TEXT,
                    sciezka_obok TEXT,
                    uwaga_zapisu TEXT,
                    utworzono REAL NOT NULL,
                    zaktualizowano REAL NOT NULL,
                    proby INTEGER NOT NULL DEFAULT 0,
                    przydzial_id TEXT,
                    worker TEXT,
                    dzierzawa_do REAL,
                    ostatni_blad TEXT
                )
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_zadania_stan_utworzono ON zadania(stan, utworzono)"
            )

    def _wiersz_na_slownik(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "typ": row["typ"],
            "stan": row["stan"],
            "nazwa": row["nazwa"],
            "jezyk": row["jezyk"],
            "zrodlo": row["zrodlo"],
            "utworzono": row["utworzono"],
            "zaktualizowano": row["zaktualizowano"],
            "proby": row["proby"],
            "worker": row["worker"],
            "dzierzawa_do": row["dzierzawa_do"],
            "ostatni_blad": row["ostatni_blad"],
            "sciezka_obok": row["sciezka_obok"],
            "uwaga_zapisu": row["uwaga_zapisu"],
            "ma_wynik": bool(row["sciezka_wyniku"]),
        }

    def _waliduj_typ(self, typ: str) -> str:
        if typ not in DOZWOLONE_TYPY:
            raise BladWalidacji(
                f"Nieobsługiwany typ zadania: {typ!r}. Dozwolone: {', '.join(DOZWOLONE_TYPY)}."
            )
        return typ

    def _zwolnij_wygasle_bez_blokady(self, teraz_ts: float) -> int:
        cur = self._conn.execute(
            """
            UPDATE zadania
            SET stan = 'czeka',
                przydzial_id = NULL,
                worker = NULL,
                dzierzawa_do = NULL,
                zaktualizowano = ?
            WHERE stan = 'przydzielone' AND dzierzawa_do <= ?
            """,
            (teraz_ts, teraz_ts),
        )
        return cur.rowcount

    def sciezka_dla_uploadu(self, zadanie_id: str) -> Path:
        """Zwraca bezpieczną ścieżkę dyskową dla przesłanego pliku (wyłącznie po ID)."""
        return self._katalog_plikow / f"{zadanie_id}.bin"

    def generuj_id(self) -> str:
        return secrets.token_hex(12)

    def dodaj_z_uploadu(
        self,
        *,
        zadanie_id: str,
        typ: str,
        nazwa: str,
        sciezka_pliku: Path,
        jezyk: Optional[str] = None,
    ) -> dict[str, Any]:
        """Rejestruje zadanie dla pliku zapisanego strumieniowo w katalogu danych."""
        self._waliduj_typ(typ)
        jezyk_ok = waliduj_jezyk(jezyk)
        czysta_nazwa = (nazwa or "").strip() or f"{zadanie_id}.bin"
        _, teraz_ts = self._teraz()

        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    """
                    INSERT INTO zadania (
                        id, typ, stan, nazwa, jezyk, zrodlo, sciezka_pliku,
                        utworzono, zaktualizowano, proby
                    ) VALUES (?, ?, 'czeka', ?, ?, 'upload', ?, ?, ?, 0)
                    """,
                    (
                        zadanie_id,
                        typ,
                        czysta_nazwa,
                        jezyk_ok,
                        str(sciezka_pliku.resolve()),
                        teraz_ts,
                        teraz_ts,
                    ),
                )
                row = self._conn.execute("SELECT * FROM zadania WHERE id = ?", (zadanie_id,)).fetchone()
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        assert row is not None
        return self._wiersz_na_slownik(row)

    def rozwiaz_sciezke_media(self, sciezka: str) -> Path:
        """Waliduje i rozwiązuje ścieżkę względną względem MEDIA_ROOT.

        Odrzuca ścieżki bezwzględne, wyjście poza katalog przez '..' oraz symlinki
        prowadzące poza MEDIA_ROOT.
        """
        if self._konfig.media_root is None:
            raise BladWalidacji("MEDIA_ROOT nie jest skonfigurowany na serwerze.")
        if not isinstance(sciezka, str) or not sciezka.strip():
            raise BladWalidacji("Pole 'sciezka' jest wymagane.")
        if "\x00" in sciezka:
            raise BladWalidacji("Ścieżka zawiera niedozwolony znak.")
        if _jest_sciezka_bezwzgledna(sciezka):
            raise BladWalidacji("Ścieżka musi być względna względem MEDIA_ROOT.")

        try:
            baza = self._konfig.media_root.resolve(strict=True)
        except OSError as exc:
            raise BladWalidacji(f"Katalog MEDIA_ROOT nie istnieje: {exc}") from exc

        kandydat = baza / sciezka
        try:
            cel = kandydat.resolve(strict=True)
        except OSError as exc:
            raise BladWalidacji(f"Plik nie istnieje w MEDIA_ROOT: {sciezka}") from exc

        try:
            cel.relative_to(baza)
        except ValueError as exc:
            raise BladWalidacji("Ścieżka wychodzi poza katalog MEDIA_ROOT.") from exc

        if not cel.is_file():
            raise BladWalidacji("Wskazana ścieżka nie jest zwykłym plikiem.")
        return cel

    def dodaj_z_pliku(
        self,
        *,
        typ: str,
        sciezka: str,
        jezyk: Optional[str] = None,
    ) -> dict[str, Any]:
        """Rejestruje zadanie wskazujące na istniejący plik w MEDIA_ROOT."""
        self._waliduj_typ(typ)
        jezyk_ok = waliduj_jezyk(jezyk)
        cel = self.rozwiaz_sciezke_media(sciezka)
        zadanie_id = self.generuj_id()
        _, teraz_ts = self._teraz()

        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    """
                    INSERT INTO zadania (
                        id, typ, stan, nazwa, jezyk, zrodlo, sciezka_pliku,
                        utworzono, zaktualizowano, proby
                    ) VALUES (?, ?, 'czeka', ?, ?, 'media', ?, ?, ?, 0)
                    """,
                    (zadanie_id, typ, cel.name, jezyk_ok, str(cel), teraz_ts, teraz_ts),
                )
                row = self._conn.execute("SELECT * FROM zadania WHERE id = ?", (zadanie_id,)).fetchone()
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        assert row is not None
        return self._wiersz_na_slownik(row)

    def lista_zadan(self, stan: Optional[str] = None) -> list[dict[str, Any]]:
        if stan is not None and stan not in DOZWOLONE_STANY:
            raise BladWalidacji(f"Nieprawidłowy stan: {stan!r}")
        _, teraz_ts = self._teraz()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._zwolnij_wygasle_bez_blokady(teraz_ts)
                if stan:
                    rows = self._conn.execute(
                        "SELECT * FROM zadania WHERE stan = ? ORDER BY utworzono ASC",
                        (stan,),
                    ).fetchall()
                else:
                    rows = self._conn.execute(
                        "SELECT * FROM zadania ORDER BY utworzono ASC"
                    ).fetchall()
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        return [self._wiersz_na_slownik(r) for r in rows]

    def pobierz_zadanie(self, zadanie_id: str) -> dict[str, Any]:
        _, teraz_ts = self._teraz()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._zwolnij_wygasle_bez_blokady(teraz_ts)
                row = self._conn.execute("SELECT * FROM zadania WHERE id = ?", (zadanie_id,)).fetchone()
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        if row is None:
            raise BrakZadania(f"Nie znaleziono zadania: {zadanie_id}")
        return self._wiersz_na_slownik(row)

    def pobierz_wynik(self, zadanie_id: str) -> tuple[str, str]:
        """Zwraca parę (typ_zadania, treść_wyniku) dla zadania w stanie 'gotowe'."""
        with self._lock:
            row = self._conn.execute(
                "SELECT typ, stan, sciezka_wyniku FROM zadania WHERE id = ?",
                (zadanie_id,),
            ).fetchone()
        if row is None:
            raise BrakZadania(f"Nie znaleziono zadania: {zadanie_id}")
        if row["stan"] != "gotowe" or not row["sciezka_wyniku"]:
            raise BrakWyniku(f"Zadanie {zadanie_id} nie jest gotowe (stan: {row['stan']}).")
        sciezka = Path(row["sciezka_wyniku"])
        if not sciezka.is_file():
            raise BrakWyniku(f"Plik wyniku zadania {zadanie_id} nie istnieje na dysku.")
        return row["typ"], sciezka.read_text(encoding="utf-8")

    def usun_zadanie(self, zadanie_id: str) -> None:
        """Usuwa zadanie z bazy oraz pliki robocze; NIGDY nie usuwa plików z MEDIA_ROOT."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute(
                    "SELECT zrodlo, sciezka_pliku, sciezka_wyniku FROM zadania WHERE id = ?",
                    (zadanie_id,),
                ).fetchone()
                if row is None:
                    self._conn.execute("ROLLBACK")
                    raise BrakZadania(f"Nie znaleziono zadania: {zadanie_id}")
                self._conn.execute("DELETE FROM zadania WHERE id = ?", (zadanie_id,))
                self._conn.execute("COMMIT")
            except Exception:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise

        if row["zrodlo"] == "upload" and row["sciezka_pliku"]:
            try:
                Path(row["sciezka_pliku"]).unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("Nie udało się usunąć pliku zadania %s: %s", zadanie_id, exc)
        if row["sciezka_wyniku"]:
            try:
                Path(row["sciezka_wyniku"]).unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("Nie udało się usunąć pliku wyniku %s: %s", zadanie_id, exc)

    def czy_czeka_zadanie(self) -> bool:
        """Zwraca True, jeśli istnieje co najmniej jedno zadanie w stanie 'czeka' (po wygaśnięciu dzierżaw)."""
        _, teraz_ts = self._teraz()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._zwolnij_wygasle_bez_blokady(teraz_ts)
                row = self._conn.execute(
                    "SELECT 1 FROM zadania WHERE stan = 'czeka' LIMIT 1"
                ).fetchone()
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        return row is not None

    def wez_prace(self, worker: str) -> Optional[dict[str, Any]]:
        """Atomowo przydziela kolejne kwalifikujące się zadanie dla workera ('pc' lub 'cpu')."""
        if worker not in DOZWOLENI_WORKERZY:
            raise BladWalidacji(f"Nieprawidłowy typ workera: {worker!r}. Dozwolone: pc, cpu.")

        teraz_dt, teraz_ts = self._teraz()

        with self._lock:
            if worker == "pc":
                self._ostatni_kontakt_pc = teraz_ts
                if czy_pora_nocna(teraz_dt):
                    return None

            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._zwolnij_wygasle_bez_blokady(teraz_ts)
                kandydaci = self._conn.execute(
                    "SELECT * FROM zadania WHERE stan = 'czeka' ORDER BY utworzono ASC"
                ).fetchall()

                wybrane: Optional[sqlite3.Row] = None
                for row in kandydaci:
                    if worker == "cpu":
                        prog_min = self._konfig.cpu_po_min(row["typ"])
                        if prog_min is None:
                            continue
                        if (teraz_ts - float(row["utworzono"])) < prog_min * 60.0:
                            continue
                    wybrane = row
                    break

                if wybrane is None:
                    self._conn.execute("COMMIT")
                    return None

                przydzial_id = secrets.token_hex(16)
                dzierzawa_do = teraz_ts + self._konfig.dzierzawa_s
                self._conn.execute(
                    """
                    UPDATE zadania
                    SET stan = 'przydzielone',
                        przydzial_id = ?,
                        worker = ?,
                        dzierzawa_do = ?,
                        zaktualizowano = ?
                    WHERE id = ? AND stan = 'czeka'
                    """,
                    (przydzial_id, worker, dzierzawa_do, teraz_ts, wybrane["id"]),
                )
                zaktualizowane = self._conn.execute(
                    "SELECT * FROM zadania WHERE id = ?",
                    (wybrane["id"],),
                ).fetchone()
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

        assert zaktualizowane is not None
        wynik = self._wiersz_na_slownik(zaktualizowane)
        wynik["przydzial"] = przydzial_id
        return wynik

    def sciezka_pliku_dla_przydzialu(self, zadanie_id: str, przydzial_id: str) -> tuple[Path, str]:
        """Zwraca (ścieżka_pliku, nazwa) jeśli przydział jest aktualny."""
        if not przydzial_id:
            raise KonfliktPrzydzialu("Brak identyfikatora przydziału.")
        _, teraz_ts = self._teraz()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._zwolnij_wygasle_bez_blokady(teraz_ts)
                row = self._conn.execute(
                    "SELECT stan, przydzial_id, sciezka_pliku, nazwa FROM zadania WHERE id = ?",
                    (zadanie_id,),
                ).fetchone()
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        if row is None:
            raise BrakZadania(f"Nie znaleziono zadania: {zadanie_id}")
        if row["stan"] != "przydzielone" or row["przydzial_id"] != przydzial_id:
            raise KonfliktPrzydzialu("Nieaktualny lub nieprawidłowy identyfikator przydziału.")
        sciezka = Path(row["sciezka_pliku"])
        if not sciezka.is_file():
            raise BrakZadania(f"Plik wejściowy zadania {zadanie_id} nie istnieje na dysku.")
        return sciezka, row["nazwa"]

    def przedluz_dzierzawe(self, zadanie_id: str, przydzial_id: str) -> float:
        """Przedłuża dzierżawę (sygnał życia). Odrzuca stary przydział (KonfliktPrzydzialu)."""
        if not przydzial_id:
            raise KonfliktPrzydzialu("Brak identyfikatora przydziału.")
        _, teraz_ts = self._teraz()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._zwolnij_wygasle_bez_blokady(teraz_ts)
                row = self._conn.execute(
                    "SELECT stan, przydzial_id, worker FROM zadania WHERE id = ?",
                    (zadanie_id,),
                ).fetchone()
                if row is None:
                    self._conn.execute("ROLLBACK")
                    raise BrakZadania(f"Nie znaleziono zadania: {zadanie_id}")
                if row["stan"] != "przydzielone" or row["przydzial_id"] != przydzial_id:
                    self._conn.execute("ROLLBACK")
                    raise KonfliktPrzydzialu("Nieaktualny identyfikator przydziału.")
                if row["worker"] == "pc":
                    self._ostatni_kontakt_pc = teraz_ts
                nowa_dzierzawa = teraz_ts + self._konfig.dzierzawa_s
                self._conn.execute(
                    "UPDATE zadania SET dzierzawa_do = ?, zaktualizowano = ? WHERE id = ?",
                    (nowa_dzierzawa, teraz_ts, zadanie_id),
                )
                self._conn.execute("COMMIT")
            except Exception:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise
        return nowa_dzierzawa

    def _zapisz_srt_obok_filmu(
        self,
        sciezka_filmu: Path,
        jezyk: Optional[str],
        tresc: str,
    ) -> tuple[Optional[str], Optional[str]]:
        """Zapisuje <nazwa filmu>.<jezyk>.ai.srt obok pliku bez nadpisywania istniejącego.

        Zwraca (zapisana_sciezka, uwaga_bledu). Nigdy nie rzuca wyjątku.
        """
        kod_jezyka = jezyk or "und"
        cel = sciezka_filmu.with_name(f"{sciezka_filmu.stem}.{kod_jezyka}.ai.srt")
        try:
            fd = os.open(str(cel), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as plik:
                    plik.write(tresc)
            except Exception:
                try:
                    os.close(fd)
                except OSError:
                    pass
                raise
            return str(cel), None
        except FileExistsError:
            uwaga = f"Plik napisów już istnieje (nie nadpisano): {cel.name}"
            logger.info("%s", uwaga)
            return None, uwaga
        except OSError as exc:
            uwaga = f"Nie udało się zapisać napisów obok filmu ({cel.name}): {exc}"
            logger.warning("%s", uwaga)
            return None, uwaga

    def zakoncz_wynikiem(
        self,
        zadanie_id: str,
        przydzial_id: str,
        tresc: str,
        *,
        jezyk: Optional[str] = None,
    ) -> dict[str, Any]:
        """Zapisuje wynik zadania i oznacza je jako 'gotowe'."""
        if not przydzial_id:
            raise KonfliktPrzydzialu("Brak identyfikatora przydziału.")
        if not isinstance(tresc, str):
            raise BladWalidacji("Wynik musi być tekstem.")
        jezyk_wykryty = waliduj_jezyk(jezyk)
        _, teraz_ts = self._teraz()

        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._zwolnij_wygasle_bez_blokady(teraz_ts)
                row = self._conn.execute(
                    "SELECT * FROM zadania WHERE id = ?",
                    (zadanie_id,),
                ).fetchone()
                if row is None:
                    self._conn.execute("ROLLBACK")
                    raise BrakZadania(f"Nie znaleziono zadania: {zadanie_id}")
                if row["stan"] != "przydzielone" or row["przydzial_id"] != przydzial_id:
                    self._conn.execute("ROLLBACK")
                    raise KonfliktPrzydzialu("Nieaktualny identyfikator przydziału.")

                if row["worker"] == "pc":
                    self._ostatni_kontakt_pc = teraz_ts

                jezyk_koncowy = row["jezyk"] or jezyk_wykryty
                rozszerzenie = "srt" if row["typ"] == "napisy" else "txt"
                sciezka_wyniku = self._katalog_wynikow / f"{zadanie_id}.{rozszerzenie}"
                tmp_wynik = self._katalog_wynikow / f"{zadanie_id}.{rozszerzenie}.tmp"
                tmp_wynik.write_text(tresc, encoding="utf-8")
                os.replace(tmp_wynik, sciezka_wyniku)

                sciezka_obok: Optional[str] = None
                uwaga_zapisu: Optional[str] = None
                if row["typ"] == "napisy" and row["zrodlo"] == "media":
                    sciezka_obok, uwaga_zapisu = self._zapisz_srt_obok_filmu(
                        Path(row["sciezka_pliku"]),
                        jezyk_koncowy,
                        tresc,
                    )

                self._conn.execute(
                    """
                    UPDATE zadania
                    SET stan = 'gotowe',
                        jezyk = ?,
                        sciezka_wyniku = ?,
                        sciezka_obok = ?,
                        uwaga_zapisu = ?,
                        przydzial_id = NULL,
                        dzierzawa_do = NULL,
                        zaktualizowano = ?
                    WHERE id = ?
                    """,
                    (
                        jezyk_koncowy,
                        str(sciezka_wyniku),
                        sciezka_obok,
                        uwaga_zapisu,
                        teraz_ts,
                        zadanie_id,
                    ),
                )
                zaktualizowane = self._conn.execute(
                    "SELECT * FROM zadania WHERE id = ?",
                    (zadanie_id,),
                ).fetchone()
                self._conn.execute("COMMIT")
            except Exception:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise
        assert zaktualizowane is not None
        return self._wiersz_na_slownik(zaktualizowane)

    def zglos_blad(
        self,
        zadanie_id: str,
        przydzial_id: str,
        komunikat: str,
    ) -> dict[str, Any]:
        """Rejestruje prawdziwy błąd wykonania; po max_prob przełącza stan na 'blad'."""
        if not przydzial_id:
            raise KonfliktPrzydzialu("Brak identyfikatora przydziału.")
        _, teraz_ts = self._teraz()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._zwolnij_wygasle_bez_blokady(teraz_ts)
                row = self._conn.execute(
                    "SELECT * FROM zadania WHERE id = ?",
                    (zadanie_id,),
                ).fetchone()
                if row is None:
                    self._conn.execute("ROLLBACK")
                    raise BrakZadania(f"Nie znaleziono zadania: {zadanie_id}")
                if row["stan"] != "przydzielone" or row["przydzial_id"] != przydzial_id:
                    self._conn.execute("ROLLBACK")
                    raise KonfliktPrzydzialu("Nieaktualny identyfikator przydziału.")

                if row["worker"] == "pc":
                    self._ostatni_kontakt_pc = teraz_ts

                nowe_proby = int(row["proby"]) + 1
                nowy_stan = "blad" if nowe_proby >= self._konfig.max_prob else "czeka"
                self._conn.execute(
                    """
                    UPDATE zadania
                    SET stan = ?,
                        proby = ?,
                        ostatni_blad = ?,
                        przydzial_id = NULL,
                        worker = NULL,
                        dzierzawa_do = NULL,
                        zaktualizowano = ?
                    WHERE id = ?
                    """,
                    (nowy_stan, nowe_proby, str(komunikat or ""), teraz_ts, zadanie_id),
                )
                zaktualizowane = self._conn.execute(
                    "SELECT * FROM zadania WHERE id = ?",
                    (zadanie_id,),
                ).fetchone()
                self._conn.execute("COMMIT")
            except Exception:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise
        assert zaktualizowane is not None
        return self._wiersz_na_slownik(zaktualizowane)

    def zwolnij_zadanie(self, zadanie_id: str, przydzial_id: str) -> dict[str, Any]:
        """Dobrowolne oddanie zadania do kolejki bez liczenia próby."""
        if not przydzial_id:
            raise KonfliktPrzydzialu("Brak identyfikatora przydziału.")
        _, teraz_ts = self._teraz()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._zwolnij_wygasle_bez_blokady(teraz_ts)
                row = self._conn.execute(
                    "SELECT * FROM zadania WHERE id = ?",
                    (zadanie_id,),
                ).fetchone()
                if row is None:
                    self._conn.execute("ROLLBACK")
                    raise BrakZadania(f"Nie znaleziono zadania: {zadanie_id}")
                if row["stan"] != "przydzielone" or row["przydzial_id"] != przydzial_id:
                    self._conn.execute("ROLLBACK")
                    raise KonfliktPrzydzialu("Nieaktualny identyfikator przydziału.")

                if row["worker"] == "pc":
                    self._ostatni_kontakt_pc = teraz_ts

                self._conn.execute(
                    """
                    UPDATE zadania
                    SET stan = 'czeka',
                        przydzial_id = NULL,
                        worker = NULL,
                        dzierzawa_do = NULL,
                        zaktualizowano = ?
                    WHERE id = ?
                    """,
                    (teraz_ts, zadanie_id),
                )
                zaktualizowane = self._conn.execute(
                    "SELECT * FROM zadania WHERE id = ?",
                    (zadanie_id,),
                ).fetchone()
                self._conn.execute("COMMIT")
            except Exception:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise
        assert zaktualizowane is not None
        return self._wiersz_na_slownik(zaktualizowane)
