"""Serwer HTTP kolejki zadań GPU (wyłącznie biblioteka standardowa Pythona)."""

from __future__ import annotations

import hmac
import json
import logging
import os
import signal
import sys
import threading
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Mapping, Optional

from kolejka.budzik import BudzikPC, KonfiguracjaBudzika
from kolejka.rdzen import (
    DOZWOLONE_TYPY,
    BladWalidacji,
    BrakWyniku,
    BrakZadania,
    Kolejka,
    KonfiguracjaKolejki,
    KonfliktPrzydzialu,
    waliduj_jezyk,
)

logger = logging.getLogger(__name__)

DOMYSLNY_PORT = 8097
DOMYSLNY_HOST = "0.0.0.0"
DOMYSLNE_MAX_MB = 2048
ROZMIAR_BUFORA = 64 * 1024
MAX_JSON_BAJTOW = 64 * 1024 * 1024


class SerwerKolejki(ThreadingHTTPServer):
    """ThreadingHTTPServer z przypiętym rdzeniem kolejki i konfiguracją uwierzytelniania."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        adres: tuple[str, int],
        kolejka: Kolejka,
        *,
        token: str,
        max_mb: float = DOMYSLNE_MAX_MB,
    ) -> None:
        if not token:
            raise ValueError("Brak wymaganego tokena KOLEJKA_TOKEN — serwer nie może wystartować.")
        if max_mb <= 0:
            raise ValueError("MAX_MB musi być liczbą dodatnią.")
        self.kolejka = kolejka
        self.token = token
        self.max_bajt = int(max_mb * 1024 * 1024)
        super().__init__(adres, _HandlerKolejki)


class _HandlerKolejki(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    server: SerwerKolejki  # type: ignore[assignment]

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        logger.info("%s - %s", self.address_string(), format % args)

    def _wyslij_json(self, kod: int, dane: Any) -> None:
        tresc = json.dumps(dane, ensure_ascii=False).encode("utf-8")
        self.send_response(kod)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(tresc)))
        self.end_headers()
        self.wfile.write(tresc)

    def _wyslij_tekst(self, kod: int, tresc: str, content_type: str) -> None:
        dane = tresc.encode("utf-8")
        self.send_response(kod)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(dane)))
        self.end_headers()
        self.wfile.write(dane)

    def _wyslij_pusty(self, kod: int) -> None:
        self.send_response(kod)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _wyslij_blad(self, kod: int, komunikat: str) -> None:
        self._wyslij_json(kod, {"blad": komunikat})

    def _sprawdz_token(self) -> bool:
        otrzymany = self.headers.get("X-Token")
        if not otrzymany or not hmac.compare_digest(otrzymany, self.server.token):
            self._wyslij_blad(HTTPStatus.UNAUTHORIZED, "Brak lub nieprawidłowy token X-Token.")
            return False
        return True

    def _odczytaj_content_length(self) -> Optional[int]:
        naglowek = self.headers.get("Content-Length")
        if naglowek is None:
            self._wyslij_blad(HTTPStatus.LENGTH_REQUIRED, "Wymagany nagłówek Content-Length.")
            return None
        try:
            dlugosc = int(naglowek)
        except ValueError:
            self._wyslij_blad(HTTPStatus.BAD_REQUEST, "Nieprawidłowy nagłówek Content-Length.")
            return None
        if dlugosc < 0:
            self._wyslij_blad(HTTPStatus.BAD_REQUEST, "Content-Length nie może być ujemny.")
            return None
        return dlugosc

    def _odczytaj_json(self) -> Optional[dict[str, Any]]:
        dlugosc = self._odczytaj_content_length()
        if dlugosc is None:
            return None
        if dlugosc > MAX_JSON_BAJTOW:
            self._wyslij_blad(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Zbyt duże żądanie JSON.")
            return None
        surowe = self.rfile.read(dlugosc) if dlugosc > 0 else b"{}"
        try:
            dane = json.loads(surowe.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._wyslij_blad(HTTPStatus.BAD_REQUEST, "Niepoprawny JSON w treści żądania.")
            return None
        if not isinstance(dane, dict):
            self._wyslij_blad(HTTPStatus.BAD_REQUEST, "Treść JSON musi być obiektem.")
            return None
        return dane

    def _parsuj_sciezke(self) -> tuple[list[str], dict[str, list[str]]]:
        rozbity = urllib.parse.urlsplit(self.path)
        segmenty = [urllib.parse.unquote(s) for s in rozbity.path.split("/") if s]
        parametry = urllib.parse.parse_qs(rozbity.query, keep_blank_values=True)
        return segmenty, parametry

    @staticmethod
    def _param(parametry: dict[str, list[str]], nazwa: str) -> Optional[str]:
        wartosci = parametry.get(nazwa)
        if not wartosci:
            return None
        return wartosci[0]

    def do_GET(self) -> None:  # noqa: N802
        segmenty, parametry = self._parsuj_sciezke()

        # Jedynie GET /api/health nie wymaga tokena.
        if segmenty == ["api", "health"]:
            self._wyslij_json(HTTPStatus.OK, {"ok": True})
            return

        if not self._sprawdz_token():
            return

        try:
            if segmenty == ["api", "zadania"]:
                stan = self._param(parametry, "stan") or None
                zadania = self.server.kolejka.lista_zadan(stan=stan)
                self._wyslij_json(HTTPStatus.OK, {"zadania": zadania})
                return

            if len(segmenty) == 3 and segmenty[:2] == ["api", "zadania"]:
                zadanie = self.server.kolejka.pobierz_zadanie(segmenty[2])
                self._wyslij_json(HTTPStatus.OK, zadanie)
                return

            if len(segmenty) == 4 and segmenty[:2] == ["api", "zadania"] and segmenty[3] == "wynik":
                typ, tresc = self.server.kolejka.pobierz_wynik(segmenty[2])
                ctype = (
                    "application/x-subrip; charset=utf-8"
                    if typ == "napisy"
                    else "text/plain; charset=utf-8"
                )
                self._wyslij_tekst(HTTPStatus.OK, tresc, ctype)
                return

            if len(segmenty) == 4 and segmenty[:2] == ["api", "praca"] and segmenty[3] == "plik":
                przydzial = self._param(parametry, "przydzial") or ""
                sciezka, _ = self.server.kolejka.sciezka_pliku_dla_przydzialu(segmenty[2], przydzial)
                self._strumieniuj_plik(sciezka)
                return

            self._wyslij_blad(HTTPStatus.NOT_FOUND, "Nieznany adres.")
        except BladWalidacji as exc:
            self._wyslij_blad(HTTPStatus.BAD_REQUEST, str(exc))
        except BrakZadania as exc:
            self._wyslij_blad(HTTPStatus.NOT_FOUND, str(exc))
        except (KonfliktPrzydzialu, BrakWyniku) as exc:
            self._wyslij_blad(HTTPStatus.CONFLICT, str(exc))

    def _strumieniuj_plik(self, sciezka: Path) -> None:
        rozmiar = sciezka.stat().st_size
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(rozmiar))
        self.end_headers()
        with sciezka.open("rb") as plik:
            while True:
                porcja = plik.read(ROZMIAR_BUFORA)
                if not porcja:
                    break
                self.wfile.write(porcja)

    def do_DELETE(self) -> None:  # noqa: N802
        segmenty, _ = self._parsuj_sciezke()
        if not self._sprawdz_token():
            return
        try:
            if len(segmenty) == 3 and segmenty[:2] == ["api", "zadania"]:
                self.server.kolejka.usun_zadanie(segmenty[2])
                self._wyslij_json(HTTPStatus.OK, {"ok": True})
                return
            self._wyslij_blad(HTTPStatus.NOT_FOUND, "Nieznany adres.")
        except BrakZadania as exc:
            self._wyslij_blad(HTTPStatus.NOT_FOUND, str(exc))

    def do_POST(self) -> None:  # noqa: N802
        segmenty, parametry = self._parsuj_sciezke()
        if not self._sprawdz_token():
            return

        try:
            if segmenty == ["api", "zadania"]:
                self._obsluz_upload(parametry)
                return

            if segmenty == ["api", "zadania", "z-pliku"]:
                dane = self._odczytaj_json()
                if dane is None:
                    return
                zadanie = self.server.kolejka.dodaj_z_pliku(
                    typ=str(dane.get("typ") or ""),
                    sciezka=str(dane.get("sciezka") or ""),
                    jezyk=dane.get("jezyk"),
                )
                self._wyslij_json(HTTPStatus.CREATED, zadanie)
                return

            if segmenty == ["api", "praca", "wez"]:
                dane = self._odczytaj_json()
                if dane is None:
                    return
                worker = str(dane.get("worker") or "")
                zadanie = self.server.kolejka.wez_prace(worker)
                if zadanie is None:
                    self._wyslij_pusty(HTTPStatus.NO_CONTENT)
                else:
                    self._wyslij_json(HTTPStatus.OK, zadanie)
                return

            if len(segmenty) == 4 and segmenty[:2] == ["api", "praca"]:
                zadanie_id = segmenty[2]
                akcja = segmenty[3]
                dane = self._odczytaj_json()
                if dane is None:
                    return
                przydzial = str(dane.get("przydzial") or "")

                if akcja == "zyje":
                    dzierzawa_do = self.server.kolejka.przedluz_dzierzawe(zadanie_id, przydzial)
                    self._wyslij_json(HTTPStatus.OK, {"ok": True, "dzierzawa_do": dzierzawa_do})
                    return

                if akcja == "wynik":
                    tresc = dane.get("wynik")
                    if not isinstance(tresc, str):
                        raise BladWalidacji("Pole 'wynik' (tekst) jest wymagane.")
                    zadanie = self.server.kolejka.zakoncz_wynikiem(
                        zadanie_id,
                        przydzial,
                        tresc,
                        jezyk=dane.get("jezyk"),
                    )
                    self._wyslij_json(HTTPStatus.OK, zadanie)
                    return

                if akcja == "blad":
                    komunikat = str(dane.get("blad") or "Nieznany błąd workera")
                    zadanie = self.server.kolejka.zglos_blad(zadanie_id, przydzial, komunikat)
                    self._wyslij_json(HTTPStatus.OK, zadanie)
                    return

                if akcja == "zwolnij":
                    zadanie = self.server.kolejka.zwolnij_zadanie(zadanie_id, przydzial)
                    self._wyslij_json(HTTPStatus.OK, zadanie)
                    return

            self._wyslij_blad(HTTPStatus.NOT_FOUND, "Nieznany adres.")
        except BladWalidacji as exc:
            self._wyslij_blad(HTTPStatus.BAD_REQUEST, str(exc))
        except BrakZadania as exc:
            self._wyslij_blad(HTTPStatus.NOT_FOUND, str(exc))
        except KonfliktPrzydzialu as exc:
            self._wyslij_blad(HTTPStatus.CONFLICT, str(exc))

    def _obsluz_upload(self, parametry: dict[str, list[str]]) -> None:
        typ = (self._param(parametry, "typ") or "").strip()
        if typ not in DOZWOLONE_TYPY:
            raise BladWalidacji(
                f"Nieobsługiwany typ zadania: {typ!r}. Dozwolone: {', '.join(DOZWOLONE_TYPY)}."
            )
        jezyk = waliduj_jezyk(self._param(parametry, "jezyk"))
        nazwa = self._param(parametry, "nazwa") or ""

        dlugosc = self._odczytaj_content_length()
        if dlugosc is None:
            return
        if dlugosc == 0:
            raise BladWalidacji("Przesłany plik nie może być pusty.")
        if dlugosc > self.server.max_bajt:
            self._wyslij_blad(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                f"Plik przekracza limit {self.server.max_bajt} bajtów.",
            )
            return

        zadanie_id = self.server.kolejka.generuj_id()
        cel = self.server.kolejka.sciezka_dla_uploadu(zadanie_id)
        pozostalo = dlugosc
        try:
            with cel.open("wb") as plik:
                while pozostalo > 0:
                    porcja = self.rfile.read(min(ROZMIAR_BUFORA, pozostalo))
                    if not porcja:
                        raise BladWalidacji("Przerwano przesyłanie pliku przed odebraniem całości.")
                    plik.write(porcja)
                    pozostalo -= len(porcja)
        except Exception:
            cel.unlink(missing_ok=True)
            raise

        zadanie = self.server.kolejka.dodaj_z_uploadu(
            zadanie_id=zadanie_id,
            typ=typ,
            nazwa=nazwa,
            sciezka_pliku=cel,
            jezyk=jezyk,
        )
        self._wyslij_json(HTTPStatus.CREATED, zadanie)


def pilnuj_locka(kolejka: Kolejka, lock: Path, stop: threading.Event, co_s: float = 60.0) -> None:
    """Póki są zadania do zrobienia, odświeża lock, żeby idle-shutdown nie wyłączył serwera."""
    while True:
        try:
            if kolejka.lista_zadan("czeka") or kolejka.lista_zadan("przydzielone"):
                lock.touch()
            else:
                lock.unlink(missing_ok=True)
        except Exception:
            logger.exception("Nie udało się obsłużyć locka %s", lock)
        if stop.wait(co_s):
            return


def uruchom_serwer(env: Optional[Mapping[str, str]] = None) -> int:
    """Uruchamia serwer HTTP kolejki i opcjonalny wątek budzika PC."""
    srodowisko = os.environ if env is None else env
    token = (srodowisko.get("KOLEJKA_TOKEN") or "").strip()
    if not token:
        logger.error("Brak zmiennej środowiskowej KOLEJKA_TOKEN — odmowa startu serwera.")
        return 1

    host = (srodowisko.get("HOST") or DOMYSLNY_HOST).strip()
    port = int(srodowisko.get("PORT") or DOMYSLNY_PORT)
    max_mb = float(srodowisko.get("MAX_MB") or DOMYSLNE_MAX_MB)

    konfig_kolejki = KonfiguracjaKolejki.z_env(srodowisko)
    kolejka = Kolejka(konfig_kolejki)

    konfig_budzika = KonfiguracjaBudzika.z_env(srodowisko)
    budzik: Optional[BudzikPC] = None
    if konfig_budzika is not None:
        budzik = BudzikPC(kolejka, konfig_budzika)
        budzik.uruchom_w_tle()

    serwer = SerwerKolejki((host, port), kolejka, token=token, max_mb=max_mb)
    stop_locka = threading.Event()
    lock = (srodowisko.get("LOCK_SERWERA") or "").strip()
    if lock:
        threading.Thread(target=pilnuj_locka, args=(kolejka, Path(lock), stop_locka), daemon=True).start()
    logger.info("Serwer kolejki nasłuchuje na %s:%d (limit uploadu: %.0f MB).", host, port, max_mb)

    def _zamknij_sygnal(_signum: int, _frame: Any) -> None:
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, _zamknij_sygnal)

    try:
        serwer.serve_forever()
    except KeyboardInterrupt:
        logger.info("Zamykanie serwera kolejki...")
    finally:
        stop_locka.set()
        if budzik is not None:
            budzik.zatrzymaj()
        serwer.server_close()
        kolejka.zamknij()
    return 0


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    sys.exit(uruchom_serwer())
