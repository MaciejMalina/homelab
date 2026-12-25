from datetime import datetime, timezone
from email.utils import format_datetime
import inspect
import os
import re
import sys
import unittest
from unittest.mock import patch
from urllib.parse import quote, unquote, urlsplit
from xml.sax.saxutils import escape as xml_escape

import requests

# Dodaj katalog testu do sys.path, aby testy działały także z korzenia repo.
_TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

import notatki  # noqa: E402
from notatki import Tools  # noqa: E402


class FakeResponse:
    def __init__(
        self,
        status_code: int,
        content: bytes = b"",
        headers: dict | None = None,
        forbid_text_attr: bool = False,
    ) -> None:
        self.status_code = status_code
        self.content = content
        self.headers = headers or {}
        self._forbid_text_attr = forbid_text_attr

    @property
    def text(self) -> str:
        if self._forbid_text_attr:
            raise AssertionError("Kod nie powinien używać response.text zamiast response.content.decode('utf-8', 'replace').")
        # Symulacja domyślnego ISO-8859-1 w requests, żeby wychwycić użycie .text przy UTF-8.
        return self.content.decode("latin-1")


class InMemoryWebDAV:
    """Prosta atrapa WebDAV Nextcloud w pamięci na potrzeby testów."""

    def __init__(
        self,
        valid_user: str = "maciej",
        valid_password: str = "super-tajne-haslo-app",
        forbid_text_attr: bool = True,
    ) -> None:
        self.valid_user = valid_user
        self.valid_password = valid_password
        self.forbid_text_attr = forbid_text_attr
        self.folders: set[str] = set()
        self.files: dict[str, dict] = {}
        self.calls: list[dict] = []
        self._etag_seq = 0
        self._now_ts = 1765890000  # stały punkt startowy do deterministycznego sortowania
        self.inject_412_once = False

    def _next_etag(self) -> str:
        self._etag_seq += 1
        return f'"etag-{self._etag_seq}"'

    def _next_mtime(self) -> datetime:
        self._now_ts += 60
        return datetime.fromtimestamp(self._now_ts, tz=timezone.utc)

    def _extract_rel_path(self, url: str) -> str:
        path = urlsplit(url).path
        prefix = f"/remote.php/dav/files/{quote(self.valid_user, safe='')}/"
        if not path.startswith(prefix):
            raise AssertionError(f"Nieoczekiwana ścieżka WebDAV: {path}")
        raw_rel = path[len(prefix) :].rstrip("/")
        return "/".join(unquote(seg) for seg in raw_rel.split("/") if seg != "")

    def request(
        self,
        method: str,
        url: str,
        headers: dict | None = None,
        data: bytes | None = None,
        auth: tuple[str, str] | None = None,
        timeout: int | None = None,
        allow_redirects: bool | None = None,
    ) -> FakeResponse:
        headers = headers or {}
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": dict(headers),
                "data": data,
                "auth": auth,
                "timeout": timeout,
                "allow_redirects": allow_redirects,
            }
        )

        if auth != (self.valid_user, self.valid_password):
            return FakeResponse(401, b"Unauthorized", forbid_text_attr=self.forbid_text_attr)

        rel = self._extract_rel_path(url)
        method_up = method.upper()

        if method_up == "MKCOL":
            if rel in self.folders:
                return FakeResponse(405, b"Already exists", forbid_text_attr=self.forbid_text_attr)
            parent = rel.rsplit("/", 1)[0] if "/" in rel else ""
            if parent and parent not in self.folders:
                return FakeResponse(409, b"Parent missing", forbid_text_attr=self.forbid_text_attr)
            self.folders.add(rel)
            return FakeResponse(201, b"Created", forbid_text_attr=self.forbid_text_attr)

        if method_up == "PUT":
            parent = rel.rsplit("/", 1)[0] if "/" in rel else ""
            if parent and parent not in self.folders:
                return FakeResponse(409, b"Folder missing", forbid_text_attr=self.forbid_text_attr)

            if headers.get("If-None-Match") == "*" and rel in self.files:
                return FakeResponse(412, b"Precondition Failed", forbid_text_attr=self.forbid_text_attr)

            if "If-Match" in headers:
                if self.inject_412_once:
                    self.inject_412_once = False
                    if rel in self.files:
                        self.files[rel]["etag"] = self._next_etag()
                    return FakeResponse(412, b"ETag mismatch", forbid_text_attr=self.forbid_text_attr)
                current = self.files.get(rel)
                if not current or headers["If-Match"] != current["etag"]:
                    return FakeResponse(412, b"ETag mismatch", forbid_text_attr=self.forbid_text_attr)

            existed = rel in self.files
            etag = self._next_etag()
            self.files[rel] = {
                "content": data if isinstance(data, bytes) else b"",
                "etag": etag,
                "mtime": self._next_mtime(),
            }
            return FakeResponse(
                204 if existed else 201,
                b"",
                headers={"ETag": etag},
                forbid_text_attr=self.forbid_text_attr,
            )

        if method_up == "GET":
            entry = self.files.get(rel)
            if not entry:
                return FakeResponse(404, b"Not Found", forbid_text_attr=self.forbid_text_attr)
            return FakeResponse(
                200,
                entry["content"],
                headers={"ETag": entry["etag"]},
                forbid_text_attr=self.forbid_text_attr,
            )

        if method_up == "PROPFIND":
            if rel not in self.folders:
                return FakeResponse(404, b"Not Found", forbid_text_attr=self.forbid_text_attr)
            base_href = f"/remote.php/dav/files/{quote(self.valid_user, safe='')}"
            encoded_folder = "/".join(quote(seg, safe="") for seg in rel.split("/"))
            responses_xml = [
                (
                    "<d:response>"
                    f"<d:href>{xml_escape(base_href + '/' + encoded_folder + '/')}</d:href>"
                    "<d:propstat>"
                    "<d:prop><d:resourcetype><d:collection/></d:resourcetype></d:prop>"
                    "<d:status>HTTP/1.1 200 OK</d:status>"
                    "</d:propstat>"
                    "</d:response>"
                )
            ]
            prefix = rel + "/"
            for fpath, entry in self.files.items():
                if not fpath.startswith(prefix):
                    continue
                remainder = fpath[len(prefix) :]
                if "/" in remainder:
                    continue
                href = f"{base_href}/{encoded_folder}/{quote(remainder, safe='')}"
                http_date = format_datetime(entry["mtime"], usegmt=True)
                responses_xml.append(
                    "<d:response>"
                    f"<d:href>{xml_escape(href)}</d:href>"
                    "<d:propstat>"
                    "<d:prop>"
                    f"<d:getlastmodified>{xml_escape(http_date)}</d:getlastmodified>"
                    "<d:resourcetype/>"
                    "</d:prop>"
                    "<d:status>HTTP/1.1 200 OK</d:status>"
                    "</d:propstat>"
                    "</d:response>"
                )
            for sub in self.folders:
                if not sub.startswith(prefix):
                    continue
                remainder = sub[len(prefix) :]
                if "/" in remainder:
                    continue
                href = f"{base_href}/{encoded_folder}/{quote(remainder, safe='')}/"
                responses_xml.append(
                    "<d:response>"
                    f"<d:href>{xml_escape(href)}</d:href>"
                    "<d:propstat>"
                    "<d:prop><d:resourcetype><d:collection/></d:resourcetype></d:prop>"
                    "<d:status>HTTP/1.1 200 OK</d:status>"
                    "</d:propstat>"
                    "</d:response>"
                )
            body = (
                '<?xml version="1.0" encoding="utf-8"?>'
                '<d:multistatus xmlns:d="DAV:">'
                + "".join(responses_xml)
                + "</d:multistatus>"
            ).encode("utf-8")
            return FakeResponse(207, body, forbid_text_attr=self.forbid_text_attr)

        return FakeResponse(405, b"Method Not Allowed", forbid_text_attr=self.forbid_text_attr)


class TestNotatkiTool(unittest.TestCase):
    def _make_tools(
        self,
        url: str = "http://192.0.2.10:8081",
        user: str = "maciej",
        password: str = "super-tajne-haslo-app",
        folder: str = "Notatki-AI",
        max_read_chars: int = 12000,
    ) -> Tools:
        tools = Tools()
        tools.valves.nextcloud_url = url
        tools.valves.nextcloud_user = user
        tools.valves.nextcloud_app_password = password
        tools.valves.folder = folder
        tools.valves.max_read_chars = max_read_chars
        return tools

    def test_tools_interface_and_valves(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SERVER_TS_IP", None)
            tools = Tools()
            self.assertEqual(tools.valves.nextcloud_url, "")
        with patch.dict(os.environ, {"SERVER_TS_IP": "198.51.100.11"}, clear=False):
            tools = Tools()
            self.assertEqual(tools.valves.nextcloud_url, "http://198.51.100.11:8081")
        public_methods = sorted(
            name
            for name, _ in inspect.getmembers(tools, predicate=inspect.ismethod)
            if not name.startswith("_")
        )
        self.assertEqual(
            public_methods,
            ["append_note", "create_note", "list_notes", "read_note"],
        )
        self.assertEqual(tools.valves.nextcloud_user, "")
        self.assertEqual(tools.valves.nextcloud_app_password, "")
        self.assertEqual(tools.valves.folder, "Notatki-AI")
        self.assertEqual(tools.valves.max_read_chars, 12000)

        schema = Tools.Valves.model_json_schema()
        pw_schema = schema["properties"]["nextcloud_app_password"]
        self.assertEqual(pw_schema.get("input"), {"type": "password"})

    def test_create_and_read_note(self) -> None:
        dav = InMemoryWebDAV()
        tools = self._make_tools(folder="Vault/Notatki-AI")

        with patch("notatki.requests.request", side_effect=dav.request):
            res_create = tools.create_note("Spotkanie.md", "Ustalenia z rozmowy.")
            self.assertIn("Utworzono notatkę", res_create)
            self.assertIn("Spotkanie", res_create)

            # Sprawdź, że MKCOL poszedł segment po segmencie, a PUT miał If-None-Match: *
            methods = [c["method"] for c in dav.calls]
            self.assertEqual(methods, ["MKCOL", "MKCOL", "PUT"])
            self.assertEqual(dav.calls[2]["headers"].get("If-None-Match"), "*")
            for call in dav.calls:
                self.assertEqual(call["timeout"], 20)
                self.assertIs(call["allow_redirects"], False)

            res_read = tools.read_note("Spotkanie")
            self.assertRegex(res_read, r"^---\nutworzono: \d{4}-\d{2}-\d{2} \d{2}:\d{2}\n---")
            self.assertIn("Ustalenia z rozmowy.", res_read)

    def test_create_note_does_not_overwrite_existing(self) -> None:
        dav = InMemoryWebDAV()
        tools = self._make_tools()

        with patch("notatki.requests.request", side_effect=dav.request):
            tools.create_note("Plan", "Pierwotna treść")
            res_second = tools.create_note("Plan", "Nowa treść")
            self.assertIn("już istnieje", res_second)
            self.assertIn("append_note", res_second)

            content = tools.read_note("Plan")
            self.assertIn("Pierwotna treść", content)
            self.assertNotIn("Nowa treść", content)

    def test_append_note_and_retry_on_412(self) -> None:
        dav = InMemoryWebDAV()
        tools = self._make_tools()

        with patch("notatki.requests.request", side_effect=dav.request):
            tools.create_note("Dziennik", "Wpis pierwszy.")
            dav.calls.clear()

            # Wymuś jednorazowy konflikt 412 przy pierwszym PUT
            dav.inject_412_once = True
            res_append = tools.append_note("Dziennik", "Wpis drugi.")
            self.assertIn("Dopisano", res_append)

            methods = [c["method"] for c in dav.calls]
            self.assertEqual(methods, ["GET", "PUT", "GET", "PUT"])
            self.assertIn("If-Match", dav.calls[1]["headers"])
            self.assertIn("If-Match", dav.calls[3]["headers"])
            self.assertNotEqual(
                dav.calls[1]["headers"]["If-Match"],
                dav.calls[3]["headers"]["If-Match"],
            )

            content = tools.read_note("Dziennik")
            self.assertIn("Wpis pierwszy.", content)
            self.assertRegex(content, r"## \d{4}-\d{2}-\d{2} \d{2}:\d{2}\n\nWpis drugi\.")

    def test_append_to_nonexistent_note(self) -> None:
        dav = InMemoryWebDAV()
        tools = self._make_tools()

        with patch("notatki.requests.request", side_effect=dav.request):
            res = tools.append_note("Brak", "Tekst")
            self.assertIn("nie istnieje", res)
            self.assertIn("create_note", res)

    def test_list_notes_sorted_and_filtered(self) -> None:
        dav = InMemoryWebDAV()
        tools = self._make_tools()

        with patch("notatki.requests.request", side_effect=dav.request):
            # Folder jeszcze nie istnieje
            missing_msg = tools.list_notes()
            self.assertIn("nie istnieje", missing_msg)

            tools.create_note("Starsza", "1")
            tools.create_note("Projekt Alfa", "2")
            tools.create_note("Projekt Beta", "3")
            # Dodaj plik nie-md i podfolder — nie powinny pojawić się na liście
            dav.files["Notatki-AI/obraz.png"] = {
                "content": b"\x89PNG",
                "etag": '"x"',
                "mtime": datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc),
            }
            dav.folders.add("Notatki-AI/Podfolder")

            # Wymuś konkretne czasy modyfikacji
            dav.files["Notatki-AI/Starsza.md"]["mtime"] = datetime(2026, 12, 10, 8, 0, tzinfo=timezone.utc)
            dav.files["Notatki-AI/Projekt Alfa.md"]["mtime"] = datetime(2026, 12, 15, 9, 30, tzinfo=timezone.utc)
            dav.files["Notatki-AI/Projekt Beta.md"]["mtime"] = datetime(2026, 12, 12, 14, 0, tzinfo=timezone.utc)

            listed = tools.list_notes()
            self.assertNotIn("obraz.png", listed)
            self.assertNotIn("Podfolder", listed)
            self.assertNotIn(".md", listed)

            idx_alfa = listed.index("Projekt Alfa")
            idx_beta = listed.index("Projekt Beta")
            idx_starsza = listed.index("Starsza")
            self.assertLess(idx_alfa, idx_beta)
            self.assertLess(idx_beta, idx_starsza)

            # Filtrowanie bez rozróżniania wielkości liter
            filtered = tools.list_notes(query="pRoJeKt")
            self.assertIn("Projekt Alfa", filtered)
            self.assertIn("Projekt Beta", filtered)
            self.assertNotIn("Starsza", filtered)

            no_match = tools.list_notes(query="nieistniejacy")
            self.assertIn("Nie znaleziono", no_match)

    def test_rejected_titles_and_sanitization(self) -> None:
        dav = InMemoryWebDAV()
        tools = self._make_tools()

        bad_titles = [
            "../x",
            "a/b",
            "a\\b",
            "",
            "   ",
            ".ukryty",
            ".md",
            "foo..bar",
            "linia1\nlinia2",
            "zero\x00znak",
            "a" * 101,
        ]
        with patch("notatki.requests.request", side_effect=dav.request) as mock_req:
            for bad in bad_titles:
                res = tools.create_note(bad, "treść")
                self.assertIn("Błąd", res, f"Powinno odrzucić tytuł: {bad!r}")
            self.assertEqual(mock_req.call_count, 0)

            # Zamiana znaków niedozwolonych na '-'
            ok = tools.create_note('Plan: A*B? "C" <D> | E #1 ^2 [3]', "ok")
            self.assertIn("Utworzono", ok)
            self.assertIn("Notatki-AI/Plan- A-B- -C- -D- - E -1 -2 -3-.md", dav.files)

    def test_invalid_folder_rejected_without_network(self) -> None:
        bad_folders = [
            "../tajne",
            "Vault/../tajne",
            "Vault\\Notatki",
            "Vault//Notatki",
            "",
            "   ",
            "/",
            "///",
            ".",
        ]
        for folder in bad_folders:
            tools = self._make_tools(folder=folder)
            with patch("notatki.requests.request") as mock_req:
                res = tools.list_notes()
                self.assertIn("Błąd konfiguracji", res, f"Powinno odrzucić folder: {folder!r}")
                self.assertEqual(mock_req.call_count, 0)

    def test_missing_credentials_makes_no_requests(self) -> None:
        for user, pw in [("maciej", ""), ("maciej", "   "), ("", "haslo")]:
            tools = self._make_tools(user=user, password=pw)
            with patch("notatki.requests.request") as mock_req:
                res_create = tools.create_note("Test", "Treść")
                res_list = tools.list_notes()
                res_read = tools.read_note("Test")
                res_append = tools.append_note("Test", "Dopisek")
                for res in (res_create, res_list, res_read, res_append):
                    self.assertIn("Valves", res)
                self.assertEqual(mock_req.call_count, 0)

    def test_http_401_unauthorized(self) -> None:
        dav = InMemoryWebDAV(valid_user="maciej", valid_password="poprawne-haslo")
        wrong_pw = "zle-tajne-haslo-999"
        tools = self._make_tools(user="maciej", password=wrong_pw)

        with patch("notatki.requests.request", side_effect=dav.request):
            res = tools.list_notes()
            self.assertIn("zły login lub hasło aplikacji", res)
            self.assertNotIn(wrong_pw, res)
            self.assertNotIn("Authorization", res)

    def test_network_exception_does_not_leak_password(self) -> None:
        secret_pw = "sekretne-haslo-12345"
        tools = self._make_tools(user="maciej", password=secret_pw)
        leaky_exc = requests.exceptions.RequestException(
            f"Failed with Authorization: Basic bWFjaWVqOnNla3JldA== and password={secret_pw}"
        )

        with patch("notatki.requests.request", side_effect=leaky_exc):
            for res in (
                tools.create_note("A", "B"),
                tools.read_note("A"),
                tools.append_note("A", "C"),
                tools.list_notes(),
            ):
                self.assertIn("Błąd", res)
                self.assertNotIn(secret_pw, res)
                self.assertNotIn("Authorization", res)
                self.assertNotIn("bWFjaWVqOnNla3JldA==", res)

    def test_read_note_truncates_long_content(self) -> None:
        dav = InMemoryWebDAV()
        tools = self._make_tools(max_read_chars=50)

        with patch("notatki.requests.request", side_effect=dav.request):
            long_body = "A" * 200
            tools.create_note("Długa", long_body)
            res = tools.read_note("Długa")
            self.assertIn("Obcięto", res)
            self.assertIn("50", res)
            self.assertLess(len(res), len(long_body))

    def test_polish_characters_in_title_and_content(self) -> None:
        dav = InMemoryWebDAV(forbid_text_attr=True)
        tools = self._make_tools(folder="Notatki żółć")
        polish_title = "Zażółć gęślą jaźń ĄĆĘŁŃÓŚŹŻ"
        polish_content = "Treść z polskimi znakami: ąćęłńóśźż ĄĆĘŁŃÓŚŹŻ."
        polish_append = "Dopisek: łódź, źrebię, ćma."

        with patch("notatki.requests.request", side_effect=dav.request):
            res_create = tools.create_note(polish_title, polish_content)
            self.assertIn("Utworzono", res_create)
            self.assertIn(polish_title, res_create)

            # Sprawdź, że segmenty URL były zakodowane procentowo
            put_call = [c for c in dav.calls if c["method"] == "PUT"][0]
            self.assertIn(quote("Notatki żółć", safe=""), put_call["url"])
            self.assertIn(quote(f"{polish_title}.md", safe=""), put_call["url"])

            res_append = tools.append_note(polish_title, polish_append)
            self.assertIn("Dopisano", res_append)

            res_read = tools.read_note(polish_title)
            self.assertIn(polish_content, res_read)
            self.assertIn(polish_append, res_read)

            res_list = tools.list_notes(query="gęślą")
            self.assertIn(polish_title, res_list)

    def test_zoneinfo_fallback_when_tzdata_missing(self) -> None:
        with patch("notatki.ZoneInfo", side_effect=Exception("No tzdata")):
            ts = notatki._now_formatted()
            self.assertTrue(re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$", ts))

    def test_list_notes_limits_to_50_newest(self) -> None:
        dav = InMemoryWebDAV()
        tools = self._make_tools(folder="/Notatki-AI/")

        with patch("notatki.requests.request", side_effect=dav.request):
            dav.folders.add("Notatki-AI")
            for i in range(60):
                dav.files[f"Notatki-AI/Notatka {i:02d}.md"] = {
                    "content": b"x",
                    "etag": f'"e-{i}"',
                    "mtime": datetime(2026, 12, 1, 0, i, tzinfo=timezone.utc),
                }
            res = tools.list_notes()
            bullet_lines = [line for line in res.splitlines() if line.startswith("- ")]
            self.assertEqual(len(bullet_lines), 50)
            self.assertIn("Notatka 59", bullet_lines[0])
            self.assertIn("Notatka 10", bullet_lines[-1])
            self.assertNotIn("Notatka 00", res)
            self.assertIn("pokazano 50", res)

    def test_append_without_etag_omits_if_match(self) -> None:
        calls: list[dict] = []

        def fake_request(method, url, headers=None, data=None, auth=None, timeout=None, allow_redirects=None):
            calls.append({"method": method, "headers": dict(headers or {}), "data": data})
            if method == "GET":
                return FakeResponse(200, b"Start\n", headers={}, forbid_text_attr=True)
            return FakeResponse(204, b"", headers={}, forbid_text_attr=True)

        tools = self._make_tools()
        with patch("notatki.requests.request", side_effect=fake_request):
            res = tools.append_note("BezEtag", "Nowy akapit")
            self.assertIn("Dopisano", res)
            self.assertEqual([c["method"] for c in calls], ["GET", "PUT"])
            self.assertNotIn("If-Match", calls[1]["headers"])
            self.assertIn(b"Nowy akapit", calls[1]["data"])


if __name__ == "__main__":
    unittest.main()
