"""Testy jednostkowe dla kolejka/rdzen.py (logika kolejki i SQLite bez HTTP)."""

from __future__ import annotations

import os
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from kolejka.rdzen import (
    BladWalidacji,
    BrakWyniku,
    Kolejka,
    KonfiguracjaKolejki,
    KonfliktPrzydzialu,
    parsuj_regule_cpu,
)


class ZegarTestowy:
    """Deterministyczny zegar do testów rdzenia kolejki."""

    def __init__(self, start: datetime = datetime(2026, 6, 15, 12, 0, 0)) -> None:
        self.dt = start

    def now(self) -> datetime:
        return self.dt

    def przesun(self, *, sekundy: float = 0.0, minuty: float = 0.0) -> None:
        self.dt = self.dt + timedelta(seconds=sekundy, minutes=minuty)


class TestKolejkaRdzen(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.dane_dir = self.root / "dane"
        self.media_dir = self.root / "media"
        self.media_dir.mkdir(parents=True, exist_ok=True)
        self.zegar = ZegarTestowy()
        self.kolejka = self._utworz_kolejke()

    def tearDown(self) -> None:
        self.kolejka.zamknij()
        self.tmpdir.cleanup()

    def _utworz_kolejke(self, **nadpisania: object) -> Kolejka:
        parametry = {
            "katalog_danych": self.dane_dir,
            "media_root": self.media_dir,
            "dzierzawa_s": 60.0,
            "max_prob": 3,
            "cpu_po_min_transkrypcja": 30.0,
            "cpu_po_min_napisy": 360.0,
        }
        parametry.update(nadpisania)
        konfig = KonfiguracjaKolejki(**parametry)  # type: ignore[arg-type]
        return Kolejka(konfig, now_fn=self.zegar.now)

    def _dodaj_upload(self, typ: str = "transkrypcja", jezyk: str | None = None, nazwa: str = "audio.wav") -> dict:
        zid = self.kolejka.generuj_id()
        plik = self.kolejka.sciezka_dla_uploadu(zid)
        plik.write_bytes(b"dane-testowe")
        return self.kolejka.dodaj_z_uploadu(
            zadanie_id=zid,
            typ=typ,
            nazwa=nazwa,
            sciezka_pliku=plik,
            jezyk=jezyk,
        )

    def test_przydzial_i_atomowosc_wielowatkowa(self) -> None:
        z1 = self._dodaj_upload()
        z2 = self._dodaj_upload()
        barierka = threading.Barrier(6)
        wyniki: list[dict | None] = []
        blokada = threading.Lock()

        def pracuj() -> None:
            barierka.wait()
            w = self.kolejka.wez_prace("pc")
            with blokada:
                wyniki.append(w)

        watki = [threading.Thread(target=pracuj) for _ in range(6)]
        for t in watki:
            t.start()
        for t in watki:
            t.join()

        przydzielone = [w for w in wyniki if w is not None]
        self.assertEqual(len(przydzielone), 2)
        ids = {w["id"] for w in przydzielone}
        self.assertEqual(ids, {z1["id"], z2["id"]})
        # Każdy przydział ma własny niepusty losowy identyfikator.
        self.assertNotEqual(przydzielone[0]["przydzial"], przydzielone[1]["przydzial"])

    def test_wygasniecie_dzierzawy_wraca_do_czeka_bez_liczenia_proby(self) -> None:
        z = self._dodaj_upload()
        p1 = self.kolejka.wez_prace("pc")
        assert p1 is not None
        self.assertEqual(p1["stan"], "przydzielone")

        # Przed wygaśnięciem dzierżawy (po 30 s) sygnał życia przedłuża dzierżawę o kolejne 60 s.
        self.zegar.przesun(sekundy=30)
        self.kolejka.przedluz_dzierzawe(z["id"], p1["przydzial"])
        self.zegar.przesun(sekundy=50)
        self.assertIsNone(self.kolejka.wez_prace("pc"))

        # Po przekroczeniu nowej dzierżawy (łącznie +61 s od odnowienia) zadanie wraca do 'czeka'.
        self.zegar.przesun(sekundy=15)
        stan = self.kolejka.pobierz_zadanie(z["id"])
        self.assertEqual(stan["stan"], "czeka")
        self.assertEqual(stan["proby"], 0)

        # Inny worker może je teraz wziąć i dostaje nowy identyfikator przydziału.
        p2 = self.kolejka.wez_prace("pc")
        assert p2 is not None
        self.assertNotEqual(p1["przydzial"], p2["przydzial"])

    def test_stary_przydzial_odrzucany_konfliktem(self) -> None:
        z = self._dodaj_upload()
        p1 = self.kolejka.wez_prace("pc")
        assert p1 is not None

        self.zegar.przesun(sekundy=65)
        p2 = self.kolejka.wez_prace("pc")
        assert p2 is not None
        stary = p1["przydzial"]

        with self.assertRaises(KonfliktPrzydzialu):
            self.kolejka.przedluz_dzierzawe(z["id"], stary)
        with self.assertRaises(KonfliktPrzydzialu):
            self.kolejka.zakoncz_wynikiem(z["id"], stary, "tekst")
        with self.assertRaises(KonfliktPrzydzialu):
            self.kolejka.zglos_blad(z["id"], stary, "awaria")
        with self.assertRaises(KonfliktPrzydzialu):
            self.kolejka.zwolnij_zadanie(z["id"], stary)
        with self.assertRaises(KonfliktPrzydzialu):
            self.kolejka.sciezka_pliku_dla_przydzialu(z["id"], stary)

    def test_trzy_prawdziwe_bledy_przelaczaja_na_stan_blad_a_zwolnij_nie_liczy_proby(self) -> None:
        z = self._dodaj_upload()

        # Dobrowolne zwolnienie nie liczy próby.
        p0 = self.kolejka.wez_prace("pc")
        assert p0 is not None
        po_zwolnieniu = self.kolejka.zwolnij_zadanie(z["id"], p0["przydzial"])
        self.assertEqual(po_zwolnieniu["stan"], "czeka")
        self.assertEqual(po_zwolnieniu["proby"], 0)

        # 1. i 2. błąd wracają do 'czeka', 3. błąd kończy stanem 'blad'.
        for nr in (1, 2, 3):
            p = self.kolejka.wez_prace("pc")
            assert p is not None
            po = self.kolejka.zglos_blad(z["id"], p["przydzial"], f"błąd #{nr}")
            self.assertEqual(po["proby"], nr)
            oczekiwany_stan = "blad" if nr == 3 else "czeka"
            self.assertEqual(po["stan"], oczekiwany_stan)

        self.assertIsNone(self.kolejka.wez_prace("pc"))

    def test_regula_cpu_per_typ_nigdy_zero_i_po_minutach(self) -> None:
        self.assertIsNone(parsuj_regule_cpu("nigdy", 30.0))
        self.assertEqual(parsuj_regule_cpu("0", 30.0), 0.0)
        self.assertEqual(parsuj_regule_cpu("45", 30.0), 45.0)

        # Domyślnie transkrypcja po 30 min, napisy po 360 min.
        z_tr = self._dodaj_upload(typ="transkrypcja")
        z_nap = self._dodaj_upload(typ="napisy")

        self.assertIsNone(self.kolejka.wez_prace("cpu"))

        self.zegar.przesun(minuty=29)
        self.assertIsNone(self.kolejka.wez_prace("cpu"))

        self.zegar.przesun(minuty=1)
        p_tr = self.kolejka.wez_prace("cpu")
        assert p_tr is not None
        self.assertEqual(p_tr["id"], z_tr["id"])
        self.kolejka.zakoncz_wynikiem(z_tr["id"], p_tr["przydzial"], "ok")

        # Napisy nadal muszą czekać do 360 min.
        self.assertIsNone(self.kolejka.wez_prace("cpu"))
        self.zegar.przesun(minuty=330)
        p_nap = self.kolejka.wez_prace("cpu")
        assert p_nap is not None
        self.assertEqual(p_nap["id"], z_nap["id"])

        # Sprawdzenie 'nigdy' oraz '0'.
        self.kolejka.zamknij()
        self.kolejka = self._utworz_kolejke(
            cpu_po_min_transkrypcja=0.0,
            cpu_po_min_napisy=None,
        )
        z_tr2 = self._dodaj_upload(typ="transkrypcja")
        self._dodaj_upload(typ="napisy")
        od_razu = self.kolejka.wez_prace("cpu")
        assert od_razu is not None
        self.assertEqual(od_razu["id"], z_tr2["id"])
        self.kolejka.zakoncz_wynikiem(z_tr2["id"], od_razu["przydzial"], "ok")
        self.zegar.przesun(minuty=1000)
        self.assertIsNone(self.kolejka.wez_prace("cpu"))

    def test_noc_blokuje_pc_ale_pozwala_cpu(self) -> None:
        self.kolejka.zamknij()
        self.zegar = ZegarTestowy(datetime(2026, 6, 15, 23, 15, 0))
        self.kolejka = self._utworz_kolejke(cpu_po_min_transkrypcja=0.0)
        z = self._dodaj_upload(typ="transkrypcja")

        self.assertIsNone(self.kolejka.wez_prace("pc"))
        # Kontakt workera 'pc' mimo nocy został odnotowany.
        self.assertIsNotNone(self.kolejka.ostatni_kontakt_pc)

        p_cpu = self.kolejka.wez_prace("cpu")
        assert p_cpu is not None
        self.assertEqual(p_cpu["id"], z["id"])

        # O 6:59 nadal noc, o 7:00 dzień.
        self.kolejka.zwolnij_zadanie(z["id"], p_cpu["przydzial"])
        self.zegar.dt = datetime(2026, 6, 16, 6, 59, 0)
        self.assertIsNone(self.kolejka.wez_prace("pc"))
        self.zegar.dt = datetime(2026, 6, 16, 7, 0, 0)
        p_pc = self.kolejka.wez_prace("pc")
        self.assertIsNotNone(p_pc)

    def test_trwalosc_po_ponownym_otwarciu_bazy(self) -> None:
        z = self._dodaj_upload(typ="transkrypcja", jezyk="pl")
        p = self.kolejka.wez_prace("pc")
        assert p is not None
        self.kolejka.zakoncz_wynikiem(z["id"], p["przydzial"], "Cześć świecie")
        self.kolejka.zamknij()

        self.kolejka = self._utworz_kolejke()
        odczyt = self.kolejka.pobierz_zadanie(z["id"])
        self.assertEqual(odczyt["stan"], "gotowe")
        self.assertEqual(odczyt["jezyk"], "pl")
        typ, tresc = self.kolejka.pobierz_wynik(z["id"])
        self.assertEqual(typ, "transkrypcja")
        self.assertEqual(tresc, "Cześć świecie")

    def test_wyjscie_poza_media_root_odrzucane_takze_przez_symlink_i_bezwzgledna(self) -> None:
        podkatalog = self.media_dir / "filmy"
        podkatalog.mkdir()
        dobry = podkatalog / "film.mkv"
        dobry.write_bytes(b"video")

        poza = self.root / "tajne.txt"
        poza.write_text("sekret", encoding="utf-8")

        # Poprawna ścieżka względna działa.
        z_ok = self.kolejka.dodaj_z_pliku(typ="napisy", sciezka="filmy/film.mkv", jezyk="pl")
        self.assertEqual(z_ok["zrodlo"], "media")

        # Wyjście przez '..' odrzucone.
        with self.assertRaises(BladWalidacji):
            self.kolejka.dodaj_z_pliku(typ="napisy", sciezka="../tajne.txt")

        # Ścieżka bezwzględna (POSIX i Windows) odrzucona.
        with self.assertRaises(BladWalidacji):
            self.kolejka.dodaj_z_pliku(typ="napisy", sciezka=str(dobry.resolve()))
        with self.assertRaises(BladWalidacji):
            self.kolejka.dodaj_z_pliku(typ="napisy", sciezka="/etc/passwd")

        # Symlink wskazujący poza MEDIA_ROOT odrzucony (prawdziwy symlink lub atrapa resolve na Windows bez uprawnień).
        link = self.media_dir / "skrot.mkv"
        try:
            os.symlink(poza, link)
        except OSError:
            oryginalne_resolve = Path.resolve

            def atrapa_resolve(p: Path, strict: bool = False) -> Path:
                if p.name == "skrot.mkv":
                    return poza.resolve(strict=strict)
                return oryginalne_resolve(p, strict=strict)

            with mock.patch.object(Path, "resolve", atrapa_resolve):
                with self.assertRaises(BladWalidacji):
                    self.kolejka.dodaj_z_pliku(typ="napisy", sciezka="skrot.mkv")
        else:
            with self.assertRaises(BladWalidacji):
                self.kolejka.dodaj_z_pliku(typ="napisy", sciezka="skrot.mkv")

    def test_zapis_srt_obok_filmu_bez_nadpisywania_i_odpornosc_na_blad_zapisu(self) -> None:
        film = self.media_dir / "Wakacje 2026.mkv"
        film.write_bytes(b"video")
        srt_obok = self.media_dir / "Wakacje 2026.pl.ai.srt"

        # 1) Brak pliku obok -> zapisuje nowy plik .pl.ai.srt (język wykryty przez workera).
        z1 = self.kolejka.dodaj_z_pliku(typ="napisy", sciezka="Wakacje 2026.mkv")
        p1 = self.kolejka.wez_prace("pc")
        assert p1 is not None
        gotowe1 = self.kolejka.zakoncz_wynikiem(
            z1["id"], p1["przydzial"], "1\n00:00:00,000 --> 00:00:01,000\nPierwsze\n", jezyk="pl"
        )
        self.assertEqual(gotowe1["stan"], "gotowe")
        self.assertTrue(srt_obok.is_file())
        self.assertIn("Pierwsze", srt_obok.read_text(encoding="utf-8"))

        # 2) Plik już istnieje -> NIGDY nie nadpisuje, a zadanie nadal jest 'gotowe'.
        z2 = self.kolejka.dodaj_z_pliku(typ="napisy", sciezka="Wakacje 2026.mkv", jezyk="pl")
        p2 = self.kolejka.wez_prace("pc")
        assert p2 is not None
        gotowe2 = self.kolejka.zakoncz_wynikiem(
            z2["id"], p2["przydzial"], "1\n00:00:00,000 --> 00:00:01,000\nNadpisane\n"
        )
        self.assertEqual(gotowe2["stan"], "gotowe")
        self.assertIn("Pierwsze", srt_obok.read_text(encoding="utf-8"))
        self.assertNotIn("Nadpisane", srt_obok.read_text(encoding="utf-8"))

        # 3) Błąd zapisu (np. katalog tylko do odczytu) nie psuje zadania.
        z3 = self.kolejka.dodaj_z_pliku(typ="napisy", sciezka="Wakacje 2026.mkv", jezyk="en")
        p3 = self.kolejka.wez_prace("pc")
        assert p3 is not None
        with mock.patch("kolejka.rdzen.os.open", side_effect=PermissionError("tylko do odczytu")):
            gotowe3 = self.kolejka.zakoncz_wynikiem(
                z3["id"], p3["przydzial"], "1\n00:00:00,000 --> 00:00:01,000\nReadOnly\n"
            )
        self.assertEqual(gotowe3["stan"], "gotowe")
        self.assertIsNotNone(gotowe3["uwaga_zapisu"])
        _, tresc3 = self.kolejka.pobierz_wynik(z3["id"])
        self.assertIn("ReadOnly", tresc3)

    def test_usun_zadanie_nie_kasuje_pliku_z_media_root(self) -> None:
        film = self.media_dir / "wazny.mp4"
        film.write_bytes(b"video")
        z_media = self.kolejka.dodaj_z_pliku(typ="transkrypcja", sciezka="wazny.mp4")
        self.kolejka.usun_zadanie(z_media["id"])
        self.assertTrue(film.is_file())

        z_up = self._dodaj_upload(typ="transkrypcja")
        sciezka_up = self.kolejka.sciezka_dla_uploadu(z_up["id"])
        self.assertTrue(sciezka_up.is_file())
        self.kolejka.usun_zadanie(z_up["id"])
        self.assertFalse(sciezka_up.exists())

    def test_walidacja_typu_i_jezyka_oraz_brak_wyniku(self) -> None:
        with self.assertRaises(BladWalidacji):
            self._dodaj_upload(typ="dowolne_polecenie")
        with self.assertRaises(BladWalidacji):
            self._dodaj_upload(jezyk="../pl")
        with self.assertRaises(BladWalidacji):
            self._dodaj_upload(jezyk="PL")
        with self.assertRaises(BladWalidacji):
            self._dodaj_upload(jezyk="polski")

        z = self._dodaj_upload(typ="transkrypcja", jezyk="pl")
        with self.assertRaises(BrakWyniku):
            self.kolejka.pobierz_wynik(z["id"])


if __name__ == "__main__":
    unittest.main()
