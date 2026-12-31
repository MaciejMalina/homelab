#!/usr/bin/env python3
"""Skille Open WebUI z dokumentów Nextcloud Enova/Baza-wiedzy, pisane przez lokalny model.
Log zawiera tylko liczby - żadnych nazw plików ani treści."""
import concurrent.futures, hashlib, json, re, subprocess, sys, time, urllib.error, urllib.request
from pathlib import Path

D = Path.home() / "enova-skille"
KAT = "/var/www/html/data/admin/files/Enova/Baza-wiedzy"
OW = "http://127.0.0.1:3080/api/v1"
KATEGORIE = {
    "dokumenty-handel": "Handel i magazyn: tworzenie dokumentów, definicje dokumentów, towary, faktury, KSeF",
    "ksiegowosc": "Księgowość i ewidencje: dekretacja, schematy, VAT, rozrachunki, kasa i bank, środki trwałe",
    "kadry-place": "Kadry i płace: pracownicy, umowy, wypłaty, deklaracje, czas pracy",
    "konfiguracja": "Konfiguracja programu: ustawienia, numeracja, operatorzy, prawa, słowniki, cechy, instalacja i baza danych",
    "crm-workflow": "CRM i workflow: kontrahenci, zadania, procesy, DMS",
    "raporty-wydruki": "Raporty, wydruki, zestawienia, analizy, BI, eksport",
    "produkcja-serwis": "Produkcja, serwis, projekty",
    "inne": "Pozostałe zagadnienia enova365",
}
CZESC = 45_000


def log(*a):
    print(time.strftime("%T"), *a, flush=True)


def run(args, wejscie=None):
    return subprocess.run(args, input=wejscie, capture_output=True, check=True, timeout=600).stdout


def wyciagnij():
    nazwy = [n for n in run(["docker", "exec", "nextcloud", "find", KAT, "-type", "f", "-print0"]).decode().split("\0") if n]
    teksty, widziane, licznik = [], set(), {"ok": 0, "puste": 0, "blad": 0, "powtorki": 0, "pominiete": 0}
    for n in sorted(nazwy):
        roz = Path(n).suffix.lower()
        if Path(n).name == "CZYTAJ.md" or roz not in (".pdf", ".docx", ".md", ".txt"):
            licznik["pominiete"] += 1
            continue
        try:
            dane = run(["docker", "exec", "nextcloud", "cat", n])
            skrot = hashlib.sha256(dane).hexdigest()[:16]
            if skrot in widziane:
                licznik["powtorki"] += 1
                continue
            widziane.add(skrot)
            plik = D / "txt" / (skrot + ".txt")
            if not plik.exists():
                if roz in (".pdf", ".docx"):
                    kod = "import sys; from pamiec.ekstrakcja import wyciagnij_tekst; sys.stdout.write(wyciagnij_tekst(%r, sys.stdin.buffer.read()))" % roz
                    plik.write_bytes(run(["docker", "exec", "-i", "pamiec-pamiec-1", "python", "-c", kod], dane))
                else:
                    plik.write_bytes(dane)
            tekst = plik.read_text("utf-8", "replace").strip()
            if len(tekst) < 200:
                licznik["puste"] += 1
                continue
            licznik["ok"] += 1
            teksty.append(tekst)
        except Exception as e:
            licznik["blad"] += 1
            log("  blad pliku:", type(e).__name__)
    log("dokumenty:", licznik, "| znakow", sum(map(len, teksty)))
    return teksty


def polaczenie():
    kod = ("import sqlite3,json;c=sqlite3.connect('/app/backend/data/webui.db');"
           "g=lambda k:json.loads(c.execute('select value from config where key=?',(k,)).fetchone()[0]);"
           "print(json.dumps([g('openai.api_base_urls')[0],g('openai.api_keys')[0]]))")
    return json.loads(run(["docker", "exec", "open_webui", "python3", "-c", kod]))


def model(url, klucz, system, tresc, maks):
    cialo = json.dumps({"model": "qwen4", "stream": False, "temperature": 0.2, "max_tokens": maks,
                        "messages": [{"role": "system", "content": system}, {"role": "user", "content": tresc}]}).encode()
    for proba in range(1, 400):
        try:
            r = urllib.request.urlopen(urllib.request.Request(url.rstrip("/") + "/chat/completions", cialo,
                                       {"Content-Type": "application/json", "Authorization": "Bearer " + klucz}), timeout=1200)
            o = json.load(r)["choices"][0]["message"].get("content") or ""
            if o.strip():
                return o.strip()
            raise RuntimeError("pusta odpowiedz")
        except Exception as e:  # gra na PC, budzenie, sieć
            kod = getattr(e, "code", type(e).__name__)
            if kod == 400 or (kod == "RuntimeError" and proba > 3):
                raise
            if proba % 5 == 1:
                log("  model niedostepny:", kod, "- probuje dalej")
            time.sleep(60)
    raise RuntimeError("model niedostepny")


def kawalki(tekst, ile=CZESC):
    while tekst:
        if len(tekst) <= ile:
            yield tekst
            return
        i = tekst.rfind("\n", ile // 2, ile)
        i = i if i > 0 else ile
        yield tekst[:i]
        tekst = tekst[i:]


MAPA = ("Jesteś redaktorem instrukcji programu enova365. Z podanego fragmentu dokumentacji wypisz po polsku same "
        "praktyczne procedury i ustawienia: jak coś utworzyć, skonfigurować, sprawdzić, naprawić. Zachowaj dokładne "
        "nazwy menu, zakładek, pól i przycisków oraz kolejność kroków. Każdy temat zacznij linią dokładnie w formacie "
        "'### [kategoria] Tytuł', gdzie kategoria to jedna z: " + ", ".join(KATEGORIE) + ". Pod tytułem numerowane "
        "kroki i krótkie uwagi. Nie dodawaj niczego, czego nie ma w tekście, i nie przepisuj wstępów ani reklam. "
        "Jeśli fragment nie zawiera nic praktycznego, odpowiedz: BRAK.")
SKROT = ("Scal notatki o enova365 w zwięzłą instrukcję po polsku. Łącz powtórzenia, zachowaj dokładne nazwy menu, "
         "zakładek, pól i kroki. Układ: nagłówki '## temat' i numerowane kroki. Nie dodawaj niczego od siebie. "
         "Zmieść się w około {ile} znakach; jeśli trzeba wybierać, zostaw to, co najczęściej potrzebne przy pracy.")


def main():
    teksty = wyciagnij()
    if "--tylko-tekst" in sys.argv:
        return
    url, klucz = polaczenie()
    czesci = [c for t in teksty for c in kawalki(t)]
    log("fragmentow:", len(czesci))
    zebrane = {k: [] for k in KATEGORIE}
    for i, c in enumerate(czesci, 1):
        plik = D / "map" / (hashlib.sha256(c.encode()).hexdigest()[:16] + ".md")
        if not plik.exists():
            try:
                plik.write_text(model(url, klucz, MAPA, c, 2200), "utf-8")
            except Exception as e:
                log(f"  fragment {i} pominiety:", type(e).__name__)
                continue
        for blok in re.split(r"(?m)^(?=###+ )", plik.read_text("utf-8")):
            if not blok.startswith("###") or len(blok.strip()) < 80:
                continue
            m = re.match(r"#+ *\[([^\]]+)\]", blok)
            k = m.group(1).strip().lower() if m else None
            zebrane.setdefault(k if k in KATEGORIE else None, []).append(blok.strip())
        if i % 10 == 0 or i == len(czesci):
            log(f"fragment {i}/{len(czesci)}; tematow: {sum(map(len, zebrane.values()))}")
    bez = zebrane.pop(None, [])
    log("tematow bez kategorii:", len(bez))
    opisy = "\n".join(f"{k}: {v}" for k, v in KATEGORIE.items())
    for start in range(0, len(bez), 60):
        paczka = bez[start:start + 60]
        lista = "\n".join(f"{n}. {re.sub(r'^#+ *', '', b.splitlines()[0])[:120]}" for n, b in enumerate(paczka, 1))
        o = model(url, klucz, "Przypisz każdy tytuł tematu enova365 do kategorii. Kategorie:\n" + opisy +
                  "\nOdpowiedz tylko liniami 'numer: kategoria', po jednej dla każdego tytułu.", lista, 1200)
        wybor = {int(n): k for n, k in re.findall(r"(?m)^\W*(\d+)\W+([a-z-]+)", o.lower())}
        for n, b in enumerate(paczka, 1):
            k = wybor.get(n)
            zebrane[k if k in KATEGORIE else "inne"].append(b)
    log("podzial:", {k: len(v) for k, v in zebrane.items() if v})
    for stary in (D / "skills").glob("*.md"):
        stary.unlink()
    for k, bloki in zebrane.items():
        if not bloki:
            continue
        tekst = "\n\n".join(bloki)
        (D / "map" / f"pelne-{k}.txt").write_text(tekst, "utf-8")
        cel_znakow = 24_000
        for runda in range(3):
            if len(tekst) <= cel_znakow + 4000:
                break
            paczki = list(kawalki(tekst))
            limit = max(2500, cel_znakow // len(paczki))
            log(f"skracam {k}: runda {runda + 1}, paczek {len(paczki)}")
            tekst = "\n\n".join(model(url, klucz, SKROT.format(ile=limit), p, limit // 3 + 300) for p in paczki)
        (D / "skills" / f"enova-{k}.md").write_text(tekst, "utf-8")
        log(f"skill enova-{k}: {len(tekst)} znakow z {len(bloki)} tematow")
    log("SKILLE GOTOWE")


def api(path, body=None):
    h = {"Authorization": "Bearer " + (D / "token").read_text().strip(), "Content-Type": "application/json"}
    with urllib.request.urlopen(urllib.request.Request(OW + path, None if body is None else json.dumps(body).encode(), h), timeout=120) as r:
        return json.loads(r.read() or "null")


def zapisz():
    istniejace = {s["id"] for s in api("/skills/")}
    for f in sorted((D / "skills").glob("*.md")):
        k = f.stem.removeprefix("enova-")
        tresc = ("Instrukcja zebrana z dokumentów użytkownika przez lokalny model; może mieć braki i błędy. "
                 "Gdy czegoś tu nie ma, szukaj w bazie wiedzy Enova i nie zgaduj.\n\n" + f.read_text("utf-8"))
        dane = {"id": f.stem, "name": f.stem, "description": "enova365 - " + KATEGORIE[k], "content": tresc,
                "meta": {"tags": ["enova"]}, "is_active": True}
        api(f"/skills/id/{f.stem}/update" if f.stem in istniejace else "/skills/create", dane)
        log("zapisany", f.stem)
    u = api("/skills/id/soneta-ui-style")  # pole plików było obcięte po pierwszym wgraniu
    api("/skills/id/soneta-ui-style/update", {k: u[k] for k in ("id", "name", "description", "content", "meta", "is_active")})
    ids = sorted(s["id"] for s in api("/skills/") if s["id"].startswith(("enova-", "soneta-")))
    wzor = json.loads(run(["docker", "exec", "open_webui", "python3", "-c",
        "import sqlite3,json;c=sqlite3.connect('/app/backend/data/webui.db');"
        "r=c.execute(\"select meta,params from model where id='qwen4'\").fetchone();print(json.dumps([json.loads(r[0]),json.loads(r[1] or '{}')]))"]))
    meta, params = wzor
    meta.update(skillIds=ids, description="Qwen4 ze wszystkimi skillami do enovy - sam dobiera właściwy")
    params.update(function_calling="native", system=(
        "Pomagasz w pracy z enova365. Zanim odpowiesz na pytanie o enovę, wczytaj pasujący skill narzędziem view_skill "
        "(obsługa programu: skille enova-*, programowanie dodatków: enova-dodatki i soneta-*). Wczytaj tylko te, które są "
        "potrzebne. Szczegółów szukaj w bazie wiedzy Enova. Nie zgaduj nazw menu, pól ani klas."))
    model_enova = {"id": "enova-asystent", "base_model_id": "qwen4", "name": "Enova (Qwen4)", "meta": meta,
                   "params": params, "is_active": True, "access_grants": []}
    try:
        api("/models/create", model_enova)
    except urllib.error.HTTPError:
        api("/models/model/update?id=enova-asystent", model_enova)
    log("model enova-asystent zapisany, skilli:", len(ids))
    run(["docker", "exec", "open_webui", "python3", "-c",
         "import sqlite3;c=sqlite3.connect('/app/backend/data/webui.db');"
         "c.execute(\"update config set value='true' where key='skills.lazy_loading.enable'\");c.commit()"])
    run(["docker", "restart", "open_webui"])
    (D / "token").unlink()
    log("GOTOWE")


try:
    zapisz() if "--tylko-zapisz" in sys.argv else main()
except Exception as e:
    log("PRZERWANE:", type(e).__name__, getattr(e, "code", ""))
    sys.exit(1)
