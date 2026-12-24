"""Testy integracyjne serwera HTTP kolejki (kolejka/serwer.py)."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from kolejka.rdzen import Kolejka, KonfiguracjaKolejki
from kolejka.serwer import SerwerKolejki, uruchom_serwer

TOKEN_TESTOWY = "testowy-sekret-kolejki-123"


class TestKolejkaSerwer(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.dane_dir = self.root / "dane"
        self.media_dir = self.root / "media"
        self.media_dir.mkdir(parents=True, exist_ok=True)
        self.teraz = datetime(2026, 6, 15, 14, 0, 0)

        konfig = KonfiguracjaKolejki(
            katalog_danych=self.dane_dir,
            media_root=self.media_dir,
            dzierzawa_s=60.0,
        )
        self.kolejka = Kolejka(konfig, now_fn=lambda: self.teraz)
        self.serwer = SerwerKolejki(
            ("127.0.0.1", 0),
            self.kolejka,
            token=TOKEN_TESTOWY,
            max_mb=0.01,  # ~10 KB do testu limitu MAX_MB
        )
        self.watek = threading.Thread(
            target=self.serwer.serve_forever,
            kwargs={"poll_interval": 0.02},
            daemon=True,
        )
        self.watek.start()
        host, port = self.serwer.server_address
        self.url = f"http://{host}:{port}"

    def tearDown(self) -> None:
        self.serwer.shutdown()
        self.serwer.server_close()
        self.watek.join(timeout=2.0)
        self.kolejka.zamknij()
        self.tmpdir.cleanup()

    def _zapytanie(
        self,
        metoda: str,
        sciezka: str,
        *,
        body: Optional[bytes] = None,
        json_dane: Optional[dict[str, Any]] = None,
        token: Optional[str] = TOKEN_TESTOWY,
        content_type: Optional[str] = None,
    ) -> tuple[int, bytes]:
        naglowki: dict[str, str] = {}
        if token is not None:
            naglowki["X-Token"] = token
        if json_dane is not None:
            body = json.dumps(json_dane).encode("utf-8")
            naglowki["Content-Type"] = "application/json"
        elif content_type:
            naglowki["Content-Type"] = content_type
        if body is not None:
            naglowki["Content-Length"] = str(len(body))
        elif metoda == "POST":
            naglowki["Content-Length"] = "0"

        req = urllib.request.Request(
            f"{self.url}{sciezka}",
            data=body,
            headers=naglowki,
            method=metoda,
        )
        try:
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()

    def test_odmowa_startu_bez_tokena(self) -> None:
        kod = uruchom_serwer(env={})
        self.assertNotEqual(kod, 0)
        with self.assertRaises(ValueError):
            SerwerKolejki(("127.0.0.1", 0), self.kolejka, token="")

    def test_health_bez_tokena_a_reszta_wymaga_tokena(self) -> None:
        kod_h, tresc_h = self._zapytanie("GET", "/api/health", token=None)
        self.assertEqual(kod_h, 200)
        self.assertEqual(json.loads(tresc_h)["ok"], True)

        # Brak tokena i błędny token -> 401.
        for zly in (None, "", "niepoprawny-token"):
            kod_l, _ = self._zapytanie("GET", "/api/zadania", token=zly)
            self.assertEqual(kod_l, 401)
            kod_w, _ = self._zapytanie("POST", "/api/praca/wez", json_dane={"worker": "pc"}, token=zly)
            self.assertEqual(kod_w, 401)

    def test_pelny_cykl_upload_worker_wynik_i_bezpieczna_nazwa_pliku(self) -> None:
        # Złośliwa nazwa pliku klienta nie może trafić na dysk jako ścieżka.
        kod, body = self._zapytanie(
            "POST",
            "/api/zadania?typ=transkrypcja&nazwa=../../zly.wav&jezyk=pl",
            body=b"audio-bajt-12345",
        )
        self.assertEqual(kod, 201)
        zadanie = json.loads(body)
        zid = zadanie["id"]
        # Plik zapisany pod ID zadania wewnątrz katalogu danych.
        self.assertTrue((self.dane_dir / "pliki" / f"{zid}.bin").is_file())
        self.assertFalse((self.root / "zly.wav").exists())

        # Worker pobiera zadanie.
        kod_wez, body_wez = self._zapytanie("POST", "/api/praca/wez", json_dane={"worker": "pc"})
        self.assertEqual(kod_wez, 200)
        praca = json.loads(body_wez)
        przydzial = praca["przydzial"]

        # Brak kolejnych zadań -> 204.
        kod_pusty, _ = self._zapytanie("POST", "/api/praca/wez", json_dane={"worker": "pc"})
        self.assertEqual(kod_pusty, 204)

        # Pobranie pliku z poprawnym i błędnym przydziałem.
        kod_p_ok, plik_bajty = self._zapytanie("GET", f"/api/praca/{zid}/plik?przydzial={przydzial}")
        self.assertEqual(kod_p_ok, 200)
        self.assertEqual(plik_bajty, b"audio-bajt-12345")

        kod_p_zly, _ = self._zapytanie("GET", f"/api/praca/{zid}/plik?przydzial=stary")
        self.assertEqual(kod_p_zly, 409)

        # Sygnał życia.
        kod_zyje, _ = self._zapytanie("POST", f"/api/praca/{zid}/zyje", json_dane={"przydzial": przydzial})
        self.assertEqual(kod_zyje, 200)

        # Odesłanie wyniku.
        kod_wyn, _ = self._zapytanie(
            "POST",
            f"/api/praca/{zid}/wynik",
            json_dane={"przydzial": przydzial, "wynik": "Transkrypcja gotowa"},
        )
        self.assertEqual(kod_wyn, 200)

        # Pobranie wyniku przez klienta.
        kod_get_w, wynik_bajty = self._zapytanie("GET", f"/api/zadania/{zid}/wynik")
        self.assertEqual(kod_get_w, 200)
        self.assertEqual(wynik_bajty.decode("utf-8"), "Transkrypcja gotowa")

        # Stary przydział po zakończeniu -> 409.
        kod_stary, _ = self._zapytanie("POST", f"/api/praca/{zid}/zyje", json_dane={"przydzial": przydzial})
        self.assertEqual(kod_stary, 409)

    def test_limit_max_mb_zwraca_413(self) -> None:
        za_duzy = b"x" * 20_000  # limit to 0.01 MB (~10485 bajtów)
        kod, _ = self._zapytanie("POST", "/api/zadania?typ=transkrypcja&nazwa=duzy.wav", body=za_duzy)
        self.assertEqual(kod, 413)

    def test_z_pliku_media_root_i_delete_nie_kasuje_filmu(self) -> None:
        film = self.media_dir / "test.mkv"
        film.write_bytes(b"video-data")

        kod_zly, _ = self._zapytanie(
            "POST",
            "/api/zadania/z-pliku",
            json_dane={"typ": "napisy", "sciezka": "../poza.mkv"},
        )
        self.assertEqual(kod_zly, 400)

        kod_ok, body = self._zapytanie(
            "POST",
            "/api/zadania/z-pliku",
            json_dane={"typ": "napisy", "sciezka": "test.mkv", "jezyk": "pl"},
        )
        self.assertEqual(kod_ok, 201)
        zid = json.loads(body)["id"]

        kod_del, _ = self._zapytanie("DELETE", f"/api/zadania/{zid}")
        self.assertEqual(kod_del, 200)
        self.assertTrue(film.is_file())


if __name__ == "__main__":
    unittest.main()
