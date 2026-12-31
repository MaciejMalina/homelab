"""Testy reguł „backup” i „usluga” — bez sieci i bez wątków (python -m unittest discover -s tests)."""
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

_KATALOG = tempfile.TemporaryDirectory()
os.environ["DATA_DIR"] = _KATALOG.name
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    import numpy  # noqa: F401
except ImportError:
    sys.modules["numpy"] = types.ModuleType("numpy")

import app  # noqa: E402

T = 1_800_000_000.0


class Baza(unittest.TestCase):
    def setUp(self):
        self.pamiec = {}
        self.odpalone = []
        self.teraz = T
        app._reg_mark.clear()
        app._reg_wol["ts"] = 0.0
        for cel, nazwa, nowe in (
                (app.Z, "pamiec_get", lambda k, d=None: self.pamiec.get(k, d)),
                (app.Z, "pamiec_set", self.pamiec.__setitem__),
                (app, "teraz", lambda: self.teraz),
                (app, "reguly", lambda: self.reguly),
                (app, "_reg_start", lambda r, k: self.odpalone.append((r["id"], k)))):
            p = mock.patch.object(cel, nazwa, nowe)
            p.start()
            self.addCleanup(p.stop)

    def regula(self, **gdy):
        self.reguly = [{"id": "r1", "wl": True, "gdy": gdy}]


class TestBackup(Baza):
    def raport(self, godziny_temu=2, linia="Backup OK", host="serwer"):
        self.pamiec["zdrowie"] = {host: {"odebrano": self.teraz, "backup": [
            {"log": "/var/log/backup.log", "zmieniony": self.teraz - godziny_temu * 3600, "ostatnia": linia}]}}

    def setUp(self):
        super().setUp()
        self.regula(typ="backup", godziny=30, filtr="")

    def test_swiezy_udany_cisza(self):
        self.raport()
        app._reg_krok()
        self.assertEqual(self.odpalone, [])

    def test_stary_raz_i_ponownie_po_poprawie(self):
        self.raport(40)
        app._reg_krok()
        app._reg_krok()
        app._reg_mark.clear()   # restart panelu nie powtarza alertu
        app._reg_krok()
        self.assertEqual(len(self.odpalone), 1)
        self.assertEqual(self.odpalone[0][1], {"nazwa": "serwer backup.log", "powod": "ostatni 40 h przed raportem"})
        self.raport(1)
        app._reg_krok()
        self.raport(40)
        app._reg_krok()
        self.assertEqual(len(self.odpalone), 2)

    def test_nieudany(self):
        self.raport(1, "BŁĄD: rsync przerwany")
        app._reg_krok()
        app._reg_krok()
        self.assertEqual(len(self.odpalone), 1)
        self.assertIn("nieudany", self.odpalone[0][1]["powod"])

    def test_zero_bledow_to_sukces(self):
        for linia in ("done, 0 errors", "errors: 0", "Koniec bez błędów"):
            self.raport(1, linia)
            app._reg_krok()
        self.assertEqual(self.odpalone, [])

    def test_slowa_w_logu_bez_falszywych_alertow(self):
        for linia in ("Zakończono bezbłędnie", "brak błędów", "without errors", "failures: 0", "Failed files: 0",
                      "0 files failed", "errors: none", "skopiowano fail2ban i error_pages.tar.gz", "zapis: error.log"):
            self.raport(1, linia)
            app._reg_krok()
        self.assertEqual(self.odpalone, [])
        for linia in ("rsync error: kod 23", "FAILED", "10 errors", "errors: 0, failed: 3", "Backup nieudany",
                      "Nie powiodło się", "error: brak miejsca", "fatal: repo locked."):
            self.odpalone.clear()
            self.pamiec.clear()
            self.raport(1, linia)
            app._reg_krok()
            self.assertEqual(len(self.odpalone), 1, linia)

    def test_dwa_logi_o_tej_samej_nazwie(self):
        self.raport(40)
        self.pamiec["zdrowie"]["serwer"]["backup"].append(
            {"log": "/srv/backup.log", "zmieniony": T - 3600, "ostatnia": "OK"})
        app._reg_krok()
        app._reg_krok()
        self.assertEqual(len(self.odpalone), 1)

    def test_wiek_liczony_do_chwili_raportu(self):
        self.raport(2)
        self.teraz += 6 * 86400
        app._reg_krok()
        self.assertEqual(self.odpalone, [])

    def test_filtr_i_brak_danych(self):
        app._reg_krok()
        self.regula(typ="backup", godziny=30, filtr="malinka")
        self.raport(40)
        app._reg_krok()
        self.assertEqual(self.odpalone, [])

    def test_sprawdz_regule(self):
        b = {"nazwa": "B", "gdy": {"typ": "backup"}, "wtedy": [{"typ": "discord", "tekst": "{nazwa}"}]}
        with mock.patch.object(app.Z, "lista_gniazd", return_value=[]):
            self.assertEqual(app._reg_sprawdz(b)["gdy"], {"typ": "backup", "godziny": 30, "filtr": ""})
            b["gdy"]["godziny"] = 0
            with self.assertRaises(ValueError):
                app._reg_sprawdz(b)


class TestUsluga(Baza):
    def setUp(self):
        super().setUp()
        self.regula(typ="usluga", minuty=5, filtr="")
        self.monitory = [{"nazwa": "Nextcloud", "typ": "http", "stan": "down", "adres": ""}]
        self.up = True
        for cel, nazwa, nowe in ((app.cache, "get", lambda *a: {"ok": True, "data": {"monitory": self.monitory}}),
                                 (app, "serwer_up", lambda: self.up),
                                 (app, "SERVER_IP", "192.0.2.1")):
            p = mock.patch.object(cel, nazwa, nowe)
            p.start()
            self.addCleanup(p.stop)

    def krok(self, minuty):
        self.teraz = T + minuty * 60
        app._reg_krok()

    def test_raz_po_progu_i_ponownie_po_powrocie(self):
        for m in (0, 4):
            self.krok(m)
        self.assertEqual(self.odpalone, [])
        self.krok(5)
        self.krok(10)
        self.assertEqual(self.odpalone, [("r1", {"nazwa": "Nextcloud", "minuty": 5})])
        self.monitory[0]["stan"] = "up"
        self.krok(11)
        self.monitory[0]["stan"] = "down"
        self.krok(12)
        self.krok(17)
        self.assertEqual(len(self.odpalone), 2)

    def test_filtr_i_grupa(self):
        self.reguly[0]["gdy"]["filtr"] = "kuma"
        self.monitory.append({"nazwa": "Kuma grupa", "typ": "group", "stan": "down"})
        self.krok(0)
        self.krok(10)
        self.assertEqual(self.odpalone, [])

    def test_spiacy_serwer_to_nie_awaria(self):
        self.monitory[0]["adres"] = "http://192.0.2.1:80"
        self.up = False
        self.krok(0)
        self.krok(10)
        self.assertEqual(self.odpalone, [])


if __name__ == "__main__":
    unittest.main()
