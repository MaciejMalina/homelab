"""Testy jednostkowe dla serwer/alerty-uslug.py (tylko stdlib, bez sieci)."""
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

SCIEZKA_MODULU = Path(__file__).resolve().parent / "alerty-uslug.py"
_SPEC = importlib.util.spec_from_file_location("alerty_uslug", SCIEZKA_MODULU)
alerty = importlib.util.module_from_spec(_SPEC)
sys.modules["alerty_uslug"] = alerty
_SPEC.loader.exec_module(alerty)


class TestPrzejsciaStanu(unittest.TestCase):
    """Testy logiki progu 3 błędów, braku duplikatów, powrotu i nieudanej wysyłki."""

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.stan_plik = os.path.join(self.tmpdir.name, "stan.json")
        self.uptime_plik = os.path.join(self.tmpdir.name, "uptime")
        with open(self.uptime_plik, "w", encoding="utf-8") as f:
            f.write("1200.00 500.00\n")
        self.lock_plik = os.path.join(self.tmpdir.name, "no-shutdown")
        self.env = {
            "DISCORD_WEBHOOK": "https://example.invalid/webhook-test-secret",
            "ALERT_STATE": self.stan_plik,
            "ALERT_HOST": "172.17.0.1",
        }
        self.uslugi = [
            ("ollama", 11434, "/"),
            ("n8n", 5678, "/healthz"),
        ]

    def tearDown(self):
        self.tmpdir.cleanup()

    def _przebieg(self, statusy, wysylka_ok=True, dry_run=False):
        """Uruchamia jeden przebieg ze sztucznymi wynikami usług i przechwytuje wysyłki."""
        wyslane = []

        def fake_sprawdz(host, port, sciezka):
            for nazwa, p, _ in self.uslugi:
                if p == port:
                    return statusy[nazwa]
            raise AssertionError(f"Nieoczekiwany port: {port}")

        def fake_wyslij(webhook, payload):
            wyslane.append(payload)
            return wysylka_ok

        out = io.StringIO()
        err = io.StringIO()
        rc = alerty.uruchom(
            dry_run=dry_run,
            env=self.env,
            uslugi=self.uslugi,
            lock_plik=self.lock_plik,
            sciezka_uptime=self.uptime_plik,
            sprawdz=fake_sprawdz,
            wyslij=fake_wyslij,
            out=out,
            err=err,
        )
        return rc, wyslane, out.getvalue(), err.getvalue()

    def test_prog_trzech_bledow_i_brak_duplikatow(self):
        awaria = {"ollama": (False, "timeout (5 s)"), "n8n": (True, "HTTP 200")}

        # 1. i 2. błąd — brak alertu
        for spodziewany_licznik in (1, 2):
            rc, wyslane, _, _ = self._przebieg(awaria)
            self.assertEqual(rc, 0)
            self.assertEqual(wyslane, [])
            stan = alerty.wczytaj_stan(self.stan_plik)
            self.assertEqual(stan["ollama"]["bledy"], spodziewany_licznik)
            self.assertFalse(stan["ollama"]["zgloszona"])

        # 3. błąd — jeden alert awarii
        rc, wyslane, _, _ = self._przebieg(awaria)
        self.assertEqual(rc, 0)
        self.assertEqual(len(wyslane), 1)
        embed = wyslane[0]["embeds"][0]
        self.assertIn("ollama", embed["title"])
        self.assertIn("timeout (5 s)", embed["description"])
        stan = alerty.wczytaj_stan(self.stan_plik)
        self.assertTrue(stan["ollama"]["zgloszona"])
        self.assertEqual(stan["ollama"]["bledy"], 3)

        # 4. i 5. błąd — brak duplikatów
        for _ in range(2):
            rc, wyslane, _, _ = self._przebieg(awaria)
            self.assertEqual(rc, 0)
            self.assertEqual(wyslane, [])

    def test_przerwana_seria_bledow_resetuje_licznik(self):
        awaria = {"ollama": (False, "HTTP 502"), "n8n": (True, "HTTP 200")}
        zdrowe = {"ollama": (True, "HTTP 200"), "n8n": (True, "HTTP 200")}

        # 2 błędy, potem OK -> brak alertu i brak „wróciło”
        self._przebieg(awaria)
        self._przebieg(awaria)
        _, wyslane, _, _ = self._przebieg(zdrowe)
        self.assertEqual(wyslane, [])
        self.assertEqual(alerty.wczytaj_stan(self.stan_plik)["ollama"]["bledy"], 0)

        # Kolejne 2 błędy nadal bez alertu, dopiero 3. wysyła
        self._przebieg(awaria)
        _, wyslane2, _, _ = self._przebieg(awaria)
        self.assertEqual(wyslane2, [])
        _, wyslane3, _, _ = self._przebieg(awaria)
        self.assertEqual(len(wyslane3), 1)

    def test_wrocilo_raz_i_kolejna_awaria_od_nowa(self):
        awaria = {"ollama": (False, "HTTP 503"), "n8n": (True, "HTTP 200")}
        zdrowe = {"ollama": (True, "HTTP 200"), "n8n": (True, "HTTP 200")}

        for _ in range(3):
            self._przebieg(awaria)

        # Powrót -> jedna wiadomość „wróciło”
        rc, wyslane, _, _ = self._przebieg(zdrowe)
        self.assertEqual(rc, 0)
        self.assertEqual(len(wyslane), 1)
        embed = wyslane[0]["embeds"][0]
        self.assertIn("wróciło", embed["title"])
        self.assertIn("ollama", embed["description"])
        stan = alerty.wczytaj_stan(self.stan_plik)
        self.assertFalse(stan["ollama"]["zgloszona"])
        self.assertEqual(stan["ollama"]["bledy"], 0)

        # Następne OK -> bez duplikatu
        _, wyslane_ok, _, _ = self._przebieg(zdrowe)
        self.assertEqual(wyslane_ok, [])

        # Kolejna awaria wymaga znów 3 kolejnych błędów
        self._przebieg(awaria)
        _, wyslane_2, _, _ = self._przebieg(awaria)
        self.assertEqual(wyslane_2, [])
        _, wyslane_3, _, _ = self._przebieg(awaria)
        self.assertEqual(len(wyslane_3), 1)

    def test_nieudana_wysylka_ponawia_w_nastepnym_przebiegu(self):
        awaria = {"ollama": (False, "timeout (5 s)"), "n8n": (True, "HTTP 200")}
        zdrowe = {"ollama": (True, "HTTP 200"), "n8n": (True, "HTTP 200")}

        self._przebieg(awaria)
        self._przebieg(awaria)

        # 3. błąd, ale wysyłka na Discord nie udaje się
        rc, wyslane, _, _ = self._przebieg(awaria, wysylka_ok=False)
        self.assertEqual(rc, 0)
        self.assertEqual(len(wyslane), 1)
        stan = alerty.wczytaj_stan(self.stan_plik)
        self.assertFalse(stan["ollama"]["zgloszona"])
        self.assertEqual(stan["ollama"]["bledy"], 3)

        # 4. błąd — ponawia wysyłkę i tym razem się udaje
        rc, wyslane, _, _ = self._przebieg(awaria, wysylka_ok=True)
        self.assertEqual(rc, 0)
        self.assertEqual(len(wyslane), 1)
        stan = alerty.wczytaj_stan(self.stan_plik)
        self.assertTrue(stan["ollama"]["zgloszona"])

        # 5. błąd — już zgłoszone, bez duplikatu
        _, wyslane, _, _ = self._przebieg(awaria, wysylka_ok=True)
        self.assertEqual(wyslane, [])

        # Powrót, ale wysyłka „wróciło” nie udaje się -> flaga zgloszona zostaje True
        _, wyslane, _, _ = self._przebieg(zdrowe, wysylka_ok=False)
        self.assertEqual(len(wyslane), 1)
        stan = alerty.wczytaj_stan(self.stan_plik)
        self.assertTrue(stan["ollama"]["zgloszona"])

        # Następne OK — ponawia „wróciło” i zeruje flagę
        _, wyslane, _, _ = self._przebieg(zdrowe, wysylka_ok=True)
        self.assertEqual(len(wyslane), 1)
        self.assertIn("wróciło", wyslane[0]["embeds"][0]["title"])
        self.assertFalse(alerty.wczytaj_stan(self.stan_plik)["ollama"]["zgloszona"])

    def test_nieudana_wysylka_awarii_a_potem_ok_bez_wrocilo(self):
        awaria = {"ollama": (False, "HTTP 500"), "n8n": (True, "HTTP 200")}
        zdrowe = {"ollama": (True, "HTTP 200"), "n8n": (True, "HTTP 200")}

        self._przebieg(awaria)
        self._przebieg(awaria)
        self._przebieg(awaria, wysylka_ok=False)  # nie udało się zgłosić awarii

        # Usługa wróciła, zanim alert dotarł -> nie wysyłamy „wróciło”
        _, wyslane, _, _ = self._przebieg(zdrowe, wysylka_ok=True)
        self.assertEqual(wyslane, [])
        self.assertEqual(alerty.wczytaj_stan(self.stan_plik)["ollama"]["bledy"], 0)

    def test_zbiorcza_wiadomosc_dla_wielu_uslug(self):
        obie_awaria = {"ollama": (False, "HTTP 500"), "n8n": (False, "timeout (5 s)")}

        self._przebieg(obie_awaria)
        self._przebieg(obie_awaria)
        _, wyslane, _, _ = self._przebieg(obie_awaria)
        self.assertEqual(len(wyslane), 1)
        opis = wyslane[0]["embeds"][0]["description"]
        self.assertIn("ollama", opis)
        self.assertIn("n8n", opis)

        # Jedna wraca, a druga nadal leży -> 1 wiadomość z powrotem tylko jednej
        _, wyslane, _, _ = self._przebieg({"ollama": (True, "HTTP 200"), "n8n": (False, "timeout (5 s)")})
        self.assertEqual(len(wyslane), 1)
        self.assertEqual(len(wyslane[0]["embeds"]), 1)
        self.assertIn("ollama", wyslane[0]["embeds"][0]["description"])
        self.assertNotIn("n8n", wyslane[0]["embeds"][0]["description"])

    def test_zbiorcza_wiadomosc_awaria_i_powrot_w_jednym_przebiegu(self):
        # ollama ma już zgłoszoną awarię, n8n ma 2 błędy
        alerty.zapisz_stan(
            self.stan_plik,
            {
                "ollama": {"bledy": 3, "zgloszona": True},
                "n8n": {"bledy": 2, "zgloszona": False},
            },
        )
        _, wyslane, _, _ = self._przebieg({"ollama": (True, "HTTP 200"), "n8n": (False, "HTTP 502")})
        self.assertEqual(len(wyslane), 1)
        embeds = wyslane[0]["embeds"]
        self.assertEqual(len(embeds), 2)
        self.assertIn("n8n", embeds[0]["description"])
        self.assertIn("ollama", embeds[1]["description"])


class TestWarunkiIKonfiguracja(unittest.TestCase):
    """Testy uptime, pliku blokady, --dry-run, ładowania webhooka i sprawdzania HTTP."""

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.stan_plik = os.path.join(self.tmpdir.name, "stan.json")
        self.uptime_plik = os.path.join(self.tmpdir.name, "uptime")
        self.lock_plik = os.path.join(self.tmpdir.name, "no-shutdown")

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_ponizej_10_minut_nic_nie_sprawdza(self):
        with open(self.uptime_plik, "w", encoding="utf-8") as f:
            f.write("599.9 100.0\n")
        wywolano = []

        def fake_sprawdz(*args):
            wywolano.append(args)
            return False, "HTTP 500"

        rc = alerty.uruchom(
            dry_run=False,
            env={"DISCORD_WEBHOOK": "https://example.invalid/wh", "ALERT_STATE": self.stan_plik},
            lock_plik=self.lock_plik,
            sciezka_uptime=self.uptime_plik,
            sprawdz=fake_sprawdz,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(wywolano, [])
        self.assertFalse(os.path.exists(self.stan_plik))

    def test_plik_blokady_wstrzymuje_sprawdzanie(self):
        with open(self.uptime_plik, "w", encoding="utf-8") as f:
            f.write("3600.0 100.0\n")
        with open(self.lock_plik, "w", encoding="utf-8") as f:
            f.write("backup\n")
        wywolano = []

        rc = alerty.uruchom(
            dry_run=False,
            env={"DISCORD_WEBHOOK": "https://example.invalid/wh", "ALERT_STATE": self.stan_plik},
            lock_plik=self.lock_plik,
            sciezka_uptime=self.uptime_plik,
            sprawdz=lambda *a: wywolano.append(a) or (False, "HTTP 500"),
        )
        self.assertEqual(rc, 0)
        self.assertEqual(wywolano, [])
        self.assertFalse(os.path.exists(self.stan_plik))

    def test_dry_run_ignoruje_uptime_nie_wysyla_i_nie_zapisuje_stanu(self):
        with open(self.uptime_plik, "w", encoding="utf-8") as f:
            f.write("30.0 10.0\n")
        out = io.StringIO()
        err = io.StringIO()
        wyslane = []

        rc = alerty.uruchom(
            dry_run=True,
            env={"ALERT_STATE": self.stan_plik},  # celowo bez DISCORD_WEBHOOK
            uslugi=[("ollama", 11434, "/"), ("n8n", 5678, "/healthz")],
            lock_plik=self.lock_plik,
            sciezka_uptime=self.uptime_plik,
            sprawdz=lambda h, p, s: (True, "HTTP 200") if p == 11434 else (False, "timeout (5 s)"),
            wyslij=lambda w, p: wyslane.append(p) or True,
            out=out,
            err=err,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(wyslane, [])
        self.assertFalse(os.path.exists(self.stan_plik))
        tekst = out.getvalue()
        self.assertIn("ollama", tekst)
        self.assertIn("OK", tekst)
        self.assertIn("n8n", tekst)
        self.assertIn("FAIL", tekst)
        self.assertEqual(err.getvalue(), "")

    def test_wczytaj_webhook_z_pliku_env_i_cudzyslowy(self):
        env_plik = os.path.join(self.tmpdir.name, "test.env")
        with open(env_plik, "w", encoding="utf-8") as f:
            f.write('# komentarz\nINNY=123\nDISCORD_WEBHOOK="https://example.invalid/z-pliku"\n')
        self.assertEqual(
            alerty.wczytaj_webhook({"ALERT_ENV": env_plik}),
            "https://example.invalid/z-pliku",
        )
        # Zmienna środowiskowa ma pierwszeństwo
        self.assertEqual(
            alerty.wczytaj_webhook({"DISCORD_WEBHOOK": "https://example.invalid/z-env", "ALERT_ENV": env_plik}),
            "https://example.invalid/z-env",
        )
        # Pojedyncze cudzysłowy
        with open(env_plik, "w", encoding="utf-8") as f:
            f.write("DISCORD_WEBHOOK='https://example.invalid/single'\n")
        self.assertEqual(
            alerty.wczytaj_webhook({"ALERT_ENV": env_plik}),
            "https://example.invalid/single",
        )

    def test_brak_webhooka_zwraca_1_i_wypisuje_stderr(self):
        with open(self.uptime_plik, "w", encoding="utf-8") as f:
            f.write("1200.0 100.0\n")
        err = io.StringIO()
        rc = alerty.uruchom(
            dry_run=False,
            env={"ALERT_ENV": os.path.join(self.tmpdir.name, "nie-ma.env"), "ALERT_STATE": self.stan_plik},
            lock_plik=self.lock_plik,
            sciezka_uptime=self.uptime_plik,
            sprawdz=lambda *a: (True, "HTTP 200"),
            err=err,
        )
        self.assertEqual(rc, 1)
        self.assertIn("DISCORD_WEBHOOK", err.getvalue())

    def test_sprawdz_usluge_kody_http_i_bledy(self):
        for kod, oczekiwane_ok in [(200, True), (302, True), (401, True), (403, True), (404, True), (500, False), (503, False)]:
            with self.subTest(kod=kod):
                fake_conn = mock.MagicMock()
                fake_conn.getresponse.return_value.status = kod
                with mock.patch.object(alerty.http.client, "HTTPConnection", return_value=fake_conn):
                    ok, opis = alerty.sprawdz_usluge("172.17.0.1", 8010, "/")
                self.assertEqual(ok, oczekiwane_ok)
                self.assertEqual(opis, f"HTTP {kod}")
                fake_conn.close.assert_called_once()

        # Timeout
        fake_conn = mock.MagicMock()
        fake_conn.request.side_effect = TimeoutError()
        with mock.patch.object(alerty.http.client, "HTTPConnection", return_value=fake_conn):
            ok, opis = alerty.sprawdz_usluge("172.17.0.1", 8010, "/", timeout=5)
        self.assertFalse(ok)
        self.assertIn("timeout", opis)

        # Błąd połączenia
        fake_conn = mock.MagicMock()
        fake_conn.request.side_effect = ConnectionRefusedError("odmowa")
        with mock.patch.object(alerty.http.client, "HTTPConnection", return_value=fake_conn):
            ok, opis = alerty.sprawdz_usluge("172.17.0.1", 8010, "/")
        self.assertFalse(ok)
        self.assertIn("błąd połączenia", opis)

    def test_wyslij_discord_ustawia_user_agent_i_nie_ujawnia_url(self):
        sekret_url = "https://discord.com/api/webhooks/123456/TAJNY_TOKEN_XYZ"
        przechwycone_req = []

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_urlopen(req, timeout=None):
            przechwycone_req.append(req)
            return FakeResp()

        with mock.patch.object(alerty.urllib.request, "urlopen", side_effect=fake_urlopen):
            ok = alerty.wyslij_discord(sekret_url, {"embeds": []})
        self.assertTrue(ok)
        self.assertEqual(przechwycone_req[0].get_header("User-agent"), alerty.USER_AGENT)
        self.assertEqual(przechwycone_req[0].get_header("Content-type"), "application/json")

        # Przy błędzie HTTP URL nie może trafić na stderr
        err = io.StringIO()
        http_err = urllib.error.HTTPError(sekret_url, 403, "Forbidden", {}, None)
        with mock.patch.object(alerty.urllib.request, "urlopen", side_effect=http_err):
            ok = alerty.wyslij_discord(sekret_url, {"embeds": []}, err=err)
        self.assertFalse(ok)
        self.assertIn("HTTP 403", err.getvalue())
        self.assertNotIn("TAJNY_TOKEN_XYZ", err.getvalue())
        self.assertNotIn(sekret_url, err.getvalue())


if __name__ == "__main__":
    unittest.main()
