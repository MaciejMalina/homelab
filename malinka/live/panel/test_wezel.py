"""Testy węzła GPU i kolejki zadań w panelu domowym (biblioteka standardowa + unittest)."""

import os
import sys
import tempfile
import types
import unittest
import urllib.error
from datetime import timezone
from unittest import mock

# Katalog panelu na sys.path, żeby testy działały niezależnie od katalogu roboczego
PANEL_DIR = os.path.dirname(os.path.abspath(__file__))
if PANEL_DIR not in sys.path:
    sys.path.insert(0, PANEL_DIR)

# Izolowany DATA_DIR zanim zrodla/app odczytają zmienne środowiskowe
_TMP_DIR = tempfile.TemporaryDirectory(prefix="jarvis-panel-test-")
os.environ["DATA_DIR"] = _TMP_DIR.name

# Atrapa glos_nauka, jeśli w środowisku testowym brak numpy
try:
    import numpy  # noqa: F401
except ImportError:
    if "glos_nauka" not in sys.modules:
        _atrapa = types.ModuleType("glos_nauka")
        _atrapa.init = lambda *_a, **_kw: None
        _atrapa.model = lambda: None
        _atrapa.statystyki = lambda: {}
        sys.modules["glos_nauka"] = _atrapa

# Na Windows bez pakietu tzdata ZoneInfo("Europe/Warsaw") rzuca ZoneInfoNotFoundError —
# na potrzeby testów podmieniamy wyłącznie gdy brak bazy stref czasowych.
import zoneinfo as _zoneinfo

try:
    _zoneinfo.ZoneInfo("Europe/Warsaw")
except Exception:  # noqa: BLE001
    _oryg_zi = _zoneinfo.ZoneInfo

    def _zi_zastepcze(key):
        try:
            return _oryg_zi(key)
        except Exception:  # noqa: BLE001
            return timezone.utc

    _zoneinfo.ZoneInfo = _zi_zastepcze

import zrodla as Z  # noqa: E402
import app  # noqa: E402


class TestWezelStan(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(
            os.environ,
            {
                "PCS": "gaming|http://192.0.2.10:8765|AA:BB:CC:DD:EE:FF;laptop|http://192.0.2.20:8765|",
                "WEZEL_PC": "gaming",
                "AGENT_TOKEN": "test-token",
            },
        )
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def test_wezel_stan_spi_gdy_brak_agenta(self):
        pc = {"id": "gaming", "nazwa": "gaming", "url": "http://192.0.2.10:8765", "mac": "AA:BB:CC:DD:EE:FF"}
        with mock.patch.object(Z, "agent", side_effect=OSError("timed out")):
            st = Z.wezel_stan(pc)
        self.assertEqual(st["stan"], "śpi")
        self.assertFalse(st["online"])
        self.assertEqual(st["powody"], ["agent nie odpowiada"])
        self.assertIsNone(st["doUspieniaS"])

    def test_pc_stan_z_wezlem_offline_daje_spi_tylko_dla_wezel_pc(self):
        with mock.patch.object(Z, "agent", side_effect=urllib.error.URLError("connection refused")):
            wynik = Z.pc_stan(("stan", "audio"), z_wezlem=True)
        po_id = {p["id"]: p for p in wynik}
        self.assertFalse(po_id["gaming"]["online"])
        self.assertIn("wezel", po_id["gaming"])
        self.assertEqual(po_id["gaming"]["wezel"]["stan"], "śpi")
        self.assertFalse(po_id["gaming"]["wezel"]["online"])
        # Laptop nie jest WEZEL_PC — nie dostaje karty węzła
        self.assertNotIn("wezel", po_id["laptop"])

    def test_pc_stan_z_wezlem_online_odczytuje_api_wezel(self):
        def fake_agent(pc, sciezka, **_kw):
            if sciezka == "/api/stan":
                return {"host": pc["nazwa"]}
            if sciezka == "/api/audio":
                return {"glosnosc": 50}
            if sciezka == "/api/wezel":
                return {
                    "stan": "wolny",
                    "sesja": "wezel",
                    "powody": ["obudzony przez: kolejka"],
                    "trybGry": False,
                    "wlaczony": True,
                    "doUspieniaS": 720,
                    "blokady": [],
                    "llm": {"dziala": True, "zajety": False},
                }
            raise AssertionError(f"nieoczekiwana ścieżka {sciezka}")

        with mock.patch.object(Z, "agent", side_effect=fake_agent) as m_agent:
            wynik = Z.pc_stan(("stan", "audio"), z_wezlem=True)
        po_id = {p["id"]: p for p in wynik}
        self.assertTrue(po_id["gaming"]["online"])
        w = po_id["gaming"]["wezel"]
        self.assertEqual(w["stan"], "wolny")
        self.assertTrue(w["online"])
        self.assertEqual(w["doUspieniaS"], 720)
        self.assertFalse(w["trybGry"])
        self.assertTrue(w["wlaczony"])
        self.assertNotIn("wezel", po_id["laptop"])
        # /api/wezel pytane wyłącznie dla gaming, nie dla laptopa
        wezel_wywolania = [c.args[0]["id"] for c in m_agent.call_args_list if c.args[1] == "/api/wezel"]
        self.assertEqual(wezel_wywolania, ["gaming"])


class TestKolejkaStan(unittest.TestCase):
    def setUp(self):
        Z.kolejka_cache_wyczysc()

    def tearDown(self):
        Z.kolejka_cache_wyczysc()

    def test_brak_kolejka_url_wylacza_kolejke(self):
        with mock.patch.dict(os.environ, {"KOLEJKA_URL": "", "KOLEJKA_TOKEN": ""}):
            with mock.patch.object(Z, "zadanie") as m_zad:
                st = Z.kolejka_stan()
        self.assertEqual(st, {"disabled": True})
        m_zad.assert_not_called()

    def test_liczenie_zadan_czekajacych_i_liczonych_oraz_cache_ok(self):
        odp = {
            "zadania": [
                {"id": "1", "stan": "czeka"},
                {"id": "2", "stan": "czeka"},
                {"id": "3", "stan": "przydzielone"},
                {"id": "4", "stan": "gotowe"},
                {"id": "5", "stan": "blad"},
            ]
        }
        zegar = [1000.0]
        with mock.patch.dict(
            os.environ,
            {"KOLEJKA_URL": "http://192.0.2.5:8097", "KOLEJKA_TOKEN": "sekret-kolejki"},
        ):
            with mock.patch.object(Z, "zadanie", return_value=odp) as m_zad:
                st1 = Z.kolejka_stan(teraz_fn=lambda: zegar[0])
                zegar[0] += 4.0  # wciąż w oknie cache 8 s
                st2 = Z.kolejka_stan(teraz_fn=lambda: zegar[0])
                zegar[0] += 6.0  # po 10 s -> ponowne pobranie
                st3 = Z.kolejka_stan(teraz_fn=lambda: zegar[0])

        self.assertEqual(st1, {"disabled": False, "spi": False, "czeka": 2, "liczone": 1})
        self.assertEqual(st2, st1)
        self.assertEqual(st3, st1)
        self.assertEqual(m_zad.call_count, 2)
        args, kwargs = m_zad.call_args_list[0]
        self.assertEqual(args[0], "http://192.0.2.5:8097/api/zadania")
        self.assertEqual(kwargs["headers"], {"X-Token": "sekret-kolejki"})
        self.assertLessEqual(kwargs["timeout"], 3.0)

    def test_serwer_spi_i_odstep_30s_po_bledzie(self):
        zegar = [2000.0]
        with mock.patch.dict(os.environ, {"KOLEJKA_URL": "http://192.0.2.5:8097", "KOLEJKA_TOKEN": "tok"}):
            with mock.patch.object(Z, "zadanie", side_effect=OSError("timed out")) as m_zad:
                st1 = Z.kolejka_stan(teraz_fn=lambda: zegar[0])
                zegar[0] += 15.0  # < 30 s — nie wolno ponawiać
                st2 = Z.kolejka_stan(teraz_fn=lambda: zegar[0])
                zegar[0] += 20.0  # łącznie 35 s >= 30 s — ponowna próba
                st3 = Z.kolejka_stan(teraz_fn=lambda: zegar[0])

        self.assertFalse(st1["disabled"])
        self.assertTrue(st1["spi"])
        self.assertTrue(st2["spi"])
        self.assertTrue(st3["spi"])
        self.assertEqual(m_zad.call_count, 2)


class TestDobranocWezel(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(
            os.environ,
            {
                "PCS": "gaming|http://192.0.2.10:8765|AA:BB:CC:DD:EE:FF;laptop|http://192.0.2.20:8765|",
                "WEZEL_PC": "gaming",
                "PC_USYPIAJ": "gaming",
            },
        )
        self.env.start()
        app.STANOWISKO[:] = []

    def tearDown(self):
        self.env.stop()

    def _uruchom_dobranoc(self, fake_agent):
        with app._dobranoc_lock:
            app._dobranoc.update(id="test-id", do=0.0)
        with (
            mock.patch.object(app.time, "sleep", return_value=None),
            mock.patch.object(app, "serwer_up", return_value=False),
            mock.patch.object(app, "ustaw_ekran"),
            mock.patch.object(app, "_reg_zdarzenie"),
            mock.patch.object(Z, "pamiec_set"),
            mock.patch.object(Z, "agent", side_effect=fake_agent) as m_agent,
        ):
            wyniki = app._dobranoc_wykonaj("test-id")
        return wyniki, m_agent

    def test_dobranoc_pomija_pc_wezla_w_stanie_gra_a_inne_wylacza(self):
        wywolania = []

        def fake_agent(pc, sciezka, method="GET", **_kw):
            wywolania.append((pc["id"], method, sciezka))
            if pc["id"] == "gaming" and sciezka == "/api/wezel":
                return {"stan": "gra", "powody": ["Steam: Gra"]}
            return {"ok": True}

        wyniki, _ = self._uruchom_dobranoc(fake_agent)
        # gaming sprawdzony przez /api/wezel i POMINIĘTY (brak wywołania zasilania)
        self.assertIn(("gaming", "GET", "/api/wezel"), wywolania)
        self.assertFalse(any(pid == "gaming" and sc.startswith("/api/zasilanie/") for pid, _, sc in wywolania))
        self.assertTrue(any("gaming" in w and "gra" in w.lower() for w in wyniki))
        # laptop bez zmian — wyłączany bez pytania o /api/wezel
        self.assertFalse(any(pid == "laptop" and sc == "/api/wezel" for pid, _, sc in wywolania))
        self.assertIn(("laptop", "POST", "/api/zasilanie/wylacz"), wywolania)

    def test_dobranoc_usypia_pc_wezla_gdy_wolny(self):
        wywolania = []

        def fake_agent(pc, sciezka, method="GET", **_kw):
            wywolania.append((pc["id"], method, sciezka))
            if pc["id"] == "gaming" and sciezka == "/api/wezel":
                return {"stan": "wolny", "powody": ["sesja węzła"]}
            return {"ok": True}

        wyniki, _ = self._uruchom_dobranoc(fake_agent)
        self.assertIn(("gaming", "POST", "/api/zasilanie/uspij"), wywolania)
        self.assertTrue(any("gaming: usypiam" == w for w in wyniki))

    def test_dobranoc_gdy_agent_nie_odpowiada_zachowanie_jak_dotychczas(self):
        def fake_agent(_pc, _sciezka, **_kw):
            raise OSError("connection refused")

        wyniki, _ = self._uruchom_dobranoc(fake_agent)
        self.assertTrue(any("gaming: nie odpowiada" in w for w in wyniki))
        self.assertTrue(any("laptop: nie odpowiada" in w for w in wyniki))


class TestTrybIGlosWezel(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(
            os.environ,
            {
                "PCS": "gaming|http://192.0.2.10:8765|AA:BB:CC:DD:EE:FF;laptop|http://192.0.2.20:8765|",
                "WEZEL_PC": "gaming",
            },
        )
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def test_wezel_ustaw_tryb_waliduje_pola_bool_i_przekazuje_do_agenta(self):
        gaming = Z.pc_po_id("gaming")
        laptop = Z.pc_po_id("laptop")
        with mock.patch.object(Z, "agent", return_value={"ok": True, "stan": {"stan": "gra", "trybGry": True, "wlaczony": True}}) as m_agent:
            odp = app.wezel_ustaw_tryb(gaming, {"trybGry": True})
        self.assertTrue(odp["ok"])
        m_agent.assert_called_once_with(gaming, "/api/wezel/tryb", method="POST", body={"trybGry": True}, timeout=6)

        with self.assertRaises(ValueError):
            app.wezel_ustaw_tryb(gaming, {"trybGry": 1})
        with self.assertRaises(ValueError):
            app.wezel_ustaw_tryb(gaming, {"wlaczony": "true"})
        with self.assertRaises(ValueError):
            app.wezel_ustaw_tryb(gaming, {"inne": True})
        with self.assertRaises(ValueError):
            app.wezel_ustaw_tryb(gaming, {})
        with self.assertRaises(ValueError):
            app.wezel_ustaw_tryb(laptop, {"trybGry": True})

    def test_glos_zasilanie_ostrzega_o_grze_tylko_dla_wezla_w_stanie_gra(self):
        with (
            mock.patch.object(Z, "pc_online", return_value=[{"id": "gaming", "nazwa": "gaming", "online": True}]),
            mock.patch.object(Z, "wezel_stan", return_value={"stan": "gra", "online": True}),
        ):
            odp_gra = app._glos_zasilanie("uspij", "uspij gaming")
        self.assertIn("Trwa gra", odp_gra)
        self.assertIn("Powiedz: tak", odp_gra)

        with (
            mock.patch.object(Z, "pc_online", return_value=[{"id": "gaming", "nazwa": "gaming", "online": True}]),
            mock.patch.object(Z, "wezel_stan", return_value={"stan": "wolny", "online": True}),
        ):
            odp_wolny = app._glos_zasilanie("uspij", "uspij gaming")
        self.assertNotIn("Trwa gra", odp_wolny)


if __name__ == "__main__":
    unittest.main()
