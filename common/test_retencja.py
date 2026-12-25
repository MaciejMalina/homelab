"""Testy jednostkowe dla retencji nieużywanych obrazów w common/jarvis-zdrowie.py."""
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCIEZKA_MODULU = Path(__file__).resolve().parent / "jarvis-zdrowie.py"
_SPEC = importlib.util.spec_from_file_location("jarvis_zdrowie", SCIEZKA_MODULU)
zdrowie = importlib.util.module_from_spec(_SPEC)
sys.modules["jarvis_zdrowie"] = zdrowie
_SPEC.loader.exec_module(zdrowie)


def _obr(ref, obr_id, utworzony, repo=None):
    return {
        "ref": ref,
        "repo": repo if repo is not None else ref.rsplit(":", 1)[0],
        "id": obr_id,
        "utworzony": utworzony,
    }


class TestObrazyDoUsuniecia(unittest.TestCase):
    """Testy czystej funkcji obrazy_do_usuniecia."""

    def test_nie_usuwa_najnowszego_w_repo(self):
        obrazy = [
            _obr("media-pipeline/render:latest", "sha256:render1", "2026-04-01T10:00:00Z"),
            _obr("app/web:1.0", "sha256:web1", "2026-04-01T10:00:00Z"),
            _obr("app/web:2.0", "sha256:web2", "2026-04-10T10:00:00Z"),
        ]
        stare_daty = {
            "media-pipeline/render:latest": "2026-04-01",
            "app/web:1.0": "2026-04-15",
            "app/web:2.0": "2026-04-15",
        }
        do_us, nowe = zdrowie.obrazy_do_usuniecia(obrazy, set(), stare_daty, "2026-05-01")
        self.assertEqual(do_us, ["app/web:1.0"])
        self.assertNotIn("media-pipeline/render:latest", nowe)
        self.assertNotIn("app/web:2.0", nowe)
        self.assertEqual(nowe, {"app/web:1.0": "2026-04-15"})

    def test_nie_usuwa_uzywanego(self):
        obrazy = [
            _obr("ollama/ollama:0.40.17", "sha256:old", "2026-04-01T10:00:00Z"),
            _obr("ollama/ollama:0.41.0", "sha256:new", "2026-04-20T10:00:00Z"),
        ]
        do_us, nowe = zdrowie.obrazy_do_usuniecia(
            obrazy,
            {"sha256:old"},
            {"ollama/ollama:0.40.17": "2026-04-01"},
            "2026-05-01",
        )
        self.assertEqual(do_us, [])
        self.assertEqual(nowe, {})

    def test_nie_usuwa_rollbackow(self):
        obrazy = [
            _obr("jarvis-rollback/n8n:prev", "sha256:rb1", "2026-03-01T10:00:00Z"),
            _obr("jarvis-rollback/n8n:other", "sha256:rb2", "2026-04-01T10:00:00Z"),
        ]
        do_us, nowe = zdrowie.obrazy_do_usuniecia(
            obrazy,
            set(),
            {"jarvis-rollback/n8n:prev": "2026-03-05"},
            "2026-05-01",
        )
        self.assertEqual(do_us, [])
        self.assertEqual(nowe, {})

    def test_czeka_14_dni(self):
        obrazy = [
            _obr("ghcr.io/foo/bar:1", "sha256:v1", "2026-04-01T10:00:00.123456789Z"),
            _obr("ghcr.io/foo/bar:2", "sha256:v2", "2026-04-10T10:00:00+02:00"),
        ]
        # Dzień 0: nowy kandydat dostaje dzisiejszą datę
        do_us, daty = zdrowie.obrazy_do_usuniecia(obrazy, {"sha256:v2"}, {}, "2026-05-01")
        self.assertEqual(do_us, [])
        self.assertEqual(daty, {"ghcr.io/foo/bar:1": "2026-05-01"})

        # Dzień 13: nadal czeka
        do_us, daty = zdrowie.obrazy_do_usuniecia(obrazy, {"sha256:v2"}, daty, "2026-05-14")
        self.assertEqual(do_us, [])
        self.assertEqual(daty, {"ghcr.io/foo/bar:1": "2026-05-01"})

        # Dzień 14: do usunięcia
        do_us, daty = zdrowie.obrazy_do_usuniecia(obrazy, {"sha256:v2"}, daty, "2026-05-15")
        self.assertEqual(do_us, ["ghcr.io/foo/bar:1"])
        self.assertEqual(daty, {"ghcr.io/foo/bar:1": "2026-05-01"})

    def test_kasuje_wpis_po_powrocie_do_uzycia(self):
        obrazy = [
            _obr("app/svc:1", "sha256:s1", "2026-04-01T10:00:00Z"),
            _obr("app/svc:2", "sha256:s2", "2026-04-10T10:00:00Z"),
        ]
        # Kandydat od 2026-05-01
        _, daty = zdrowie.obrazy_do_usuniecia(obrazy, {"sha256:s2"}, {}, "2026-05-01")
        self.assertEqual(daty, {"app/svc:1": "2026-05-01"})

        # Wraca do użycia 2026-05-10 -> wpis znika
        do_us, daty = zdrowie.obrazy_do_usuniecia(obrazy, {"sha256:s1", "sha256:s2"}, daty, "2026-05-10")
        self.assertEqual(do_us, [])
        self.assertEqual(daty, {})

        # Znowu nieużywany 2026-05-16 -> licznik 14 dni startuje od nowa
        do_us, daty = zdrowie.obrazy_do_usuniecia(obrazy, {"sha256:s2"}, daty, "2026-05-16")
        self.assertEqual(do_us, [])
        self.assertEqual(daty, {"app/svc:1": "2026-05-16"})

    def test_dwa_tagi_tego_samego_id(self):
        dwa_stare = [
            _obr("ollama/ollama:latest", "sha256:old", "2026-04-01T10:00:00Z"),
            _obr("ollama/ollama:0.40.17", "sha256:old", "2026-04-01T10:00:00Z"),
        ]
        # Bez nowszego obrazu o innym id — żaden nie jest kandydatem
        do_us, nowe = zdrowie.obrazy_do_usuniecia(dwa_stare, set(), {}, "2026-05-01")
        self.assertEqual(do_us, [])
        self.assertEqual(nowe, {})

        # Z nowszym obrazem o innym id — oba tagi są kandydatami
        z_nowym = dwa_stare + [_obr("ollama/ollama:0.41.0", "sha256:new", "2026-04-15T10:00:00Z")]
        daty_wej = {"ollama/ollama:latest": "2026-04-15", "ollama/ollama:0.40.17": "2026-04-15"}
        kopia_wej = dict(daty_wej)
        do_us, nowe = zdrowie.obrazy_do_usuniecia(z_nowym, {"sha256:new"}, daty_wej, "2026-05-01")
        self.assertEqual(do_us, ["ollama/ollama:0.40.17", "ollama/ollama:latest"])
        self.assertEqual(nowe, kopia_wej)
        self.assertEqual(daty_wej, kopia_wej)

    def test_pomija_tagi_none(self):
        obrazy = [
            _obr("<none>:<none>", "sha256:d1", "2026-04-01T10:00:00Z", repo="<none>"),
            _obr("app/x:<none>", "sha256:d2", "2026-04-01T10:00:00Z", repo="app/x"),
            _obr("app/x:2", "sha256:d3", "2026-04-10T10:00:00Z", repo="app/x"),
        ]
        do_us, nowe = zdrowie.obrazy_do_usuniecia(obrazy, set(), {}, "2026-05-01")
        self.assertEqual(do_us, [])
        self.assertEqual(nowe, {})


class TestSprzatajNieuzywaneObrazy(unittest.TestCase):
    """Testy zachowania sprzataj_nieuzywane_obrazy przy błędach Dockera i zapisie stanu."""

    def test_blad_listy_kontenerow_lub_obrazow_niczego_nie_usuwa(self):
        with tempfile.TemporaryDirectory() as tmp:
            stan = os.path.join(tmp, "nieuzywane.json")
            wywolania = []

            def fake_sh(*cmd, **kwargs):
                wywolania.append(cmd)
                if cmd[:3] == ("docker", "ps", "-aq"):
                    return 1, "", "daemon down"
                return 0, "", ""

            with mock.patch.object(zdrowie, "NIEUZYWANE_PLIK", stan), \
                 mock.patch.object(zdrowie, "sh", side_effect=fake_sh), \
                 mock.patch.object(zdrowie, "log"):
                usuniete = zdrowie.sprzataj_nieuzywane_obrazy()

            self.assertEqual(usuniete, [])
            self.assertFalse(any(c[:2] == ("docker", "rmi") for c in wywolania))

    def test_usuwa_stary_tag_i_aktualizuje_stan(self):
        with tempfile.TemporaryDirectory() as tmp:
            stan = os.path.join(tmp, "nieuzywane.json")
            with open(stan, "w", encoding="utf-8") as f:
                json.dump({"app/svc:1": "2026-04-01", "app/svc:fail": "2026-04-01"}, f)

            inspekt_obr = json.dumps([
                {"Id": "sha256:1", "Created": "2026-03-01T00:00:00Z", "RepoTags": ["app/svc:1"]},
                {"Id": "sha256:f", "Created": "2026-03-02T00:00:00Z", "RepoTags": ["app/svc:fail"]},
                {"Id": "sha256:2", "Created": "2026-04-01T00:00:00Z", "RepoTags": ["app/svc:2"]},
            ])
            rmi_wywolania = []

            def fake_sh(*cmd, **kwargs):
                if cmd[:2] == ("docker", "ps"):
                    return 0, "cid1", ""
                if cmd[:2] == ("docker", "inspect"):
                    return 0, "sha256:2", ""
                if cmd[:3] == ("docker", "image", "ls"):
                    return 0, "sha256:1\nsha256:f\nsha256:2", ""
                if cmd[:3] == ("docker", "image", "inspect"):
                    return 0, inspekt_obr, ""
                if cmd[:2] == ("docker", "rmi"):
                    rmi_wywolania.append(cmd[2])
                    return (0, "", "") if cmd[2] == "app/svc:1" else (1, "", "conflict")
                raise AssertionError(f"Nieoczekiwana komenda: {cmd}")

            with mock.patch.object(zdrowie, "NIEUZYWANE_PLIK", stan), \
                 mock.patch.object(zdrowie, "sh", side_effect=fake_sh), \
                 mock.patch.object(zdrowie, "log"), \
                 mock.patch.object(zdrowie.time, "strftime", return_value="2026-05-01"):
                usuniete = zdrowie.sprzataj_nieuzywane_obrazy()

            self.assertEqual(usuniete, ["app/svc:1"])
            self.assertEqual(rmi_wywolania, ["app/svc:1", "app/svc:fail"])
            with open(stan, encoding="utf-8") as f:
                zapisane = json.load(f)
            self.assertEqual(zapisane, {"app/svc:fail": "2026-04-01"})


class TestSprzatajRollbacki(unittest.TestCase):
    """Rollback znika po 7 dniach, ale tylko gdy kontener działa poprawnie."""

    def test_usuwa_po_tygodniu_tylko_bez_problemow(self):
        stany = {
            "dobry": (0, '{"Running": true, "Health": {"Status": "healthy"}}|0', ""),
            "chory": (0, '{"Running": true, "Health": {"Status": "unhealthy"}}|0', ""),
            "petla": (0, '{"Running": true}|5', ""),
            "usuniety": (1, "", "Error: No such object: usuniety"),
            "swiezy": (0, '{"Running": true}|0', ""),
        }
        rmi = []

        def fake_sh(*cmd, **kwargs):
            if cmd[:2] == ("docker", "images"):
                return 0, "\n".join(f"jarvis-rollback/{n}" for n in stany), ""
            if cmd[:2] == ("docker", "inspect"):
                return stany[cmd[-1]]
            if cmd[:2] == ("docker", "rmi"):
                rmi.append(cmd[2].split("/")[1].split(":")[0])
                return 0, "", ""
            raise AssertionError(f"Nieoczekiwana komenda: {cmd}")

        with tempfile.TemporaryDirectory() as tmp:
            stan = os.path.join(tmp, "rollback.json")
            tydzien_temu = (zdrowie.date.today() - __import__("datetime").timedelta(days=7)).isoformat()
            with open(stan, "w", encoding="utf-8") as f:
                json.dump({n: tydzien_temu for n in stany if n != "swiezy"}, f)
            with mock.patch.object(zdrowie, "ROLLBACK_PLIK", stan), \
                 mock.patch.object(zdrowie, "sh", side_effect=fake_sh), \
                 mock.patch.object(zdrowie, "log"):
                usuniete = zdrowie.sprzataj_rollbacki([])

        self.assertEqual(usuniete, ["dobry", "usuniety"])
        self.assertEqual(rmi, ["dobry", "usuniety"])


if __name__ == "__main__":
    unittest.main()
