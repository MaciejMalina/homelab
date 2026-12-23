"""Testy jednostkowe dla scripts/test_wybudzania.py z lokalną atrapą panelu HTTP."""

from __future__ import annotations

import contextlib
import csv
import importlib.util
import io
import json
import sys
import tempfile
import threading
import unittest
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Optional

# Ładujemy scripts/test_wybudzania.py pod osobną nazwą modułu, aby uniknąć kolizji
# z nazwą pliku testowego tests/test_wybudzania.py w sys.modules.
_SCIEZKA_SKRYPTU = Path(__file__).resolve().parent.parent / "scripts" / "test_wybudzania.py"
_SPEC = importlib.util.spec_from_file_location("skrypt_test_wybudzania", _SCIEZKA_SKRYPTU)
assert _SPEC is not None and _SPEC.loader is not None
tw = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = tw
_SPEC.loader.exec_module(tw)


class ZegarTestowy:
    """Deterministyczny zegar do szybkich testów bez czekania w czasie rzeczywistym."""

    def __init__(self, start_dt: datetime = datetime(2026, 5, 10, 12, 0, 0)) -> None:
        self.dt = start_dt
        self.t = 0.0

    def now(self) -> datetime:
        return self.dt

    def monotonic(self) -> float:
        return self.t

    def sleep(self, sekundy: float) -> None:
        self.t += max(0.0, sekundy)


class AtrapaPanelu:
    """Lokalny serwer HTTP (ThreadingHTTPServer na porcie 0) symulujący API panelu."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.online = True
        self.gpu_obciazenie: Optional[float] = 3.0
        self.brak_pola_gpu = False
        self.pcs_ok = True
        self.stale = False
        self.budz_po_wol = True
        self.odczyty_do_budzenia = 1
        self.odczyty_do_uspienia_w_stabilnosci: Optional[int] = None
        self.blad_post_status: Optional[int] = None
        self.kolejka_odpowiedzi_get: list[dict[str, Any]] = []

        self._odczyty_po_wol = 0
        self._odczyty_po_online = 0

        self.zadania_post: list[dict[str, Any]] = []
        self.zadania_get: list[dict[str, Any]] = []

        atrapa = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _wyslij_json(self, kod: int, dane: dict[str, Any]) -> None:
                tresc = json.dumps(dane).encode("utf-8")
                self.send_response(kod)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(tresc)))
                self.end_headers()
                self.wfile.write(tresc)

            def do_GET(self) -> None:  # noqa: N802
                if self.path != "/api/tab/pc":
                    self._wyslij_json(404, {"error": "not found"})
                    return
                with atrapa.lock:
                    atrapa.zadania_get.append(
                        {
                            "path": self.path,
                            "token": self.headers.get("X-Panel-Token"),
                        }
                    )
                    if atrapa.kolejka_odpowiedzi_get:
                        odp = atrapa.kolejka_odpowiedzi_get.pop(0)
                        self._wyslij_json(200, odp)
                        return

                    if atrapa._odczyty_po_wol > 0:
                        atrapa._odczyty_po_wol -= 1
                        if atrapa._odczyty_po_wol == 0 and atrapa.budz_po_wol:
                            atrapa.online = True
                            atrapa._odczyty_po_online = 0
                    elif atrapa.online and atrapa.odczyty_do_uspienia_w_stabilnosci is not None:
                        atrapa._odczyty_po_online += 1
                        if atrapa._odczyty_po_online >= atrapa.odczyty_do_uspienia_w_stabilnosci:
                            atrapa.online = False

                    odp = atrapa._zbuduj_stan_json()
                self._wyslij_json(200, odp)

            def do_POST(self) -> None:  # noqa: N802
                dlugosc = int(self.headers.get("Content-Length", "0"))
                cialo = self.rfile.read(dlugosc).decode("utf-8")
                with atrapa.lock:
                    atrapa.zadania_post.append(
                        {
                            "path": self.path,
                            "content_type": self.headers.get("Content-Type"),
                            "token": self.headers.get("X-Panel-Token"),
                            "body": cialo,
                        }
                    )
                    if atrapa.blad_post_status is not None:
                        self._wyslij_json(atrapa.blad_post_status, {"ok": False, "error": "awaria panelu"})
                        return
                    if self.path in ("/api/pc/gaming/zasilanie/uspij", "/api/pc/gaming/zasilanie/wylacz"):
                        atrapa.online = False
                        atrapa._odczyty_po_wol = 0
                    elif self.path == "/api/pc/gaming/wol":
                        if atrapa.budz_po_wol and not atrapa.online:
                            atrapa._odczyty_po_wol = max(1, atrapa.odczyty_do_budzenia)
                self._wyslij_json(200, {"ok": True})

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

    def _zbuduj_stan_json(self) -> dict[str, Any]:
        if self.online:
            stan: dict[str, Any] = {"cpu": {"obciazenie": 5.0}}
            if not self.brak_pola_gpu:
                stan["gpu"] = {"obciazenie": self.gpu_obciazenie, "temp": 40.0}
            pc_dane: dict[str, Any] = {
                "id": "gaming",
                "nazwa": "gaming",
                "wol": True,
                "online": True,
                "stan": stan,
                "audio": {},
            }
        else:
            pc_dane = {
                "id": "gaming",
                "nazwa": "gaming",
                "wol": True,
                "online": False,
                "error": "timeout",
            }
        pcs: dict[str, Any] = {"ok": self.pcs_ok, "data": [pc_dane]}
        if self.stale:
            pcs["stale"] = True
        return {"now": 1700000000, "pcs": pcs}

    def zamknij(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2.0)


class TestWybudzania(unittest.TestCase):
    def setUp(self) -> None:
        self.panel = AtrapaPanelu()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.csv_path = Path(self.tmpdir.name) / "wyniki" / "wybudzanie.csv"
        self.zegar = ZegarTestowy()

    def tearDown(self) -> None:
        self.panel.zamknij()
        self.tmpdir.cleanup()

    def _uruchom(
        self,
        args: list[str],
        *,
        now_fn: Optional[Callable[[], datetime]] = None,
        env: Optional[dict[str, str]] = None,
        uzyj_prawdziwego_zegara: bool = False,
    ) -> tuple[int, str]:
        buf = io.StringIO()
        wspolne = [
            "--panel",
            self.panel.url,
            "--csv",
            str(self.csv_path),
            "--limit-offline",
            "0.2",
            "--odstep-przed-wol",
            "0.05",
            "--interwal-wol",
            "0.05",
            "--limit-wol",
            "0.2",
            "--prog-sukcesu",
            "0.15",
            "--stabilnosc",
            "0.08",
            "--co-stabilnosc",
            "0.02",
            "--co-odczyt",
            "0.02",
        ]
        kw: dict[str, Any] = {
            "now_fn": now_fn or self.zegar.now,
            "env": {} if env is None else env,
        }
        if not uzyj_prawdziwego_zegara:
            kw["monotonic_fn"] = self.zegar.monotonic
            kw["sleep_fn"] = self.zegar.sleep

        with contextlib.redirect_stdout(buf):
            kod = tw.main(args + wspolne, **kw)
        return kod, buf.getvalue()

    def _wczytaj_csv(self) -> list[dict[str, str]]:
        with self.csv_path.open("r", encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f))

    def test_udany_cykl_uspij_i_wylacz_oraz_csv(self) -> None:
        kod1, wy1 = self._uruchom(["cykle", "--tryb", "uspij", "--proby", "2", "--potwierdzam"])
        self.assertEqual(kod1, 0, wy1)

        kod2, wy2 = self._uruchom(["cykle", "--tryb", "wylacz", "--proby", "1", "--potwierdzam"])
        self.assertEqual(kod2, 0, wy2)

        sciezki = [p["path"] for p in self.panel.zadania_post]
        self.assertEqual(
            sciezki,
            [
                "/api/pc/gaming/zasilanie/uspij",
                "/api/pc/gaming/wol",
                "/api/pc/gaming/zasilanie/uspij",
                "/api/pc/gaming/wol",
                "/api/pc/gaming/zasilanie/wylacz",
                "/api/pc/gaming/wol",
            ],
        )
        for req in self.panel.zadania_post:
            self.assertEqual(req["content_type"], "application/json")
            self.assertEqual(req["body"], "{}")

        wiersze = self._wczytaj_csv()
        self.assertEqual(len(wiersze), 3)
        self.assertEqual([w["tryb"] for w in wiersze], ["uspij", "uspij", "wylacz"])
        self.assertEqual([w["proba"] for w in wiersze], ["1", "2", "1"])
        self.assertTrue(all(w["stabilny"] == "tak" and w["udana"] == "tak" for w in wiersze))
        self.assertTrue(all(int(w["pakiety"]) >= 1 for w in wiersze))
        # Nagłówek powinien pojawić się w pliku dokładnie raz.
        linie = self.csv_path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(linie[0], ",".join(tw.KOLUMNY_CSV))
        self.assertEqual(len(linie), 4)

    def test_brak_wybudzenia_przerywa_serie_bez_kolejnych_polecen(self) -> None:
        self.panel.budz_po_wol = False
        kod, wyjscie = self._uruchom(["cykle", "--tryb", "uspij", "--proby", "3", "--potwierdzam"])

        self.assertEqual(kod, 1)
        self.assertIn("Co sprawdzić", wyjscie)
        polecenia_zasilania = [p for p in self.panel.zadania_post if "/zasilanie/" in p["path"]]
        pakiety_wol = [p for p in self.panel.zadania_post if p["path"].endswith("/wol")]
        # Tylko jedno uśpienie — po porażce seria musi się natychmiast zatrzymać.
        self.assertEqual(len(polecenia_zasilania), 1)
        self.assertGreaterEqual(len(pakiety_wol), 2)

        wiersze = self._wczytaj_csv()
        self.assertEqual(len(wiersze), 1)
        self.assertEqual(wiersze[0]["udana"], "nie")
        self.assertEqual(wiersze[0]["stabilny"], "nie")
        self.assertEqual(wiersze[0]["czas_s"], "")
        self.assertEqual(int(wiersze[0]["pakiety"]), len(pakiety_wol))

    def test_gpu_zajete_blokuje_wszystkie_post(self) -> None:
        self.panel.gpu_obciazenie = 45.0
        kod, wyjscie = self._uruchom(["cykle", "--tryb", "uspij", "--proby", "2", "--potwierdzam"])

        self.assertEqual(kod, 2)
        self.assertEqual(self.panel.zadania_post, [])
        self.assertIn("GPU", wyjscie)
        self.assertFalse(self.csv_path.exists())

    def test_brak_gpu_odmawia_bez_flagi_i_przepuszcza_z_pomin_gpu(self) -> None:
        self.panel.brak_pola_gpu = True
        kod_odmowa, _ = self._uruchom(["cykle", "--tryb", "uspij", "--proby", "1", "--potwierdzam"])
        self.assertEqual(kod_odmowa, 2)
        self.assertEqual(self.panel.zadania_post, [])

        kod_ok, _ = self._uruchom(
            ["cykle", "--tryb", "uspij", "--proby", "1", "--potwierdzam", "--pomin-gpu"]
        )
        self.assertEqual(kod_ok, 0)
        self.assertEqual(len(self.panel.zadania_post), 2)

    def test_stale_i_ok_false_nie_sa_traktowane_jako_offline(self) -> None:
        # 1) Podczas budzenia: stan stale=true lub ok=false to 'nieznany' -> odmowa, zero POST.
        self.panel.online = False
        self.panel.stale = True
        kod_stale, _ = self._uruchom(["budzenie", "--opis", "po nocy"])
        self.assertEqual(kod_stale, 2)
        self.assertEqual(self.panel.zadania_post, [])

        self.panel.stale = False
        self.panel.pcs_ok = False
        kod_not_ok, _ = self._uruchom(["budzenie", "--opis", "po nocy"])
        self.assertEqual(kod_not_ok, 2)
        self.assertEqual(self.panel.zadania_post, [])

        # 2) W czasie oczekiwania na offline po uśpieniu: same odpowiedzi stale/ok=false nie kończą czekania jako offline.
        self.panel.pcs_ok = True
        self.panel.online = True
        # Najpierw świeży stan online do walidacji przed POST, potem same nieświeże/ok=false.
        swiezy_online = self.panel._zbuduj_stan_json()
        nie_swiezy = {"now": 1, "pcs": {"ok": True, "stale": True, "data": [{"id": "gaming", "online": False}]}}
        blad_ok = {"now": 2, "pcs": {"ok": False, "data": [{"id": "gaming", "online": False}]}}
        self.panel.kolejka_odpowiedzi_get = [swiezy_online] + [nie_swiezy, blad_ok] * 20

        kod_cykl, _ = self._uruchom(["cykle", "--tryb", "uspij", "--proby", "1", "--potwierdzam"])
        self.assertEqual(kod_cykl, 1)
        # Wysłano tylko uspij, NIE wysłano WoL, bo PC nigdy nie zgłosił świeżego offline.
        self.assertEqual([p["path"] for p in self.panel.zadania_post], ["/api/pc/gaming/zasilanie/uspij"])

    def test_noc_blokuje_cykle_i_budzenie_bez_post(self) -> None:
        for dt in (datetime(2026, 5, 10, 22, 45, 0), datetime(2026, 5, 10, 23, 30, 0), datetime(2026, 5, 10, 3, 0, 0)):
            kod, _ = self._uruchom(
                ["cykle", "--tryb", "uspij", "--proby", "1", "--potwierdzam"],
                now_fn=lambda d=dt: d,
            )
            self.assertEqual(kod, 2, f"Oczekiwano odmowy o {dt}")
            self.assertEqual(self.panel.zadania_post, [])

        self.panel.online = False
        for dt in (datetime(2026, 5, 10, 23, 0, 0), datetime(2026, 5, 10, 6, 59, 0)):
            kod, _ = self._uruchom(["budzenie", "--opis", "noc"], now_fn=lambda d=dt: d)
            self.assertEqual(kod, 2, f"Oczekiwano odmowy budzenia o {dt}")
            self.assertEqual(self.panel.zadania_post, [])

    def test_noc_przerywa_przed_kolejna_proba_w_serii(self) -> None:
        czasy = [
            datetime(2026, 5, 10, 22, 44, 0),  # start próby 1 (dozwolony)
            datetime(2026, 5, 10, 22, 44, 10),  # sprawdzenie WoL w próbie 1
            datetime(2026, 5, 10, 22, 44, 30),  # zapis CSV próby 1
            datetime(2026, 5, 10, 22, 45, 0),  # start próby 2 -> zakaz (>= 22:45)
        ]
        indeks = {"i": 0}

        def przesuwany_czas() -> datetime:
            i = min(indeks["i"], len(czasy) - 1)
            indeks["i"] += 1
            return czasy[i]

        kod, _ = self._uruchom(
            ["cykle", "--tryb", "uspij", "--proby", "2", "--potwierdzam"],
            now_fn=przesuwany_czas,
        )
        self.assertEqual(kod, 2)
        polecenia_zasilania = [p for p in self.panel.zadania_post if "/zasilanie/" in p["path"]]
        self.assertEqual(len(polecenia_zasilania), 1)
        self.assertEqual(len(self._wczytaj_csv()), 1)

    def test_brak_potwierdzam_odmawia_bez_post(self) -> None:
        kod, wyjscie = self._uruchom(["cykle", "--tryb", "wylacz", "--proby", "2"])
        self.assertEqual(kod, 2)
        self.assertIn("--potwierdzam", wyjscie)
        self.assertEqual(self.panel.zadania_post, [])

    def test_pc_zasypia_w_oknie_stabilnosci_oznacza_nieudana_probe(self) -> None:
        self.panel.odczyty_do_uspienia_w_stabilnosci = 2
        kod, wyjscie = self._uruchom(["cykle", "--tryb", "uspij", "--proby", "2", "--potwierdzam"])

        self.assertEqual(kod, 1)
        self.assertIn("sam zasnął", wyjscie)
        # Druga próba nie powinna wystartować po porażce w oknie stabilności.
        polecenia_zasilania = [p for p in self.panel.zadania_post if "/zasilanie/" in p["path"]]
        self.assertEqual(len(polecenia_zasilania), 1)

        wiersze = self._wczytaj_csv()
        self.assertEqual(len(wiersze), 1)
        self.assertEqual(wiersze[0]["stabilny"], "nie")
        self.assertEqual(wiersze[0]["udana"], "nie")

    def test_obserwuj_liczy_samoczynne_wybudzenia_i_nic_nie_wysyla(self) -> None:
        offline = {"now": 1, "pcs": {"ok": True, "data": [{"id": "gaming", "online": False}]}}
        online = {"now": 2, "pcs": {"ok": True, "data": [{"id": "gaming", "online": True}]}}
        stale = {"now": 3, "pcs": {"ok": True, "stale": True, "data": [{"id": "gaming", "online": False}]}}
        # Sekwencja: offline -> online (#1) -> stale -> online (NIE!) -> offline -> online (#2)
        self.panel.kolejka_odpowiedzi_get = [offline, online, stale, online, offline, online]

        kod, wyjscie = self._uruchom(["obserwuj", "--godziny", "0.001", "--co", "0.7"])
        self.assertEqual(kod, 1)
        self.assertEqual(self.panel.zadania_post, [])
        self.assertIn("samoczynne wybudzenia = 2", wyjscie)

    def test_obserwuj_zero_wybudzen_zwraca_zero(self) -> None:
        self.panel.online = False
        kod, wyjscie = self._uruchom(["obserwuj", "--godziny", "0.001", "--co", "1.5"])
        self.assertEqual(kod, 0)
        self.assertEqual(self.panel.zadania_post, [])
        self.assertIn("samoczynne wybudzenia = 0", wyjscie)

    def test_naglowek_x_panel_token_wysylany_i_nigdy_nie_wypisywany(self) -> None:
        sekret = "tajny-token-testowy-xyz"
        self.panel.online = False
        kod, wyjscie = self._uruchom(
            ["budzenie", "--opis", "po nocy (uspij)"],
            env={"PANEL_TOKEN": sekret},
            uzyj_prawdziwego_zegara=True,
        )
        self.assertEqual(kod, 0, wyjscie)
        self.assertTrue(self.panel.zadania_post)
        self.assertTrue(all(p["token"] == sekret for p in self.panel.zadania_post))
        self.assertTrue(all(g["token"] == sekret for g in self.panel.zadania_get))
        self.assertNotIn(sekret, wyjscie)
        self.assertNotIn(sekret, self.csv_path.read_text(encoding="utf-8"))

    def test_blad_panelu_przy_post_przerywa_serie(self) -> None:
        self.panel.blad_post_status = 500
        kod, wyjscie = self._uruchom(["cykle", "--tryb", "uspij", "--proby", "3", "--potwierdzam"])
        self.assertEqual(kod, 1)
        self.assertEqual(len(self.panel.zadania_post), 1)
        self.assertIn("Co sprawdzić", wyjscie)
        wiersze = self._wczytaj_csv()
        self.assertEqual(len(wiersze), 1)
        self.assertEqual(wiersze[0]["udana"], "nie")

    def test_ctrl_c_konczy_bez_wyjatku_z_informacja_o_stanie(self) -> None:
        def przerwij(_: float) -> None:
            raise KeyboardInterrupt

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            kod = tw.main(
                [
                    "cykle",
                    "--tryb",
                    "uspij",
                    "--proby",
                    "1",
                    "--potwierdzam",
                    "--panel",
                    self.panel.url,
                    "--csv",
                    str(self.csv_path),
                    "--odstep-przed-wol",
                    "1.0",
                ],
                now_fn=self.zegar.now,
                monotonic_fn=self.zegar.monotonic,
                sleep_fn=przerwij,
                env={},
            )
        self.assertEqual(kod, 1)
        self.assertIn("Ctrl+C", buf.getvalue())
        self.assertIn("offline", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
