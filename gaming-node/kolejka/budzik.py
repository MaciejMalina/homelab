"""Budzik PC przez Wake-on-LAN z weryfikacją stanu przez pc-agent.

Logika budzenia jest wydzielona od wątku tła i przyjmuje wstrzykiwane zależności
(zegar, sleep, wysyłka WoL, zapytania do agenta), aby można ją było testować bez sieci.
"""

from __future__ import annotations

import json
import logging
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Mapping, Optional

from kolejka.rdzen import Kolejka, czy_pora_nocna

logger = logging.getLogger(__name__)

DOMYSLNY_BROADCAST = "255.255.255.255"
DOMYSLNE_PORTY_WOL = (9, 7)
PROG_BRAKU_KONTAKTU_S = 60.0
INTERWAL_PONOWIENIA_WOL_S = 20.0
LIMIT_BUDZENIA_S = 180.0
INTERWAL_SPRAWDZANIA_AGENTA_S = 3.0
COOLDOWN_BUDZENIA_S = 30.0 * 60.0
DOMYSLNY_INTERWAL_PETLI_S = 15.0

_WZORZEC_MAC = re.compile(r"^[0-9a-fA-F]{2}([:\-][0-9a-fA-F]{2}){5}$")


def zbuduj_magic_packet(mac: str) -> bytes:
    """Buduje 102-bajtowy pakiet Wake-on-LAN dla podanego adresu MAC."""
    czysty = mac.strip()
    if not _WZORZEC_MAC.match(czysty):
        raise ValueError(f"Nieprawidłowy format adresu MAC: {mac!r}")
    bajty = bytes(int(oktet, 16) for oktet in re.split(r"[:\-]", czysty))
    return b"\xff" * 6 + bajty * 16


def wyslij_magic_packet(
    mac: str,
    broadcast: str = DOMYSLNY_BROADCAST,
    porty: tuple[int, ...] = DOMYSLNE_PORTY_WOL,
) -> None:
    """Wysyła magic packet UDP na wskazany adres rozgłoszeniowy i porty (domyślnie 9 i 7)."""
    pakiet = zbuduj_magic_packet(mac)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for port in porty:
            sock.sendto(pakiet, (broadcast, port))


class KlientAgenta:
    """Minimalny klient HTTP dla endpointów pc-agent (/api/wezel, /api/wezel/obudzil)."""

    def __init__(self, agent_url: str, token: Optional[str] = None, timeout: float = 5.0) -> None:
        self._url = agent_url.rstrip("/")
        self._token = token if token else None
        self._timeout = timeout

    def _naglowki(self, json_body: bool = False) -> dict[str, str]:
        naglowki: dict[str, str] = {"Accept": "application/json"}
        if json_body:
            naglowki["Content-Type"] = "application/json"
        if self._token:
            naglowki["X-Agent-Token"] = self._token
        return naglowki

    def czy_odpowiada(self) -> bool:
        """Zwraca True, gdy GET /api/wezel zwraca odpowiedź HTTP 2xx."""
        req = urllib.request.Request(
            f"{self._url}/api/wezel",
            headers=self._naglowki(json_body=False),
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                return 200 <= resp.status < 300
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError):
            return False

    def zglos_obudzil(self) -> int:
        """Wysyła POST /api/wezel/obudzil z {'zrodlo': 'kolejka'}. Zwraca kod HTTP (lub 0 przy błędzie sieci)."""
        dane = json.dumps({"zrodlo": "kolejka"}).encode("utf-8")
        req = urllib.request.Request(
            f"{self._url}/api/wezel/obudzil",
            data=dane,
            headers=self._naglowki(json_body=True),
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                resp.read()
                return resp.status
        except urllib.error.HTTPError as exc:
            return exc.code
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            logger.warning("Błąd sieci przy POST /api/wezel/obudzil: %s", exc)
            return 0


@dataclass(frozen=True)
class KonfiguracjaBudzika:
    """Parametry pracy budzika PC."""

    pc_mac: str
    agent_url: str
    lan_broadcast: str = DOMYSLNY_BROADCAST
    agent_token: Optional[str] = None
    prog_braku_kontaktu_s: float = PROG_BRAKU_KONTAKTU_S
    interwal_wol_s: float = INTERWAL_PONOWIENIA_WOL_S
    limit_budzenia_s: float = LIMIT_BUDZENIA_S
    interwal_sprawdzania_s: float = INTERWAL_SPRAWDZANIA_AGENTA_S
    cooldown_s: float = COOLDOWN_BUDZENIA_S
    interwal_petli_s: float = DOMYSLNY_INTERWAL_PETLI_S

    @classmethod
    def z_env(cls, env: Mapping[str, str]) -> Optional["KonfiguracjaBudzika"]:
        pc_mac = (env.get("PC_MAC") or "").strip()
        agent_url = (env.get("AGENT_URL") or "").strip()
        if not pc_mac or not agent_url:
            logger.info("Budzik PC wyłączony (brak zmiennej PC_MAC lub AGENT_URL).")
            return None
        # Walidacja MAC od razu przy starcie, żeby wykryć literówkę.
        zbuduj_magic_packet(pc_mac)
        lan_broadcast = (env.get("LAN_BROADCAST") or "").strip() or DOMYSLNY_BROADCAST
        agent_token = (env.get("AGENT_TOKEN") or "").strip() or None
        return cls(
            pc_mac=pc_mac,
            agent_url=agent_url,
            lan_broadcast=lan_broadcast,
            agent_token=agent_token,
        )


class BudzikPC:
    """Mechanizm budzenia PC dla oczekujących zadań z kolejki."""

    def __init__(
        self,
        kolejka: Kolejka,
        konfig: KonfiguracjaBudzika,
        *,
        now_fn: Callable[[], datetime] = datetime.now,
        sleep_fn: Callable[[float], None] = time.sleep,
        wyslij_wol_fn: Optional[Callable[[str, str], None]] = None,
        sprawdz_agenta_fn: Optional[Callable[[], bool]] = None,
        zglos_obudzil_fn: Optional[Callable[[], int]] = None,
    ) -> None:
        self._kolejka = kolejka
        self._konfig = konfig
        self._now_fn = now_fn
        self._sleep_fn = sleep_fn
        self._wyslij_wol = wyslij_wol_fn or (
            lambda mac, bcast: wyslij_magic_packet(mac, bcast, DOMYSLNE_PORTY_WOL)
        )
        klient = KlientAgenta(konfig.agent_url, token=konfig.agent_token)
        self._sprawdz_agenta = sprawdz_agenta_fn or klient.czy_odpowiada
        self._zglos_obudzil = zglos_obudzil_fn or klient.zglos_obudzil

        self._nastepna_proba_od: Optional[float] = None
        self._stop_event = threading.Event()
        self._watek: Optional[threading.Thread] = None

    def _czekaj(self, sekundy: float) -> bool:
        """Czeka wskazany czas; zwraca False, jeśli poproszono o zatrzymanie."""
        if self._stop_event.is_set():
            return False
        if sekundy > 0:
            self._sleep_fn(sekundy)
        return not self._stop_event.is_set()

    def krok(self) -> str:
        """Wykonuje jedno sprawdzenie i ewentualną próbę budzenia PC.

        Zwraca krótki kod wyniku (przydatny w logach i testach):
        - 'noc': pora nocna (23:00–7:00)
        - 'cooldown': trwa 30-minutowa przerwa po poprzedniej próbie
        - 'brak_zadan': brak zadań w stanie 'czeka'
        - 'pc_aktywny': worker pc niedawno się odzywał (<= 60 s)
        - 'juz_dziala': agent odpowiedział przed wysłaniem WoL (nic nie wysłano)
        - 'obudzony': wysłano WoL, agent odpowiedział i zgłoszono /api/wezel/obudzil
        - 'przejety': wysłano WoL, agent odpowiedział, ale /obudzil zwrócił 409 (właściciel przejął)
        - 'timeout': PC nie odpowiedział w limicie 180 s
        """
        teraz_dt = self._now_fn()
        teraz_ts = teraz_dt.timestamp()

        if czy_pora_nocna(teraz_dt):
            return "noc"

        if self._nastepna_proba_od is not None and teraz_ts < self._nastepna_proba_od:
            return "cooldown"

        if not self._kolejka.czy_czeka_zadanie():
            return "brak_zadan"

        ostatni_pc = self._kolejka.ostatni_kontakt_pc
        if ostatni_pc is not None and (teraz_ts - ostatni_pc) <= self._konfig.prog_braku_kontaktu_s:
            return "pc_aktywny"

        # Najpierw sprawdzamy, czy agent już odpowiada — jeśli tak, PC już działa!
        if self._sprawdz_agenta():
            logger.debug("Budzik: agent PC już odpowiada, pomijam WoL i nie wysyłam /obudzil.")
            return "juz_dziala"

        # PC nie odpowiada -> rozpoczynamy próbę budzenia przez WoL.
        logger.info("Budzik: PC nie odpowiada, rozpoczynam wybudzanie przez WoL.")
        start_ts = self._now_fn().timestamp()
        koniec_ts = start_ts + self._konfig.limit_budzenia_s
        nastepny_wol_ts = start_ts
        pakiety = 0
        odpowiedzial = False

        try:
            while not self._stop_event.is_set():
                biezacy_dt = self._now_fn()
                biezacy_ts = biezacy_dt.timestamp()
                if czy_pora_nocna(biezacy_dt):
                    logger.info("Budzik: nastała pora nocna, przerywam ponawianie WoL.")
                    break

                if biezacy_ts >= nastepny_wol_ts:
                    try:
                        self._wyslij_wol(self._konfig.pc_mac, self._konfig.lan_broadcast)
                        pakiety += 1
                        logger.info("Budzik: wysłano magic packet #%d.", pakiety)
                    except OSError as exc:
                        logger.warning("Budzik: błąd wysyłki magic packet: %s", exc)
                    nastepny_wol_ts = biezacy_ts + self._konfig.interwal_wol_s

                if biezacy_ts >= koniec_ts:
                    break

                pauza = min(
                    self._konfig.interwal_sprawdzania_s,
                    max(0.0, koniec_ts - biezacy_ts),
                    max(0.0, nastepny_wol_ts - biezacy_ts),
                )
                if not self._czekaj(pauza):
                    break

                if self._sprawdz_agenta():
                    odpowiedzial = True
                    break
        finally:
            # Po każdej próbie budzenia (udanej lub nie) kolejna najwcześniej za 30 min.
            self._nastepna_proba_od = self._now_fn().timestamp() + self._konfig.cooldown_s

        if not odpowiedzial:
            logger.warning(
                "Budzik: PC nie odpowiedział w limicie %.0f s (wysłano %d pakietów WoL).",
                self._konfig.limit_budzenia_s,
                pakiety,
            )
            return "timeout"

        kod = self._zglos_obudzil()
        if kod == 409:
            logger.info("Budzik: agent zwrócił 409 dla /obudzil (właściciel przejął PC).")
            return "przejety"
        if 200 <= kod < 300:
            logger.info("Budzik: PC wybudzony i potwierdzony (/obudzil -> %d).", kod)
            return "obudzony"

        logger.warning("Budzik: nieoczekiwana odpowiedź /obudzil (kod %d).", kod)
        return "obudzony"

    def uruchom_w_tle(self) -> None:
        """Uruchamia pętlę budzika w wątku demona."""
        if self._watek is not None and self._watek.is_alive():
            return
        self._stop_event.clear()

        def petla() -> None:
            logger.info("Budzik PC uruchomiony w tle.")
            while not self._stop_event.is_set():
                try:
                    self.krok()
                except Exception:
                    logger.exception("Nieoczekiwany błąd w wątku budzika PC.")
                self._stop_event.wait(self._konfig.interwal_petli_s)

        self._watek = threading.Thread(target=petla, name="budzik-pc", daemon=True)
        self._watek.start()

    def zatrzymaj(self) -> None:
        self._stop_event.set()
        if self._watek is not None:
            self._watek.join(timeout=2.0)
