"""Testy podzakładki Media -> Rolki (walidacja, CRUD, uszkodzony plik, API HTTP)."""
import json
import os
import sys
import tempfile
import threading
import types
import unittest
import urllib.error
import urllib.request
from datetime import datetime
from http.server import ThreadingHTTPServer
from unittest import mock

_START_DIR = tempfile.TemporaryDirectory()
os.environ.setdefault("DATA_DIR", _START_DIR.name)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    import numpy  # noqa: F401
except ImportError:
    sys.modules["numpy"] = types.ModuleType("numpy")

import app  # noqa: E402


class BazaRolki(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.object(app, "DATA_DIR", self.tmp.name)
        p.start()
        self.addCleanup(p.stop)
        app._rolki_uwagi.clear()

    def sciezka(self, nazwa="rolki.json"):
        return os.path.join(self.tmp.name, nazwa)


class TestRolkiWalidacja(BazaRolki):
    def test_domyslne_pola_i_poprawny_wpis(self):
        w = app.rolki_zapisz({"typ": "pomysl", "tytul": "  Nowy   hook  "})["wpis"]
        self.assertTrue(w["id"])
        self.assertEqual(w["typ"], "pomysl")
        self.assertEqual(w["tytul"], "Nowy hook")
        self.assertEqual(w["tresc"], "")
        self.assertEqual(w["gra"], "Lasso Safari")
        self.assertEqual(w["status"], "nowy")
        # poprawny znacznik ISO
        datetime.fromisoformat(w["zmieniono"])

    def test_walidacja_tytulu(self):
        for zly in ({}, {"typ": "pomysl"}, {"typ": "pomysl", "tytul": ""}, {"typ": "pomysl", "tytul": "   "},
                    {"typ": "pomysl", "tytul": 123}, {"typ": "pomysl", "tytul": "a" * 201}):
            with self.assertRaises(ValueError, msg=repr(zly)):
                app.rolki_zapisz(zly)
        ok = app.rolki_zapisz({"typ": "pomysl", "tytul": "a" * 200})["wpis"]
        self.assertEqual(len(ok["tytul"]), 200)

    def test_walidacja_typu_i_statusu(self):
        for zly_typ in (None, "", "film", "shorts", 1):
            with self.assertRaises(ValueError, msg=repr(zly_typ)):
                app.rolki_zapisz({"typ": zly_typ, "tytul": "Test"})
        for zly_st in ("archiwum", "done", 0):
            with self.assertRaises(ValueError, msg=repr(zly_st)):
                app.rolki_zapisz({"typ": "post", "tytul": "Test", "status": zly_st})
        for typ in ("pomysl", "scenariusz", "post"):
            for st in ("nowy", "w_pracy", "gotowe", "opublikowane"):
                w = app.rolki_zapisz({"typ": typ, "tytul": f"{typ}-{st}", "status": st})["wpis"]
                self.assertEqual((w["typ"], w["status"]), (typ, st))

    def test_walidacja_tresci_i_gry(self):
        tresc_ok = "Linia 1\r\nLinia 2\n" + "x" * (10000 - 16)
        w = app.rolki_zapisz({"typ": "scenariusz", "tytul": "Scena", "tresc": tresc_ok, "gra": "  Pet Arena  "})["wpis"]
        self.assertEqual(len(w["tresc"]), 10000)
        self.assertNotIn("\r", w["tresc"])
        self.assertEqual(w["gra"], "Pet Arena")

        with self.assertRaises(ValueError):
            app.rolki_zapisz({"typ": "scenariusz", "tytul": "Za długi", "tresc": "x" * 10001})
        with self.assertRaises(ValueError):
            app.rolki_zapisz({"typ": "post", "tytul": "Zła treść", "tresc": ["lista"]})
        with self.assertRaises(ValueError):
            app.rolki_zapisz({"typ": "post", "tytul": "Za długa gra", "gra": "g" * 101})
        with self.assertRaises(ValueError):
            app.rolki_zapisz({"typ": "post", "tytul": "Zła gra", "gra": 42})

        w_dom = app.rolki_zapisz({"typ": "post", "tytul": "Pusta gra", "gra": "   "})["wpis"]
        self.assertEqual(w_dom["gra"], "Lasso Safari")

    def test_limit_500_wpisow(self):
        wszystkie = [
            {"id": f"id{i}", "typ": "pomysl", "tytul": f"Wpis {i}", "tresc": "",
             "gra": "Lasso Safari", "status": "nowy", "zmieniono": "2026-12-01T10:00:00+01:00"}
            for i in range(500)
        ]
        with open(self.sciezka(), "w", encoding="utf-8") as f:
            json.dump(wszystkie, f)

        with self.assertRaises(ValueError):
            app.rolki_zapisz({"typ": "pomysl", "tytul": "501."})

        # edycja istniejącego przy limicie nadal działa
        ed = app.rolki_zapisz({"id": "id0", "typ": "post", "tytul": "Zmieniony 0"})["wpis"]
        self.assertEqual(ed["tytul"], "Zmieniony 0")

        # po usunięciu jednego można dodać nowy
        app.rolki_usun("id1")
        nowy = app.rolki_zapisz({"typ": "pomysl", "tytul": "Po usunięciu"})["wpis"]
        self.assertEqual(nowy["tytul"], "Po usunięciu")
        self.assertEqual(len(app.rolki_tab()["wpisy"]), 500)


class TestRolkiCrudIPlik(BazaRolki):
    def test_crud_i_bledy_id(self):
        self.assertEqual(app.rolki_tab(), {"wpisy": []})

        w1 = app.rolki_zapisz({"typ": "pomysl", "tytul": "Pomysł 1", "tresc": "Opis"})["wpis"]
        w2 = app.rolki_zapisz({"typ": "scenariusz", "tytul": "Scena 1", "tresc": "Ujęcie 1\nUjęcie 2"})["wpis"]
        self.assertEqual(len(app.rolki_tab()["wpisy"]), 2)

        # edycja przez pole id
        w1_ed = app.rolki_zapisz({"id": w1["id"], "typ": "post", "tytul": "Post 1", "tresc": "Gotowy tekst", "status": "gotowe"})["wpis"]
        self.assertEqual(w1_ed["id"], w1["id"])
        self.assertEqual(w1_ed["typ"], "post")
        self.assertEqual(w1_ed["status"], "gotowe")

        # zmiana samego statusu
        w2_st = app.rolki_status(w2["id"], "opublikowane")["wpis"]
        self.assertEqual(w2_st["status"], "opublikowane")
        self.assertEqual(w2_st["tytul"], "Scena 1")

        # usuwanie
        app.rolki_usun(w1["id"])
        ids = [x["id"] for x in app.rolki_tab()["wpisy"]]
        self.assertEqual(ids, [w2["id"]])

        # nieistniejące id
        with self.assertRaises(ValueError):
            app.rolki_zapisz({"id": "nieistnieje", "typ": "pomysl", "tytul": "X"})
        with self.assertRaises(ValueError):
            app.rolki_status("nieistnieje", "gotowe")
        with self.assertRaises(ValueError):
            app.rolki_usun("nieistnieje")

    def test_uszkodzony_json_odklada_kopie_bad_i_nie_wywraca(self):
        zepsute = "{to nie jest poprawny json"
        with open(self.sciezka(), "w", encoding="utf-8") as f:
            f.write(zepsute)

        res = app.rolki_tab()
        self.assertEqual(res["wpisy"], [])
        self.assertIn(".bad", res.get("uwaga", ""))
        self.assertFalse(os.path.exists(self.sciezka()))
        self.assertTrue(os.path.exists(self.sciezka("rolki.json.bad")))
        with open(self.sciezka("rolki.json.bad"), encoding="utf-8") as f:
            self.assertEqual(f.read(), zepsute)

        # kolejne uszkodzenie nie nadpisuje poprzedniego .bad
        zepsute2 = '{"nie": "lista"}'
        with open(self.sciezka(), "w", encoding="utf-8") as f:
            f.write(zepsute2)
        res2 = app.rolki_tab()
        self.assertEqual(res2["wpisy"], [])
        bad_pliki = sorted(n for n in os.listdir(self.tmp.name) if n.endswith(".bad"))
        self.assertEqual(len(bad_pliki), 2)
        with open(self.sciezka("rolki.json.bad"), encoding="utf-8") as f:
            self.assertEqual(f.read(), zepsute)

        # po odłożeniu .bad można normalnie zapisać nowy wpis, a .bad zostają nietknięte
        app.rolki_zapisz({"typ": "post", "tytul": "Po naprawie"})
        self.assertEqual(len(app.rolki_tab()["wpisy"]), 1)
        self.assertNotIn("uwaga", app.rolki_tab())
        with open(self.sciezka("rolki.json.bad"), encoding="utf-8") as f:
            self.assertEqual(f.read(), zepsute)

    def test_uszkodzona_struktura_i_zapis_bez_wczesniejszego_odczytu(self):
        zepsute = json.dumps([{"brak_id_i_tytulu": True}])
        with open(self.sciezka(), "w", encoding="utf-8") as f:
            f.write(zepsute)

        # bezpośredni zapis też odkłada .bad zanim zapisze nowy plik
        w = app.rolki_zapisz({"typ": "pomysl", "tytul": "Nowy"})["wpis"]
        self.assertEqual(w["tytul"], "Nowy")
        self.assertTrue(os.path.exists(self.sciezka("rolki.json.bad")))
        with open(self.sciezka("rolki.json.bad"), encoding="utf-8") as f:
            self.assertEqual(f.read(), zepsute)

    def test_blad_odlozenia_bad_blokuje_ciche_nadpisanie(self):
        zepsute = "{uszkodzony"
        with open(self.sciezka(), "w", encoding="utf-8") as f:
            f.write(zepsute)
        with mock.patch.object(app, "_rolki_odloz_bad", side_effect=OSError("brak uprawnień")):
            # odczyt nie wywraca panelu
            res = app.rolki_tab()
            self.assertEqual(res["wpisy"], [])
            self.assertIn("Uszkodzony", res.get("uwaga", ""))
            # zapis nie może po cichu nadpisać uszkodzonego pliku
            with self.assertRaises(RuntimeError):
                app.rolki_zapisz({"typ": "pomysl", "tytul": "Nie nadpisuj"})
        with open(self.sciezka(), encoding="utf-8") as f:
            self.assertEqual(f.read(), zepsute)

    def test_wspolbiezne_zapisy_atomowe(self):
        bledy = []

        def watek(i):
            try:
                app.rolki_zapisz({"typ": "pomysl", "tytul": f"Wątek {i}"})
            except Exception as e:  # noqa: BLE001
                bledy.append(e)

        watki = [threading.Thread(target=watek, args=(i,)) for i in range(12)]
        for t in watki:
            t.start()
        for t in watki:
            t.join()
        self.assertEqual(bledy, [])
        self.assertEqual(len(app.rolki_tab()["wpisy"]), 12)
        tmp_pliki = [n for n in os.listdir(self.tmp.name) if n.startswith(".rolki-")]
        self.assertEqual(tmp_pliki, [])


class TestRolkiHttpApi(BazaRolki):
    def setUp(self):
        super().setUp()
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), app.H)
        self.port = self.srv.server_address[1]
        self.t = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.t.start()
        self.addCleanup(self._stop)

    def _stop(self):
        self.srv.shutdown()
        self.srv.server_close()

    def req(self, path, method="GET", body=None, headers=None):
        h = dict(headers or {})
        data = None
        if body is not None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
            h.setdefault("Content-Type", "application/json")
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(r, timeout=5) as resp:
                raw = resp.read()
                return resp.status, (json.loads(raw) if raw else None)
        except urllib.error.HTTPError as e:
            raw = e.read()
            return e.code, (json.loads(raw) if raw else None)

    def test_tab_media_zwraca_rolki_gdy_serwer_spi(self):
        app.rolki_zapisz({"typ": "scenariusz", "tytul": "Rolka przy śpiącym serwerze"})
        with mock.patch.object(app, "serwer_up", return_value=False), \
             mock.patch.object(app.cache, "get", return_value={"ok": True, "data": {"up": False}}):
            kod, d = self.req("/api/tab/media")
        self.assertEqual(kod, 200)
        self.assertIsNone(d["media"])
        self.assertEqual(len(d["rolki"]["wpisy"]), 1)
        self.assertEqual(d["rolki"]["wpisy"][0]["tytul"], "Rolka przy śpiącym serwerze")

    def test_tab_media_zwraca_serwer_i_rolki_gdy_serwer_dziala(self):
        app.rolki_zapisz({"typ": "pomysl", "tytul": "Pomysł przy działającym serwerze"})

        def fake_cache(key, ttl, fn):
            if key == "serwer":
                return {"ok": True, "data": {"up": True}}
            if key == "media":
                return {"ok": True, "data": {"qbit": {"ok": True, "data": {"torrenty": []}}}}
            return {"ok": False, "error": "unexpected"}

        with mock.patch.object(app, "serwer_up", return_value=True), \
             mock.patch.object(app.cache, "get", side_effect=fake_cache):
            kod, d = self.req("/api/tab/media")
        self.assertEqual(kod, 200)
        self.assertTrue(d["media"]["ok"])
        self.assertEqual(len(d["rolki"]["wpisy"]), 1)
        self.assertEqual(d["rolki"]["wpisy"][0]["tytul"], "Pomysł przy działającym serwerze")

    def test_zabezpieczenia_i_przeplyw_post(self):
        with mock.patch.object(app, "PANEL_TOKEN", "tajny-token-123"):
            # brak Content-Type: application/json -> 415
            kod, _ = self.req("/api/rolki", method="POST", body=b'{"typ":"pomysl","tytul":"X"}',
                              headers={"Content-Type": "text/plain", "X-Panel-Token": "tajny-token-123"})
            self.assertEqual(kod, 415)

            # brak tokenu -> 401
            kod, _ = self.req("/api/rolki", method="POST", body={"typ": "pomysl", "tytul": "X"})
            self.assertEqual(kod, 401)

            # zły token -> 401
            kod, _ = self.req("/api/rolki", method="POST", body={"typ": "pomysl", "tytul": "X"},
                              headers={"X-Panel-Token": "zly"})
            self.assertEqual(kod, 401)

            # poprawny token: dodaj -> edytuj -> zmień status -> usuń
            h = {"X-Panel-Token": "tajny-token-123"}
            kod, d = self.req("/api/rolki", method="POST", body={"typ": "post", "tytul": "Start", "tresc": "Hej!"}, headers=h)
            self.assertEqual(kod, 200)
            rid = d["wpis"]["id"]

            kod, d = self.req(f"/api/rolki/{rid}", method="POST",
                              body={"typ": "post", "tytul": "Start 2", "tresc": "Hej 2!", "gra": "Lasso Safari"}, headers=h)
            self.assertEqual(kod, 200)
            self.assertEqual(d["wpis"]["tytul"], "Start 2")

            kod, d = self.req(f"/api/rolki/{rid}/status", method="POST", body={"status": "gotowe"}, headers=h)
            self.assertEqual(kod, 200)
            self.assertEqual(d["wpis"]["status"], "gotowe")

            # walidacja błędu przez HTTP -> 400
            kod, d = self.req(f"/api/rolki/{rid}/status", method="POST", body={"status": "zly"}, headers=h)
            self.assertEqual(kod, 400)
            self.assertIn("error", d)

            # usuwanie wymaga tokenu
            kod, _ = self.req(f"/api/rolki/{rid}/usun", method="POST", body={})
            self.assertEqual(kod, 401)

            kod, d = self.req(f"/api/rolki/{rid}/usun", method="POST", body={}, headers=h)
            self.assertEqual(kod, 200)
            self.assertTrue(d["ok"])
            self.assertEqual(app.rolki_tab()["wpisy"], [])


if __name__ == "__main__":
    unittest.main()
