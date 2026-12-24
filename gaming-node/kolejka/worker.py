#!/usr/bin/env python3
"""Wspólny worker kolejki zadań GPU/CPU (role: 'pc' oraz 'cpu').

Biblioteka faster_whisper jest importowana wyłącznie wewnątrz procesu potomnego
(--wykonaj-whisper), dzięki czemu główny proces workera i testy jednostkowe
działają wyłącznie na bibliotece standardowej Pythona.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import logging
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Optional, Sequence

logger = logging.getLogger(__name__)

DOMYSLNA_KOLEJKA_URL = "http://127.0.0.1:8097"
DOMYSLNY_AGENT_URL = "http://127.0.0.1:8765"
DOMYSLNY_MODEL = "large-v3-turbo"
DOMYSLNE_CPU_WATKI = 3

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001

_WZORZEC_JEZYKA = re.compile(r"^[a-z]{2,3}$")


class BladKonfliktu(Exception):
    """Serwer zwrócił HTTP 409 (przydział wygasł lub został przejęty)."""


class BladSieci(Exception):
    """Przejściowy błąd komunikacji HTTP z serwerem kolejki."""


def formatuj_czas_srt(sekundy: float) -> str:
    """Zamienia liczbę sekund na znacznik czasu SRT (HH:MM:SS,mmm)."""
    ms_calk = max(0, int(round(sekundy * 1000)))
    godziny, reszta = divmod(ms_calk, 3_600_000)
    minuty, reszta = divmod(reszta, 60_000)
    sek, ms = divmod(reszta, 1000)
    return f"{godziny:02d}:{minuty:02d}:{sek:02d},{ms:03d}"


def formatuj_srt(segmenty: Sequence[tuple[float, float, str]]) -> str:
    """Buduje poprawny tekst SRT z listy krotek (start_s, koniec_s, tekst)."""
    bloki: list[str] = []
    numer = 1
    for start, koniec, tekst in segmenty:
        czysty = tekst.strip()
        if not czysty:
            continue
        bloki.append(f"{numer}\n{formatuj_czas_srt(start)} --> {formatuj_czas_srt(koniec)}\n{czysty}\n")
        numer += 1
    return "\n".join(bloki)


@contextmanager
def blokada_uspienia_windows(wlaczona: bool) -> Iterator[None]:
    """Na Windows zapobiega uśpieniu systemu na czas trwania zadania; na innych OS nic nie robi."""
    if not wlaczona or sys.platform != "win32":
        yield
        return
    try:
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
    except Exception as exc:
        logger.warning("Nie udało się ustawić SetThreadExecutionState: %s", exc)
    try:
        yield
    finally:
        try:
            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            kernel32.SetThreadExecutionState(ES_CONTINUOUS)
        except Exception as exc:
            logger.warning("Nie udało się zwolnić SetThreadExecutionState: %s", exc)


def zabij_proces(proc: subprocess.Popen[Any]) -> None:
    """Natychmiast zabija proces potomny (i jego grupę, jeśli dotyczy), aby zwolnić VRAM."""
    if proc.poll() is not None:
        return
    try:
        if sys.platform != "win32":
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except PermissionError:
                proc.kill()
        else:
            proc.kill()
    except OSError:
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=5.0)
    except subprocess.TimeoutExpired:
        logger.warning("Proces potomny PID=%s nie zakończył się w 5 s po SIGKILL.", proc.pid)
    for strumien in (proc.stdout, proc.stderr, proc.stdin):
        if strumien is not None:
            try:
                strumien.close()
            except OSError:
                pass


def _dodaj_biblioteki_cuda() -> None:
    """Na Windows biblioteki CUDA z pakietów pip (nvidia-*) trzeba wskazać ręcznie."""
    if sys.platform != "win32":
        return
    try:
        import nvidia  # type: ignore[import-not-found]
    except ImportError:
        return
    for baza in nvidia.__path__:
        for katalog in Path(baza).glob("*/bin"):
            os.add_dll_directory(str(katalog))
            os.environ["PATH"] = f"{katalog}{os.pathsep}{os.environ['PATH']}"


def _wykonaj_whisper_w_procesie(args: argparse.Namespace) -> int:
    """Punkt wejścia procesu potomnego — jedyne miejsce importujące faster_whisper."""
    _dodaj_biblioteki_cuda()
    from faster_whisper import WhisperModel  # type: ignore[import-not-found]

    cpu_watki = args.cpu_watki if args.device == "cpu" else 0
    model = WhisperModel(
        args.model,
        device=args.device,
        compute_type=args.compute,
        cpu_threads=cpu_watki,
    )
    jezyk_wej = args.jezyk or None
    segmenty_iter, info = model.transcribe(args.plik, language=jezyk_wej, vad_filter=True)
    segmenty = [(float(s.start), float(s.end), str(s.text)) for s in segmenty_iter]

    if args.typ == "napisy":
        wynik_tekst = formatuj_srt(segmenty)
    else:
        wynik_tekst = "\n".join(t.strip() for _, _, t in segmenty if t.strip())

    wykryty_jezyk: Optional[str] = jezyk_wej
    if not wykryty_jezyk and info is not None and getattr(info, "language", None):
        kandydat = str(info.language).strip().lower()
        if _WZORZEC_JEZYKA.match(kandydat):
            wykryty_jezyk = kandydat

    Path(args.wyjscie).write_text(
        json.dumps({"wynik": wynik_tekst, "jezyk": wykryty_jezyk}, ensure_ascii=False),
        encoding="utf-8",
    )
    return 0


class KlientKolejki:
    """Klient HTTP do komunikacji workera z serwerem kolejki."""

    def __init__(self, url: str, token: str, timeout: float = 30.0) -> None:
        self._url = url.rstrip("/")
        self._token = token
        self._timeout = timeout

    def _naglowki(self, json_body: bool = False) -> dict[str, str]:
        naglowki = {"X-Token": self._token, "Accept": "application/json"}
        if json_body:
            naglowki["Content-Type"] = "application/json"
        return naglowki

    def _post_json(self, sciezka: str, payload: dict[str, Any]) -> tuple[int, Optional[dict[str, Any]]]:
        dane = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            f"{self._url}{sciezka}",
            data=dane,
            headers=self._naglowki(json_body=True),
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                if resp.status == 204:
                    return 204, None
                surowe = resp.read()
                if not surowe:
                    return resp.status, None
                return resp.status, json.loads(surowe.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 409:
                raise BladKonfliktu(f"Konflikt przydziału (409) dla {sciezka}") from None
            raise BladSieci(f"Błąd HTTP {exc.code} dla {sciezka}") from None
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise BladSieci(f"Błąd połączenia dla {sciezka}: {exc}") from None

    def wez_prace(self, rola: str) -> Optional[dict[str, Any]]:
        kod, dane = self._post_json("/api/praca/wez", {"worker": rola})
        if kod == 204 or dane is None:
            return None
        return dane

    def pobierz_plik(self, zadanie_id: str, przydzial: str, cel: Path) -> None:
        query = urllib.parse.urlencode({"przydzial": przydzial})
        req = urllib.request.Request(
            f"{self._url}/api/praca/{urllib.parse.quote(zadanie_id, safe='')}/plik?{query}",
            headers={"X-Token": self._token},
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=max(self._timeout, 120.0)) as resp:
                with cel.open("wb") as plik:
                    while True:
                        porcja = resp.read(64 * 1024)
                        if not porcja:
                            break
                        plik.write(porcja)
        except urllib.error.HTTPError as exc:
            if exc.code == 409:
                raise BladKonfliktu("Konflikt przydziału (409) przy pobieraniu pliku.") from None
            raise BladSieci(f"Błąd HTTP {exc.code} przy pobieraniu pliku.") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise BladSieci(f"Błąd połączenia przy pobieraniu pliku: {exc}") from None

    def sygnal_zycia(self, zadanie_id: str, przydzial: str) -> None:
        self._post_json(
            f"/api/praca/{urllib.parse.quote(zadanie_id, safe='')}/zyje",
            {"przydzial": przydzial},
        )

    def wyslij_wynik(
        self,
        zadanie_id: str,
        przydzial: str,
        wynik: str,
        jezyk: Optional[str] = None,
    ) -> None:
        payload: dict[str, Any] = {"przydzial": przydzial, "wynik": wynik}
        if jezyk:
            payload["jezyk"] = jezyk
        self._post_json(
            f"/api/praca/{urllib.parse.quote(zadanie_id, safe='')}/wynik",
            payload,
        )

    def zglos_blad(self, zadanie_id: str, przydzial: str, blad: str) -> None:
        self._post_json(
            f"/api/praca/{urllib.parse.quote(zadanie_id, safe='')}/blad",
            {"przydzial": przydzial, "blad": blad},
        )

    def zwolnij(self, zadanie_id: str, przydzial: str) -> None:
        self._post_json(
            f"/api/praca/{urllib.parse.quote(zadanie_id, safe='')}/zwolnij",
            {"przydzial": przydzial},
        )


def czy_pc_wolny_http(agent_url: str, token: Optional[str], timeout: float = 3.0) -> bool:
    """Sprawdza GET /api/wezel — zwraca True wyłącznie, gdy stan=='wolny' i wlaczony==True."""
    naglowki = {"Accept": "application/json"}
    if token:
        naglowki["X-Agent-Token"] = token
    req = urllib.request.Request(
        f"{agent_url.rstrip('/')}/api/wezel",
        headers=naglowki,
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status < 200 or resp.status >= 300:
                return False
            dane = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError, json.JSONDecodeError):
        return False
    if not isinstance(dane, dict):
        return False
    return dane.get("stan") == "wolny" and dane.get("wlaczony") is True


@dataclass(frozen=True)
class KonfiguracjaWorkera:
    """Parametry pracy workera."""

    rola: str  # "pc" | "cpu"
    kolejka_url: str
    kolejka_token: str
    whisper_model: str = DOMYSLNY_MODEL
    whisper_device: str = "cpu"
    whisper_compute: str = "int8"
    cpu_watki: int = DOMYSLNE_CPU_WATKI
    agent_url: str = DOMYSLNY_AGENT_URL
    agent_token: Optional[str] = None
    lock_plik: Optional[Path] = None
    interwal_petli_s: float = 5.0
    interwal_zycia_s: float = 15.0
    interwal_agenta_s: float = 3.0
    interwal_locka_s: float = 45.0
    krok_nadzoru_s: float = 0.25
    liczba_prob_wyniku: int = 5
    opoznienie_ponowienia_s: float = 2.0

    @classmethod
    def z_env(cls, rola: str, env: Mapping[str, str]) -> "KonfiguracjaWorkera":
        if rola not in ("pc", "cpu"):
            raise ValueError(f"Nieprawidłowa rola workera: {rola!r}")
        token = (env.get("KOLEJKA_TOKEN") or "").strip()
        if not token:
            raise ValueError("Brak zmiennej środowiskowej KOLEJKA_TOKEN.")
        kolejka_url = (env.get("KOLEJKA_URL") or "").strip() or DOMYSLNA_KOLEJKA_URL
        whisper_model = (env.get("WHISPER_MODEL") or "").strip() or DOMYSLNY_MODEL
        domyslne_device = "cuda" if rola == "pc" else "cpu"
        whisper_device = (env.get("WHISPER_DEVICE") or "").strip() or domyslne_device
        whisper_compute = (env.get("WHISPER_COMPUTE") or "").strip() or "int8"
        cpu_watki = int(env.get("CPU_WATKI") or DOMYSLNE_CPU_WATKI)
        agent_url = (env.get("AGENT_URL") or "").strip() or DOMYSLNY_AGENT_URL
        agent_token = (env.get("AGENT_TOKEN") or "").strip() or None
        lock_raw = (env.get("LOCK_PLIK") or "").strip()
        lock_plik = Path(lock_raw) if lock_raw else None
        return cls(
            rola=rola,
            kolejka_url=kolejka_url,
            kolejka_token=token,
            whisper_model=whisper_model,
            whisper_device=whisper_device,
            whisper_compute=whisper_compute,
            cpu_watki=cpu_watki,
            agent_url=agent_url,
            agent_token=agent_token,
            lock_plik=lock_plik,
        )


UruchomProcesFn = Callable[
    [Path, Path, str, Optional[str], KonfiguracjaWorkera],
    subprocess.Popen[Any],
]


def domyslny_uruchom_whisper(
    plik_wejsciowy: Path,
    plik_wyjsciowy: Path,
    typ: str,
    jezyk: Optional[str],
    konfig: KonfiguracjaWorkera,
) -> subprocess.Popen[Any]:
    """Uruchamia osobny proces Pythona wykonujący transkrypcję w faster_whisper."""
    cmd = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--wykonaj-whisper",
        "--plik",
        str(plik_wejsciowy),
        "--wyjscie",
        str(plik_wyjsciowy),
        "--typ",
        typ,
        "--model",
        konfig.whisper_model,
        "--device",
        konfig.whisper_device,
        "--compute",
        konfig.whisper_compute,
        "--cpu-watki",
        str(konfig.cpu_watki),
    ]
    if jezyk:
        cmd.extend(["--jezyk", jezyk])

    env = os.environ.copy()
    if konfig.whisper_device == "cpu":
        env.setdefault("OMP_NUM_THREADS", str(konfig.cpu_watki))
        env.setdefault("MKL_NUM_THREADS", str(konfig.cpu_watki))

    popen_kwargs: dict[str, Any] = {
        "env": env,
        "stdout": subprocess.DEVNULL,
    }
    if sys.platform != "win32":
        popen_kwargs["start_new_session"] = True
    with _plik_bledow(plik_wyjsciowy).open("wb") as bledy:
        return subprocess.Popen(cmd, stderr=bledy, **popen_kwargs)


def _plik_bledow(plik_wyjsciowy: Path) -> Path:
    return plik_wyjsciowy.with_suffix(".err")


class Worker:
    """Główna logika workera kolejki dla roli 'pc' oraz 'cpu'."""

    def __init__(
        self,
        konfig: KonfiguracjaWorkera,
        *,
        klient: Optional[KlientKolejki] = None,
        czy_pc_wolny_fn: Optional[Callable[[], bool]] = None,
        uruchom_proces_fn: Optional[UruchomProcesFn] = None,
        monotonic_fn: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._konfig = konfig
        self._klient = klient or KlientKolejki(konfig.kolejka_url, konfig.kolejka_token)
        self._czy_pc_wolny = czy_pc_wolny_fn or (
            lambda: czy_pc_wolny_http(konfig.agent_url, konfig.agent_token)
        )
        self._uruchom_proces = uruchom_proces_fn or domyslny_uruchom_whisper
        self._monotonic = monotonic_fn
        self._sleep = sleep_fn
        self._stop_event = threading.Event()

    def zatrzymaj(self) -> None:
        self._stop_event.set()

    def _dotknij_lock(self) -> None:
        if self._konfig.rola != "cpu" or self._konfig.lock_plik is None:
            return
        try:
            self._konfig.lock_plik.parent.mkdir(parents=True, exist_ok=True)
            self._konfig.lock_plik.touch()
        except OSError as exc:
            logger.warning("Nie udało się dotknąć pliku lock (%s): %s", self._konfig.lock_plik, exc)

    def _usun_lock(self) -> None:
        if self._konfig.rola != "cpu" or self._konfig.lock_plik is None:
            return
        try:
            self._konfig.lock_plik.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("Nie udało się usunąć pliku lock (%s): %s", self._konfig.lock_plik, exc)

    def _wyslij_wynik_z_ponowieniem(
        self,
        zadanie_id: str,
        przydzial: str,
        wynik: str,
        jezyk: Optional[str],
    ) -> bool:
        """Wysyła wynik do serwera z kilkukrotnym ponowieniem przy błędach sieci."""
        for proba in range(1, self._konfig.liczba_prob_wyniku + 1):
            try:
                self._klient.wyslij_wynik(zadanie_id, przydzial, wynik, jezyk=jezyk)
                return True
            except BladKonfliktu:
                logger.warning("Wynik zadania %s odrzucony (409 — przydział wygasł).", zadanie_id)
                return False
            except BladSieci as exc:
                logger.warning(
                    "Błąd sieci przy wysyłaniu wyniku zadania %s (próba %d/%d): %s",
                    zadanie_id,
                    proba,
                    self._konfig.liczba_prob_wyniku,
                    exc,
                )
                if proba < self._konfig.liczba_prob_wyniku:
                    self._sleep(self._konfig.opoznienie_ponowienia_s * proba)
        logger.error("Nie udało się wysłać wyniku zadania %s po %d próbach.", zadanie_id, self._konfig.liczba_prob_wyniku)
        return False

    def _zwolnij_bezpiecznie(self, zadanie_id: str, przydzial: str) -> None:
        try:
            self._klient.zwolnij(zadanie_id, przydzial)
        except (BladKonfliktu, BladSieci) as exc:
            logger.warning("Nie udało się zwolnić zadania %s: %s", zadanie_id, exc)

    def _zglos_blad_bezpiecznie(self, zadanie_id: str, przydzial: str, komunikat: str) -> None:
        try:
            self._klient.zglos_blad(zadanie_id, przydzial, komunikat)
        except (BladKonfliktu, BladSieci) as exc:
            logger.warning("Nie udało się zgłosić błędu zadania %s: %s", zadanie_id, exc)

    def wykonaj_jeden_cykl(self) -> str:
        """Wykonuje jeden cykl pobrania i realizacji zadania.

        Zwraca kod zdarzenia: 'pc_zajety', 'brak_pracy', 'gotowe', 'przerwane_pc',
        'konflikt', 'blad_zadania', 'blad_sieci'.
        """
        if self._konfig.rola == "pc" and not self._czy_pc_wolny():
            return "pc_zajety"

        try:
            zadanie = self._klient.wez_prace(self._konfig.rola)
        except BladSieci as exc:
            logger.warning("Błąd sieci przy pobieraniu zadania: %s", exc)
            return "blad_sieci"

        if zadanie is None:
            return "brak_pracy"

        zadanie_id = str(zadanie["id"])
        przydzial = str(zadanie["przydzial"])
        typ = str(zadanie["typ"])
        jezyk = zadanie.get("jezyk")
        logger.info("Podjęto zadanie %s (typ=%s, rola=%s).", zadanie_id, typ, self._konfig.rola)

        with blokada_uspienia_windows(self._konfig.rola == "pc"):
            self._dotknij_lock()
            try:
                return self._przetworz_zadanie(zadanie_id, przydzial, typ, jezyk)
            finally:
                self._usun_lock()

    @contextmanager
    def _zycie_w_tle(self, zadanie_id: str, przydzial: str) -> Iterator[None]:
        """Przedłuża dzierżawę w osobnym wątku (pobranie dużego filmu trwa dłużej niż ona)."""
        koniec = threading.Event()

        def petla() -> None:
            while not koniec.wait(self._konfig.interwal_zycia_s):
                self._dotknij_lock()
                try:
                    self._klient.sygnal_zycia(zadanie_id, przydzial)
                except (BladKonfliktu, BladSieci) as exc:
                    logger.warning("Sygnał życia przy pobieraniu zadania %s: %s", zadanie_id, exc)

        watek = threading.Thread(target=petla, daemon=True)
        watek.start()
        try:
            yield
        finally:
            koniec.set()
            watek.join()

    def _przetworz_zadanie(
        self,
        zadanie_id: str,
        przydzial: str,
        typ: str,
        jezyk: Optional[str],
    ) -> str:
        with tempfile.TemporaryDirectory(prefix="kolejka-worker-") as tmp_dir:
            tmp = Path(tmp_dir)
            plik_wej = tmp / "wejscie.bin"
            plik_wyj = tmp / "wynik.json"

            try:
                with self._zycie_w_tle(zadanie_id, przydzial):
                    self._klient.pobierz_plik(zadanie_id, przydzial, plik_wej)
            except BladKonfliktu:
                logger.warning("Przydział zadania %s wygasł przed pobraniem pliku (409).", zadanie_id)
                return "konflikt"
            except BladSieci as exc:
                logger.warning("Błąd pobierania pliku zadania %s: %s", zadanie_id, exc)
                self._zwolnij_bezpiecznie(zadanie_id, przydzial)
                return "blad_sieci"

            if self._konfig.rola == "pc" and not self._czy_pc_wolny():
                logger.info("PC przestał być wolny przed startem transkrypcji — zwalniam zadanie %s.", zadanie_id)
                self._zwolnij_bezpiecznie(zadanie_id, przydzial)
                return "przerwane_pc"

            proc = self._uruchom_proces(plik_wej, plik_wyj, typ, jezyk, self._konfig)
            ostatnie_zycie = self._monotonic()
            ostatni_agent = ostatnie_zycie
            ostatni_lock = ostatnie_zycie

            while proc.poll() is None:
                if self._stop_event.is_set():
                    zabij_proces(proc)
                    self._zwolnij_bezpiecznie(zadanie_id, przydzial)
                    return "przerwane_pc"

                teraz = self._monotonic()

                if self._konfig.rola == "pc" and (teraz - ostatni_agent) >= self._konfig.interwal_agenta_s:
                    ostatni_agent = teraz
                    if not self._czy_pc_wolny():
                        logger.info(
                            "PC przestał być w stanie 'wolny' — zabijam proces i zwalniam zadanie %s.",
                            zadanie_id,
                        )
                        zabij_proces(proc)
                        self._zwolnij_bezpiecznie(zadanie_id, przydzial)
                        return "przerwane_pc"

                if (teraz - ostatnie_zycie) >= self._konfig.interwal_zycia_s:
                    ostatnie_zycie = teraz
                    try:
                        self._klient.sygnal_zycia(zadanie_id, przydzial)
                    except BladKonfliktu:
                        logger.warning(
                            "Sygnał życia odrzucony (409) — zabijam proces zadania %s.",
                            zadanie_id,
                        )
                        zabij_proces(proc)
                        return "konflikt"
                    except BladSieci as exc:
                        logger.warning("Błąd sieci przy sygnale życia zadania %s: %s", zadanie_id, exc)

                if self._konfig.rola == "cpu" and (teraz - ostatni_lock) >= self._konfig.interwal_locka_s:
                    ostatni_lock = teraz
                    self._dotknij_lock()

                self._sleep(self._konfig.krok_nadzoru_s)

            # Proces zakończony — zbieramy ewentualne stderr.
            proc.wait()
            if proc.returncode != 0:
                bledy = _plik_bledow(plik_wyj)
                stderr_txt = bledy.read_text(encoding="utf-8", errors="replace").strip() if bledy.is_file() else ""
                komunikat = f"Proces transkrypcji zakończył się kodem {proc.returncode}"
                if stderr_txt:
                    komunikat = f"{komunikat}: {stderr_txt[-500:]}"
                if self._konfig.rola == "pc" and "out of memory" in stderr_txt.lower():
                    # VRAM zajęty (np. przez LLM) to nie wina zadania: oddaj i poczekaj.
                    logger.warning("Brak pamięci karty, oddaję zadanie %s.", zadanie_id)
                    self._zwolnij_bezpiecznie(zadanie_id, przydzial)
                    self._sleep(60.0)
                    return "przerwane_pc"
                logger.error("Zadanie %s nie powiodło się: %s", zadanie_id, komunikat)
                self._zglos_blad_bezpiecznie(zadanie_id, przydzial, komunikat)
                return "blad_zadania"

            if not plik_wyj.is_file():
                self._zglos_blad_bezpiecznie(zadanie_id, przydzial, "Brak pliku wynikowego z procesu transkrypcji.")
                return "blad_zadania"

            try:
                odczyt = json.loads(plik_wyj.read_text(encoding="utf-8"))
                tresc_wyniku = str(odczyt.get("wynik") or "")
                jezyk_wykryty = odczyt.get("jezyk")
            except (OSError, json.JSONDecodeError) as exc:
                self._zglos_blad_bezpiecznie(zadanie_id, przydzial, f"Nie udało się odczytać wyniku: {exc}")
                return "blad_zadania"

            if self._wyslij_wynik_z_ponowieniem(zadanie_id, przydzial, tresc_wyniku, jezyk_wykryty):
                logger.info("Zadanie %s zakończone sukcesem.", zadanie_id)
                return "gotowe"
            return "konflikt"

    def uruchom(self) -> None:
        """Główna pętla workera — odporna na nieoczekiwane wyjątki."""
        logger.info(
            "Worker uruchomiony (rola=%s, model=%s, device=%s, compute=%s).",
            self._konfig.rola,
            self._konfig.whisper_model,
            self._konfig.whisper_device,
            self._konfig.whisper_compute,
        )
        while not self._stop_event.is_set():
            try:
                wynik = self.wykonaj_jeden_cykl()
                if wynik in ("brak_pracy", "pc_zajety", "blad_sieci"):
                    self._sleep(self._konfig.interwal_petli_s)
            except KeyboardInterrupt:
                logger.info("Worker zatrzymany (Ctrl+C).")
                break
            except Exception:
                logger.exception("Nieoczekiwany błąd w pętli workera — kontynuuję pracę.")
                self._sleep(self._konfig.interwal_petli_s)


def zbuduj_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Worker kolejki zadań GPU/CPU (Whisper).")
    parser.add_argument("--rola", choices=["pc", "cpu"], help="Rola workera: pc albo cpu.")
    # Wewnętrzne flagi procesu potomnego (tylko one importują faster_whisper).
    parser.add_argument("--wykonaj-whisper", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--plik", help=argparse.SUPPRESS)
    parser.add_argument("--wyjscie", help=argparse.SUPPRESS)
    parser.add_argument("--typ", choices=["transkrypcja", "napisy"], help=argparse.SUPPRESS)
    parser.add_argument("--model", default=DOMYSLNY_MODEL, help=argparse.SUPPRESS)
    parser.add_argument("--device", default="cpu", help=argparse.SUPPRESS)
    parser.add_argument("--compute", default="int8", help=argparse.SUPPRESS)
    parser.add_argument("--cpu-watki", type=int, default=DOMYSLNE_CPU_WATKI, help=argparse.SUPPRESS)
    parser.add_argument("--jezyk", default="", help=argparse.SUPPRESS)
    return parser


def main(argv: Optional[Sequence[str]] = None, env: Optional[Mapping[str, str]] = None) -> int:
    parser = zbuduj_parser()
    args = parser.parse_args(argv)

    if args.wykonaj_whisper:
        return _wykonaj_whisper_w_procesie(args)

    if not args.rola:
        parser.error("Wymagana flaga --rola pc|cpu.")

    srodowisko = os.environ if env is None else env
    try:
        konfig = KonfiguracjaWorkera.z_env(args.rola, srodowisko)
    except ValueError as exc:
        logger.error("Błąd konfiguracji workera: %s", exc)
        return 1

    worker = Worker(konfig)

    def _zamknij(_signum: int, _frame: Any) -> None:
        worker.zatrzymaj()

    signal.signal(signal.SIGTERM, _zamknij)
    worker.uruchom()
    return 0


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    sys.exit(main())
