"""Testy jednostkowe dla kolejka/budzik.py (atrapa agenta i wysyłki WoL)."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from kolejka.budzik import BudzikPC, KonfiguracjaBudzika, zbuduj_magic_packet
from kolejka.rdzen import Kolejka, KonfiguracjaKolejki

MAC_TESTOWY = "00:11:22:33:44:55"


class ZegarBudzika:
    def __init__(self, start: datetime = datetime(2026, 6, 15, 10, 0, 0)) -> None:
        self.dt = start

    def now(self) -> datetime:
        return self.dt

    def sleep(self, sekundy: float) -> None:
        self.dt = self.dt + timedelta(seconds=max(0.0, sekundy))


class TestBudzikPC(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.dane_dir = Path(self.tmpdir.name) / "dane"
        self.zegar = ZegarBudzika()
        self.kolejka = Kolejka(
            KonfiguracjaKolejki(katalog_danych=self.dane_dir),
            now_fn=self.zegar.now,
        )
        self.konfig = KonfiguracjaBudzika(
            pc_mac=MAC_TESTOWY,
            agent_url="http://127.0.0.1:8765",
            lan_broadcast="255.255.255.255",
            interwal_wol_s=20.0,
            limit_budzenia_s=180.0,
            interwal_sprawdzania_s=5.0,
            cooldown_s=1800.0,
        )

    def tearDown(self) -> None:
        self.kolejka.zamknij()
        self.tmpdir.cleanup()

    def _dodaj_zadanie(self) -> None:
        zid = self.kolejka.generuj_id()
        plik = self.kolejka.sciezka_dla_uploadu(zid)
        plik.write_bytes(b"audio")
        self.kolejka.dodaj_z_uploadu(
            zadanie_id=zid,
            typ="transkrypcja",
            nazwa="a.wav",
            sciezka_pliku=plik,
        )

    def test_zbuduj_magic_packet_i_wylaczony_bez_env(self) -> None:
        pakiet = zbuduj_magic_packet(MAC_TESTOWY)
        self.assertEqual(len(pakiet), 102)
        self.assertTrue(pakiet.startswith(b"\xff" * 6))
        self.assertIsNone(KonfiguracjaBudzika.z_env({}))
        self.assertIsNone(KonfiguracjaBudzika.z_env({"PC_MAC": MAC_TESTOWY}))
        self.assertIsNone(KonfiguracjaBudzika.z_env({"AGENT_URL": "http://127.0.0.1:8765"}))

    def test_pc_juz_dziala_nie_wysyla_wol_ani_obudzil(self) -> None:
        self._dodaj_zadanie()
        wol_wywolania: list[tuple[str, str]] = []
        obudzil_wywolania: list[int] = []

        budzik = BudzikPC(
            self.kolejka,
            self.konfig,
            now_fn=self.zegar.now,
            sleep_fn=self.zegar.sleep,
            wyslij_wol_fn=lambda mac, bcast: wol_wywolania.append((mac, bcast)),
            sprawdz_agenta_fn=lambda: True,
            zglos_obudzil_fn=lambda: (obudzil_wywolania.append(1) or 200),
        )

        wynik = budzik.krok()
        self.assertEqual(wynik, "juz_dziala")
        self.assertEqual(wol_wywolania, [])
        self.assertEqual(obudzil_wywolania, [])

    def test_budzi_przez_wol_i_wysyla_obudzil_oraz_trzyma_cooldown_30_min(self) -> None:
        self._dodaj_zadanie()
        wol_wywolania: list[tuple[str, str]] = []
        obudzil_wywolania: list[int] = []
        odpowiedzi = iter([False, False, False, True])

        budzik = BudzikPC(
            self.kolejka,
            self.konfig,
            now_fn=self.zegar.now,
            sleep_fn=self.zegar.sleep,
            wyslij_wol_fn=lambda mac, bcast: wol_wywolania.append((mac, bcast)),
            sprawdz_agenta_fn=lambda: next(odpowiedzi, True),
            zglos_obudzil_fn=lambda: (obudzil_wywolania.append(1) or 200),
        )

        wynik = budzik.krok()
        self.assertEqual(wynik, "obudzony")
        self.assertGreaterEqual(len(wol_wywolania), 1)
        self.assertEqual(len(obudzil_wywolania), 1)

        # Przez 30 min obowiązuje cooldown.
        self.zegar.sleep(1700)
        self.assertEqual(budzik.krok(), "cooldown")
        self.zegar.sleep(105)
        self.assertNotEqual(budzik.krok(), "cooldown")

    def test_409_przy_obudzil_nie_jest_bledem(self) -> None:
        self._dodaj_zadanie()
        odpowiedzi = iter([False, True])
        budzik = BudzikPC(
            self.kolejka,
            self.konfig,
            now_fn=self.zegar.now,
            sleep_fn=self.zegar.sleep,
            wyslij_wol_fn=lambda _m, _b: None,
            sprawdz_agenta_fn=lambda: next(odpowiedzi, True),
            zglos_obudzil_fn=lambda: 409,
        )
        self.assertEqual(budzik.krok(), "przejety")

    def test_timeout_ponawia_wol_co_20s_do_180s_i_ustawia_cooldown(self) -> None:
        self._dodaj_zadanie()
        wol_czasy: list[datetime] = []

        budzik = BudzikPC(
            self.kolejka,
            self.konfig,
            now_fn=self.zegar.now,
            sleep_fn=self.zegar.sleep,
            wyslij_wol_fn=lambda _m, _b: wol_czasy.append(self.zegar.now()),
            sprawdz_agenta_fn=lambda: False,
            zglos_obudzil_fn=lambda: self.fail("Nie wolno wywołać /obudzil po timeout!"),
        )
        self.assertEqual(budzik.krok(), "timeout")
        # W oknie 180 s co 20 s: ok. 9–10 pakietów WoL.
        self.assertGreaterEqual(len(wol_czasy), 9)
        self.assertEqual(budzik.krok(), "cooldown")

    def test_noc_oraz_aktywny_worker_pc_blokuja_budzenie(self) -> None:
        self._dodaj_zadanie()
        wol_wyslano = False

        def wyslij(_m: str, _b: str) -> None:
            nonlocal wol_wyslano
            wol_wyslano = True

        budzik = BudzikPC(
            self.kolejka,
            self.konfig,
            now_fn=self.zegar.now,
            sleep_fn=self.zegar.sleep,
            wyslij_wol_fn=wyslij,
            sprawdz_agenta_fn=lambda: False,
            zglos_obudzil_fn=lambda: 200,
        )

        # W nocy nie budzi.
        self.zegar.dt = datetime(2026, 6, 15, 23, 30, 0)
        self.assertEqual(budzik.krok(), "noc")
        self.assertFalse(wol_wyslano)

        # W dzień, ale worker pc niedawno się odzywał (<= 60 s) -> nie budzi.
        self.zegar.dt = datetime(2026, 6, 16, 10, 0, 0)
        p = self.kolejka.wez_prace("pc")
        assert p is not None
        self.kolejka.zwolnij_zadanie(p["id"], p["przydzial"])
        self.zegar.sleep(30)
        self.assertEqual(budzik.krok(), "pc_aktywny")
        self.assertFalse(wol_wyslano)


if __name__ == "__main__":
    unittest.main()
