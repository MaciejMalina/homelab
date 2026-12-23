"""
title: Notatki (Obsidian / Nextcloud)
author: Maciej
version: 1.0.0
description: Zapisuje, dopisuje, listuje i odczytuje notatki Markdown (.md) w folderze Nextclouda przez WebDAV, otwieranym w Obsidianie.
"""

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import os
import re
from typing import Any, Dict, List, Optional, Tuple
import unicodedata
from urllib.parse import quote, unquote, urlsplit
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field
import requests


_REQUEST_TIMEOUT = 20
_MAX_TITLE_LENGTH = 100
_MAX_LIST_ITEMS = 50
_DEFAULT_MAX_READ_CHARS = 12000
_WARSAW_TZ_NAME = "Europe/Warsaw"
_REPLACE_TITLE_CHARS_RE = re.compile(r'[:*?"<>|#^[\]]')

_PROPFIND_BODY = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<d:propfind xmlns:d="DAV:">'
    "<d:prop>"
    "<d:getlastmodified/>"
    "<d:resourcetype/>"
    "</d:prop>"
    "</d:propfind>"
)

_DAV_NS = "DAV:"


def _now_formatted() -> str:
    try:
        now = datetime.now(ZoneInfo(_WARSAW_TZ_NAME))
    except Exception:
        now = datetime.now()
    return now.strftime("%Y-%m-%d %H:%M")


def _has_control_chars(text: str) -> bool:
    for ch in text:
        code = ord(ch)
        if code < 32 or code == 127 or unicodedata.category(ch) == "Cc":
            return True
    return False


def _validate_and_normalize_title(title: str) -> Tuple[Optional[str], Optional[str]]:
    if not isinstance(title, str):
        return None, "Błąd: tytuł notatki musi być tekstem."

    if _has_control_chars(title):
        return None, "Błąd: tytuł notatki nie może zawierać znaków sterujących."

    cleaned = title.strip(" ")
    if not cleaned:
        return None, "Błąd: tytuł notatki nie może być pusty."

    if "/" in cleaned or "\\" in cleaned or ".." in cleaned:
        return None, "Błąd: tytuł notatki nie może zawierać '/', '\\' ani '..'."

    if cleaned.startswith("."):
        return None, "Błąd: tytuł notatki nie może zaczynać się od kropki."

    if cleaned.lower().endswith(".md"):
        cleaned = cleaned[:-3].strip(" ")

    if not cleaned:
        return None, "Błąd: tytuł notatki nie może być pusty."

    if cleaned.startswith(".") or ".." in cleaned:
        return None, "Błąd: tytuł notatki nie może zaczynać się od kropki ani zawierać '..'."

    cleaned = _REPLACE_TITLE_CHARS_RE.sub("-", cleaned).strip(" ")

    if not cleaned:
        return None, "Błąd: tytuł notatki nie może być pusty."

    if len(cleaned) > _MAX_TITLE_LENGTH:
        return None, f"Błąd: tytuł notatki jest za długi (maks. {_MAX_TITLE_LENGTH} znaków)."

    return cleaned, None


def _validate_and_split_folder(folder: str) -> Tuple[Optional[List[str]], Optional[str]]:
    if not isinstance(folder, str):
        return None, "Błąd konfiguracji: nieprawidłowa ścieżka folderu w ustawieniach (Valves)."

    if _has_control_chars(folder):
        return None, "Błąd konfiguracji: ścieżka folderu nie może zawierać znaków sterujących."

    if "\\" in folder or ".." in folder:
        return None, "Błąd konfiguracji: ścieżka folderu nie może zawierać '\\' ani '..'."

    trimmed = folder.strip().strip("/")
    if not trimmed:
        return None, "Błąd konfiguracji: nazwa folderu w ustawieniach (Valves) nie może być pusta."

    segments = trimmed.split("/")
    for seg in segments:
        if not seg or not seg.strip() or seg == "." or ".." in seg:
            return (
                None,
                "Błąd konfiguracji: ścieżka folderu zawiera pusty lub niedozwolony segment.",
            )

    return segments, None


def _prepare_config(valves: Any) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    base_url = (valves.nextcloud_url or "").strip().rstrip("/")
    user = (valves.nextcloud_user or "").strip()
    password = valves.nextcloud_app_password or ""

    if not user or not password.strip():
        return (
            None,
            "Brak danych logowania Nextcloud. Uzupełnij nextcloud_user oraz nextcloud_app_password w ustawieniach narzędzia (Valves).",
        )

    if not base_url or not (base_url.startswith("http://") or base_url.startswith("https://")):
        return (
            None,
            "Błąd konfiguracji: nextcloud_url musi zaczynać się od http:// lub https://.",
        )

    folder_segments, folder_err = _validate_and_split_folder(valves.folder)
    if folder_err:
        return None, folder_err

    max_read_chars = valves.max_read_chars
    if not isinstance(max_read_chars, int) or max_read_chars <= 0:
        max_read_chars = _DEFAULT_MAX_READ_CHARS

    return (
        {
            "base_url": base_url,
            "user": user,
            "password": password,
            "folder_segments": folder_segments,
            "folder_display": "/".join(folder_segments),
            "max_read_chars": max_read_chars,
        },
        None,
    )


def _dav_files_base(cfg: Dict[str, Any]) -> str:
    user_enc = quote(cfg["user"], safe="")
    return f"{cfg['base_url']}/remote.php/dav/files/{user_enc}"


def _build_folder_url(cfg: Dict[str, Any], segments: Optional[List[str]] = None) -> str:
    segs = segments if segments is not None else cfg["folder_segments"]
    encoded = "/".join(quote(seg, safe="") for seg in segs)
    return f"{_dav_files_base(cfg)}/{encoded}"


def _build_note_url(cfg: Dict[str, Any], clean_title: str) -> str:
    filename = f"{clean_title}.md"
    return f"{_build_folder_url(cfg)}/{quote(filename, safe='')}"


def _dav_request(
    cfg: Dict[str, Any],
    method: str,
    url: str,
    headers: Optional[Dict[str, str]] = None,
    data: Optional[bytes] = None,
) -> Tuple[Optional[requests.Response], Optional[str]]:
    try:
        response = requests.request(
            method=method,
            url=url,
            headers=headers,
            data=data,
            auth=(cfg["user"], cfg["password"]),
            timeout=_REQUEST_TIMEOUT,
            allow_redirects=False,
        )
        return response, None
    except requests.exceptions.Timeout:
        return None, "Błąd połączenia z Nextcloud: przekroczono limit czasu żądania."
    except requests.exceptions.ConnectionError:
        return None, "Błąd połączenia z Nextcloud: nie udało się połączyć z serwerem."
    except requests.exceptions.RequestException as exc:
        return (
            None,
            f"Błąd komunikacji z Nextcloud ({type(exc).__name__}). Sprawdź połączenie i konfigurację.",
        )


def _common_http_error(status_code: int, action_label: str) -> str:
    if status_code == 401:
        return "Błąd uwierzytelniania Nextcloud (401): zły login lub hasło aplikacji."
    if status_code == 403:
        return f"Brak uprawnień w Nextcloud (403) podczas: {action_label}."
    if 300 <= status_code < 400:
        return (
            f"Błąd WebDAV: serwer zwrócił przekierowanie (HTTP {status_code}). "
            "Sprawdź adres nextcloud_url w ustawieniach."
        )
    return f"Błąd WebDAV (HTTP {status_code}) podczas: {action_label}."


def _ensure_folder(cfg: Dict[str, Any]) -> Optional[str]:
    prefix: List[str] = []
    for seg in cfg["folder_segments"]:
        prefix.append(seg)
        url = _build_folder_url(cfg, prefix)
        resp, err = _dav_request(cfg, "MKCOL", url)
        if err:
            return err
        if resp.status_code in (201, 405):
            continue
        return _common_http_error(resp.status_code, "tworzenia folderu notatek")
    return None


def _get_header_ci(headers: Any, name: str) -> Optional[str]:
    if not headers:
        return None
    target = name.lower()
    for key, value in headers.items():
        if str(key).lower() == target:
            return str(value)
    return None


def _parse_http_date(raw_date: Optional[str]) -> Tuple[float, str]:
    if not raw_date or not raw_date.strip():
        return 0.0, "brak daty"
    try:
        dt = parsedate_to_datetime(raw_date.strip())
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        ts = dt.timestamp()
        try:
            display_dt = dt.astimezone(ZoneInfo(_WARSAW_TZ_NAME))
        except Exception:
            display_dt = dt.astimezone()
        return ts, display_dt.strftime("%Y-%m-%d %H:%M")
    except Exception:
        return 0.0, "brak daty"


def _parse_propfind_notes(xml_bytes: bytes) -> Tuple[Optional[List[Dict[str, Any]]], Optional[str]]:
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return None, "Błąd odczytu listy notatek: nieprawidłowa odpowiedź XML z serwera WebDAV."

    notes: List[Dict[str, Any]] = []
    response_tag = f"{{{_DAV_NS}}}response"
    href_tag = f"{{{_DAV_NS}}}href"
    propstat_tag = f"{{{_DAV_NS}}}propstat"
    status_tag = f"{{{_DAV_NS}}}status"
    prop_tag = f"{{{_DAV_NS}}}prop"
    resourcetype_tag = f"{{{_DAV_NS}}}resourcetype"
    collection_tag = f"{{{_DAV_NS}}}collection"
    lastmod_tag = f"{{{_DAV_NS}}}getlastmodified"

    for resp_el in root.findall(response_tag):
        href_el = resp_el.find(href_tag)
        if href_el is None or not href_el.text:
            continue

        raw_href = href_el.text.strip()
        is_collection = raw_href.endswith("/")
        raw_lastmod: Optional[str] = None

        for propstat_el in resp_el.findall(propstat_tag):
            status_el = propstat_el.find(status_tag)
            if status_el is not None and status_el.text and " 200 " not in status_el.text:
                continue
            prop_el = propstat_el.find(prop_tag)
            if prop_el is None:
                continue
            rt_el = prop_el.find(resourcetype_tag)
            if rt_el is not None and rt_el.find(collection_tag) is not None:
                is_collection = True
            lm_el = prop_el.find(lastmod_tag)
            if lm_el is not None and lm_el.text:
                raw_lastmod = lm_el.text

        if is_collection:
            continue

        path = unquote(urlsplit(raw_href).path).rstrip("/")
        filename = path.rsplit("/", 1)[-1] if path else ""
        if not filename or filename.startswith(".") or not filename.lower().endswith(".md"):
            continue

        title = filename[:-3]
        if not title:
            continue

        ts, date_str = _parse_http_date(raw_lastmod)
        notes.append({"title": title, "ts": ts, "date": date_str})

    notes.sort(key=lambda item: (-item["ts"], item["title"].lower()))
    return notes, None


def _default_nextcloud_url() -> str:
    ip = os.environ.get("SERVER_TS_IP", "").strip()
    return f"http://{ip}:8081" if ip else ""


class Tools:
    class Valves(BaseModel):
        nextcloud_url: str = Field(
            default_factory=_default_nextcloud_url,
            description="Adres URL serwera Nextcloud (np. http://<SERVER_TS_IP>:8081).",
        )
        nextcloud_user: str = Field(
            default="",
            description="Login użytkownika Nextcloud.",
        )
        nextcloud_app_password: str = Field(
            default="",
            json_schema_extra={"input": {"type": "password"}},
            description="Hasło aplikacji Nextcloud (WebDAV).",
        )
        folder: str = Field(
            default="Notatki-AI",
            description="Folder na notatki Markdown w Nextcloud (np. Notatki-AI).",
        )
        max_read_chars: int = Field(
            default=_DEFAULT_MAX_READ_CHARS,
            description="Maksymalna liczba znaków zwracana podczas odczytu notatki.",
        )

    def __init__(self) -> None:
        self.valves = self.Valves()

    def create_note(self, title: str, content: str) -> str:
        """
        Tworzy nową notatkę Markdown (.md) w skonfigurowanym folderze Nextcloud z nagłówkiem YAML zawierającym datę utworzenia. Nie nadpisuje istniejącej notatki.

        :param title: Tytuł nowej notatki (bez ścieżki i rozszerzenia .md, maks. 100 znaków).
        :param content: Treść notatki w formacie Markdown.
        :return: Komunikat o utworzeniu notatki lub opis błędu.
        """
        try:
            cfg, cfg_err = _prepare_config(self.valves)
            if cfg_err:
                return cfg_err

            clean_title, title_err = _validate_and_normalize_title(title)
            if title_err:
                return title_err

            folder_err = _ensure_folder(cfg)
            if folder_err:
                return folder_err

            timestamp = _now_formatted()
            note_text = f"---\nutworzono: {timestamp}\n---\n"
            if isinstance(content, str):
                cleaned_content = content.lstrip("\r\n")
                if cleaned_content:
                    note_text += f"\n{cleaned_content}"
                    if not note_text.endswith("\n"):
                        note_text += "\n"

            url = _build_note_url(cfg, clean_title)
            headers = {
                "Content-Type": "text/markdown; charset=utf-8",
                "If-None-Match": "*",
            }
            resp, err = _dav_request(
                cfg,
                "PUT",
                url,
                headers=headers,
                data=note_text.encode("utf-8"),
            )
            if err:
                return err

            if resp.status_code in (200, 201, 204):
                return f"Utworzono notatkę „{clean_title}” w folderze {cfg['folder_display']}."
            if resp.status_code == 412:
                return (
                    f"Notatka „{clean_title}” już istnieje i nie została nadpisana. "
                    "Użyj append_note, aby dopisać do niej treść."
                )
            return _common_http_error(resp.status_code, f"tworzenia notatki „{clean_title}”")
        except Exception as exc:
            return f"Nieoczekiwany błąd podczas tworzenia notatki ({type(exc).__name__})."

    def append_note(self, title: str, content: str) -> str:
        """
        Dopisuje nową sekcję z aktualną datą i godziną na końcu istniejącej notatki Markdown.

        :param title: Tytuł istniejącej notatki (bez ścieżki i rozszerzenia .md).
        :param content: Treść do dopisania w nowej sekcji.
        :return: Komunikat o dopisaniu treści lub opis błędu.
        """
        try:
            cfg, cfg_err = _prepare_config(self.valves)
            if cfg_err:
                return cfg_err

            clean_title, title_err = _validate_and_normalize_title(title)
            if title_err:
                return title_err

            if not isinstance(content, str) or not content.strip():
                return "Błąd: treść do dopisania nie może być pusta."

            url = _build_note_url(cfg, clean_title)
            cleaned_addition = content.strip("\r\n")

            for attempt in range(2):
                get_resp, err = _dav_request(cfg, "GET", url)
                if err:
                    return err

                if get_resp.status_code == 404:
                    return (
                        f"Notatka „{clean_title}” nie istnieje. "
                        "Użyj create_note, aby ją utworzyć."
                    )
                if get_resp.status_code != 200:
                    return _common_http_error(
                        get_resp.status_code,
                        f"odczytu notatki „{clean_title}” przed dopisaniem",
                    )

                existing = get_resp.content.decode("utf-8", "replace")
                etag = _get_header_ci(get_resp.headers, "ETag")

                timestamp = _now_formatted()
                section = f"## {timestamp}\n\n{cleaned_addition}\n"
                base = existing.rstrip("\r\n")
                updated = f"{base}\n\n{section}" if base else section

                put_headers: Dict[str, str] = {
                    "Content-Type": "text/markdown; charset=utf-8",
                }
                if etag:
                    put_headers["If-Match"] = etag

                put_resp, put_err = _dav_request(
                    cfg,
                    "PUT",
                    url,
                    headers=put_headers,
                    data=updated.encode("utf-8"),
                )
                if put_err:
                    return put_err

                if put_resp.status_code in (200, 201, 204):
                    return f"Dopisano treść do notatki „{clean_title}”."
                if put_resp.status_code == 412:
                    if attempt == 0:
                        continue
                    return (
                        f"Konflikt zapisu (412): notatka „{clean_title}” została zmieniona "
                        "równolegle. Spróbuj ponownie."
                    )
                return _common_http_error(
                    put_resp.status_code,
                    f"zapisu notatki „{clean_title}”",
                )

            return f"Nie udało się dopisać treści do notatki „{clean_title}”."
        except Exception as exc:
            return f"Nieoczekiwany błąd podczas dopisywania do notatki ({type(exc).__name__})."

    def list_notes(self, query: str = "") -> str:
        """
        Zwraca listę notatek Markdown (.md) w skonfigurowanym folderze Nextcloud, posortowaną od najnowszej, z opcjonalnym filtrowaniem po nazwie.

        :param query: Opcjonalny fragment nazwy notatki do filtrowania (bez rozróżniania wielkości liter).
        :return: Lista notatek z datami modyfikacji lub komunikat o braku notatek / błędzie.
        """
        try:
            cfg, cfg_err = _prepare_config(self.valves)
            if cfg_err:
                return cfg_err

            url = f"{_build_folder_url(cfg)}/"
            headers = {
                "Depth": "1",
                "Content-Type": "application/xml; charset=utf-8",
            }
            resp, err = _dav_request(
                cfg,
                "PROPFIND",
                url,
                headers=headers,
                data=_PROPFIND_BODY.encode("utf-8"),
            )
            if err:
                return err

            if resp.status_code == 404:
                return f"Folder notatek „{cfg['folder_display']}” nie istnieje lub jest pusty."
            if resp.status_code not in (200, 207):
                return _common_http_error(resp.status_code, "pobierania listy notatek")

            notes, parse_err = _parse_propfind_notes(resp.content)
            if parse_err:
                return parse_err

            if not notes:
                return f"Folder notatek „{cfg['folder_display']}” jest pusty."

            filter_text = query.strip() if isinstance(query, str) else ""
            if filter_text:
                needle = filter_text.lower()
                filtered = [item for item in notes if needle in item["title"].lower()]
                if not filtered:
                    return f"Nie znaleziono notatek pasujących do zapytania „{filter_text}”."
            else:
                filtered = notes

            shown = filtered[:_MAX_LIST_ITEMS]
            lines = [f"- {item['title']} ({item['date']})" for item in shown]
            header = f"Notatki w folderze {cfg['folder_display']} ({len(filtered)}):"
            if len(filtered) > _MAX_LIST_ITEMS:
                lines.append(
                    f"... pokazano {_MAX_LIST_ITEMS} najnowszych z {len(filtered)} "
                    "(użyj parametru query, aby zawęzić wyniki)."
                )
            return header + "\n" + "\n".join(lines)
        except Exception as exc:
            return f"Nieoczekiwany błąd podczas listowania notatek ({type(exc).__name__})."

    def read_note(self, title: str) -> str:
        """
        Odczytuje treść wskazanej notatki Markdown z Nextcloud (z obcięciem do limitu znaków z ustawień).

        :param title: Tytuł notatki do odczytania (bez ścieżki i rozszerzenia .md).
        :return: Treść notatki (ewentualnie z informacją o obcięciu) lub opis błędu.
        """
        try:
            cfg, cfg_err = _prepare_config(self.valves)
            if cfg_err:
                return cfg_err

            clean_title, title_err = _validate_and_normalize_title(title)
            if title_err:
                return title_err

            url = _build_note_url(cfg, clean_title)
            resp, err = _dav_request(cfg, "GET", url)
            if err:
                return err

            if resp.status_code == 404:
                return f"Nie znaleziono notatki „{clean_title}”."
            if resp.status_code != 200:
                return _common_http_error(resp.status_code, f"odczytu notatki „{clean_title}”")

            text = resp.content.decode("utf-8", "replace")
            max_chars = cfg["max_read_chars"]
            if len(text) > max_chars:
                return (
                    f"{text[:max_chars]}\n\n"
                    f"[Obcięto treść notatki: pokazano pierwsze {max_chars} z {len(text)} znaków]"
                )
            return text
        except Exception as exc:
            return f"Nieoczekiwany błąd podczas odczytu notatki ({type(exc).__name__})."
