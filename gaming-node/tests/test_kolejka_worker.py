"""Testy integracyjne workera (kolejka/worker.py) z atrapą agenta i atrapą procesu Whisper."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional

from kolejka.rdzen import Kolejka, KonfiguracjaKolejki
from kolejka.serwer import SerwerKolejki
from kolejka.worker import (
    BladSieci,
    KlientKolejki,
    KonfiguracjaWorkera,
    Worker,
    formatuj_srt,
)

TOKEN_TESTOWY = "worker-test-token-789"


class AtrapaAgenta:
    """Lokalny serwer HTTP symulujący GET /api/wezel z pc-agent."""

    def __init__(self, stan: str = "wolny", wlaczony: bool = True) -> None:
        self.lock = threading.Lock()
        self.stan = stan
        self.wlaczony = wlaczony
        self.odpowiadaj = True
        self.zapytania = 0

        atrapa = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def do_GET(self) -> None:  # noqa: N802
                with atrapa.lock:
                    atrapa.zapytania += 1
                    if not atrapa.odpowiadaj:
                        self.send_response(503)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    dane = json.dumps({"stan": atrapa.stan, "wlaczony": atrapa.wlaczony}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(dane)))
                self.end_headers()
                self.wfile.write(dane)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            kwargs={"poll_interval": 0.02},
            daemon=True,
        )
        self._thread.start()

    @property
    def url(self) -> str:
        host, port = self._server.server_address
        return f"http://{host}:{port}"

    def ustaw(self, *, stan: Optional[str] = None, wlaczony: Optional[bool] = None, odpowiadaj: Optional[bool] = None) -> None:
        with self.lock:
            if stan is not None:
                self.stan = stan
            if wlaczony is not None:
                self.wlaczony = wlaczony
            if odpowiadaj is not None:
                self.odpowiadaj = odpowiadaj

    def zamknij(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2.0)


def uruchom_atrape_procesu(
    czas_pracy_s: float,
    wynik_tekst: str = "Gotowa transkrypcja",
    jezyk: str = "pl",
):
    """Tworzy funkcję uruchamiającą prawdziwy podproces Pythona symulujący transkrypcję."""

    def _uruchom(
        _plik_wej: Path,
        plik_wyj: Path,
        _typ: str,
        _jezyk_wej: Optional[str],
        _konfig: KonfiguracjaWorkera,
    ) -> subprocess.Popen[Any]:
        kod = (
            "import json, pathlib, time; "
            f"time.sleep({czas_pracy_s!r}); "
            f"pathlib.Path({str(plik_wyj)!r}).write_text("
            f"json.dumps({{'wynik': {wynik_tekst!r}, 'jezyk': {jezyk!r}}}), encoding='utf-8')"
        )
        return subprocess.Popen(
            [sys.executable, "-c", kod],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

    return _uruchom


class TestWorker(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.dane_dir = self.root / "dane"
        self.teraz = datetime(2026, 6, 15, 13, 0, 0)

        konfig = KonfiguracjaKolejki(
            katalog_danych=self.dane_dir,
            dzierzawa_s=60.0,
            cpu_po_min_transkrypcja=0.0,
        )
        self.kolejka = Kolejka(konfig, now_fn=lambda: self.teraz)
        self.serwer = SerwerKolejki(("127.0.0.1", 0), self.kolejka, token=TOKEN_TESTOWY)
        self.watek_serwera = threading.Thread(
            target=self.serwer.serve_forever,
            kwargs={"poll_interval": 0.02},
            daemon=True,
        )
        self.watek_serwera.start()
        host, port = self.serwer.server_address
        self.kolejka_url = f"http://{host}:{port}"
        self.agent = AtrapaAgenta(stan="wolny", wlaczony=True)

    def tearDown(self) -> None:
        self.agent.zamknij()
        self.serwer.shutdown()
        self.serwer.server_close()
        self.watek_serwera.join(timeout=2.0)
        self.kolejka.zamknij()
        self.tmpdir.cleanup()

    def _dodaj_zadanie(self) -> str:
        zid = self.kolejka.generuj_id()
        plik = self.kolejka.sciezka_dla_uploadu(zid)
        plik.write_bytes(b"audio-data")
        self.kolejka.dodaj_z_uploadu(
            zadanie_id=zid,
            typ="transkrypcja",
            nazwa="nagranie.wav",
            sciezka_pliku=plik,
        )
        return zid

    def test_formatuj_srt(self) -> None:
        srt = formatuj_srt([(0.0, 2.5, "Cześć"), (2.5, 65.125, "Test napisów")])
        self.assertIn("1\n00:00:00,000 --> 00:00:02,500\nCześć", srt)
        self.assertIn("2\n00:00:02,500 --> 00:01:05,125\nTest napisów", srt)

    def test_worker_pc_nie_bierze_zadania_gdy_stan_nie_jest_wolny(self) -> None:
        zid = self._dodaj_zadanie()
        self.agent.ustaw(stan="praca", wlaczony=True)

        konfig = KonfiguracjaWorkera(
            rola="pc",
            kolejka_url=self.kolejka_url,
            kolejka_token=TOKEN_TESTOWY,
            agent_url=self.agent.url,
        )
        worker = Worker(konfig, uruchom_proces_fn=uruchom_atrape_procesu(0.05))
        self.assertEqual(worker.wykonaj_jeden_cykl(), "pc_zajety")
        self.assertEqual(self.kolejka.pobierz_zadanie(zid)["stan"], "czeka")

        # Stan 'wolny', ale wlaczony=False -> nadal nie bierze.
        self.agent.ustaw(stan="wolny", wlaczony=False)
        self.assertEqual(worker.wykonaj_jeden_cykl(), "pc_zajety")

    def test_worker_pc_przerywa_zadanie_i_zabija_proces_gdy_stan_przestaje_byc_wolny(self) -> None:
        zid = self._dodaj_zadanie()
        procesy: list[subprocess.Popen[Any]] = []
        baza_uruchom = uruchom_atrape_procesu(30.0)

        def sledz_proces(*args: Any) -> subprocess.Popen[Any]:
            p = baza_uruchom(*args)
            procesy.append(p)
            return p

        konfig = KonfiguracjaWorkera(
            rola="pc",
            kolejka_url=self.kolejka_url,
            kolejka_token=TOKEN_TESTOWY,
            agent_url=self.agent.url,
            interwal_agenta_s=0.05,
            interwal_zycia_s=1.0,
            krok_nadzoru_s=0.02,
        )
        worker = Worker(konfig, uruchom_proces_fn=sledz_proces)

        # W osobnym wątku zmieniamy stan PC na 'gra', gdy proces transkrypcji już działa.
        def uruchom_gre() -> None:
            for _ in range(100):
                if procesy:
                    break
                time.sleep(0.01)
            time.sleep(0.08)
            self.agent.ustaw(stan="gra")

        t = threading.Thread(target=uruchom_gre, daemon=True)
        t.start()
        wynik = worker.wykonaj_jeden_cykl()
        t.join(timeout=2.0)

        self.assertEqual(wynik, "przerwane_pc")
        self.assertEqual(len(procesy), 1)
        # Proces potomny musi być natychmiast zabity (nie żyje).
        self.assertIsNotNone(procesy[0].poll())
        # Zadanie wróciło do 'czeka' bez liczenia próby.
        stan = self.kolejka.pobierz_zadanie(zid)
        self.assertEqual(stan["stan"], "czeka")
        self.assertEqual(stan["proby"], 0)

    def test_worker_zabija_proces_gdy_sygnal_zycia_zwraca_409(self) -> None:
        zid = self._dodaj_zadanie()
        procesy: list[subprocess.Popen[Any]] = []
        baza_uruchom = uruchom_atrape_procesu(30.0)

        def sledz_proces(*args: Any) -> subprocess.Popen[Any]:
            p = baza_uruchom(*args)
            procesy.append(p)
            return p

        konfig = KonfiguracjaWorkera(
            rola="cpu",
            kolejka_url=self.kolejka_url,
            kolejka_token=TOKEN_TESTOWY,
            interwal_zycia_s=0.05,
            krok_nadzoru_s=0.02,
        )
        worker = Worker(konfig, uruchom_proces_fn=sledz_proces)

        # W trakcie pracy ręcznie przesuwamy zegar serwera tak, aby dzierżawa wygasła -> /zyje zwróci 409.
        def uniewaznij_dzierzawe() -> None:
            for _ in range(100):
                if procesy:
                    break
                time.sleep(0.01)
            self.teraz = datetime(2026, 6, 15, 13, 5, 0)

        t = threading.Thread(target=uniewaznij_dzierzawe, daemon=True)
        t.start()
        wynik = worker.wykonaj_jeden_cykl()
        t.join(timeout=2.0)

        self.assertEqual(wynik, "konflikt")
        self.assertEqual(len(procesy), 1)
        self.assertIsNotNone(procesy[0].poll())
        # Zadanie wróciło do 'czeka' bez liczenia próby.
        stan = self.kolejka.pobierz_zadanie(zid)
        self.assertEqual(stan["stan"], "czeka")
        self.assertEqual(stan["proby"], 0)

    def test_worker_cpu_zarzadza_lock_plik_i_zapisuje_wynik(self) -> None:
        zid = self._dodaj_zadanie()
        lock_plik = self.root / "locks" / "gaming-node-kolejka.lock"
        lock_widziany_w_trakcie = False
        baza_uruchom = uruchom_atrape_procesu(0.1, wynik_tekst="Wynik CPU", jezyk="pl")

        def sprawdz_lock_i_uruchom(*args: Any) -> subprocess.Popen[Any]:
            nonlocal lock_widziany_w_trakcie
            lock_widziany_w_trakcie = lock_plik.is_file()
            return baza_uruchom(*args)

        konfig = KonfiguracjaWorkera(
            rola="cpu",
            kolejka_url=self.kolejka_url,
            kolejka_token=TOKEN_TESTOWY,
            lock_plik=lock_plik,
            interwal_locka_s=0.05,
            krok_nadzoru_s=0.02,
        )
        worker = Worker(konfig, uruchom_proces_fn=sprawdz_lock_i_uruchom)
        wynik = worker.wykonaj_jeden_cykl()

        self.assertEqual(wynik, "gotowe")
        self.assertTrue(lock_widziany_w_trakcie)
        self.assertFalse(lock_plik.exists())
        _, tresc = self.kolejka.pobierz_wynik(zid)
        self.assertEqual(tresc, "Wynik CPU")

    def test_ponawianie_wysylki_wyniku_po_chwilowym_bledzie_sieci(self) -> None:
        zid = self._dodaj_zadanie()
        klient = KlientKolejki(self.kolejka_url, TOKEN_TESTOWY)
        oryginalna = klient.wyslij_wynik
        proby = {"licznik": 0}

        def niestabilna_wysylka(*args: Any, **kwargs: Any) -> None:
            proby["licznik"] += 1
            if proby["licznik"] < 3:
                raise BladSieci("chwilowy brak sieci")
            oryginalna(*args, **kwargs)

        klient.wyslij_wynik = niestabilna_wysylka  # type: ignore[method-assign]

        konfig = KonfiguracjaWorkera(
            rola="cpu",
            kolejka_url=self.kolejka_url,
            kolejka_token=TOKEN_TESTOWY,
            krok_nadzoru_s=0.02,
            liczba_prob_wyniku=4,
            opoznienie_ponowienia_s=0.01,
        )
        worker = Worker(
            konfig,
            klient=klient,
            uruchom_proces_fn=uruchom_atrape_procesu(0.05, wynik_tekst="Ocalony wynik"),
        )
        self.assertEqual(worker.wykonaj_jeden_cykl(), "gotowe")
        self.assertEqual(proby["licznik"], 3)
        _, tresc = self.kolejka.pobierz_wynik(zid)
        self.assertEqual(tresc, "Ocalony wynik")


if __name__ == "__main__":
    unittest.main()
