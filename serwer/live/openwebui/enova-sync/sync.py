#!/usr/bin/env python3
"""Cotygodniowa synchronizacja bazy wiedzy "Enova" w Open WebUI (serwer).

Źródła: repozytoria github.com/soneta oraz strony modułów z enova.pl. Wgrywane są tylko paczki,
których treść się zmieniła. Skrypt rusza wyłącznie pliki, które sam dodał (state.json).
"""
import hashlib, html, json, re, subprocess, sys, time, urllib.request, uuid
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPOS = Path("/mnt/data/enova-sync/repos")
STATE = ROOT / "state.json"
KEY = ROOT / "api-key"
LOCK = Path("/run/jarvis-locks/enova-sync.lock")  # idle-shutdown.sh: świeży *.lock = nie wyłączaj
API = "http://127.0.0.1:3080/api/v1"
KB = "7c3e8c69-2c0e-472f-bfa6-2b733d13e87d"
LIMIT = 400_000
UA = "Mozilla/5.0 (compatible; docs-reader)"
SOURCES = {"soneta-erp-skills": (".md",), "Samples": (".cs", ".md", ".xml"), "Examples": (".cs", ".md", ".xml"),
           "Soneta.Platform.Developer": (".md", ".cs"), "Soneta.MsBuild.SDK": (".md",)}


def log(*a):
    print(time.strftime("%F %T"), *a, flush=True)
    if LOCK.parent.is_dir():
        LOCK.touch()


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    return urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")


class Text(HTMLParser):
    SKIP = {"script", "style", "nav", "header", "footer", "form", "noscript", "svg", "button", "select", "aside"}
    BLOCK = {"p", "div", "li", "h1", "h2", "h3", "h4", "h5", "br", "tr", "section"}

    def __init__(self, everything):
        super().__init__()
        self.depth, self.on, self.out = 0, everything, []

    def handle_starttag(self, tag, attrs):
        if tag == "main":
            self.on = True
        if tag in self.SKIP:
            self.depth += 1
        if tag in self.BLOCK:
            self.out.append("\n")
        if tag in ("h1", "h2", "h3"):
            self.out.append("#" * (int(tag[1]) + 1) + " ")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.depth:
            self.depth -= 1
        if tag in self.BLOCK:
            self.out.append("\n")
        if tag == "main":
            self.on = False

    def handle_data(self, data):
        if self.on and not self.depth:
            self.out.append(data)


def pack(prefix, blocks):
    """Dzieli bloki na pliki do LIMIT znaków; kolejność stała, więc bez zmian w źródle skrót się nie zmienia."""
    out, buf, size = {}, [], 0
    for block in blocks:
        if buf and size + len(block) > LIMIT:
            out[f"{prefix}-{len(out) + 1:02d}.md"] = "".join(buf)
            buf, size = [], 0
        buf.append(block)
        size += len(block)
    if buf:
        out[f"{prefix}-{len(out) + 1:02d}.md"] = "".join(buf)
    return out


def repo_bundles(repo, exts):
    path = REPOS / repo
    if (path / ".git").is_dir():
        subprocess.run(["git", "-C", str(path), "pull", "--ff-only", "-q"], check=True, timeout=300)
    else:
        subprocess.run(["git", "clone", "--depth", "1", "-q", f"https://github.com/soneta/{repo}.git", str(path)],
                       check=True, timeout=600)
    names = subprocess.run(["git", "-C", str(path), "-c", "core.quotepath=off", "ls-files", "-s"],
                           capture_output=True, text=True, check=True).stdout.splitlines()
    groups = {}
    for line in names:
        meta, name = line.split("\t", 1)
        if meta.startswith("120000") or not name.lower().endswith(exts):  # dowiązań nie czytamy
            continue
        text = (path / name).read_text("utf-8-sig", "replace")
        if len(text) > 150_000 and name.endswith(".xml"):
            continue
        if not name.endswith(".md"):
            text = "```%s\n%s\n```\n" % ("csharp" if name.endswith(".cs") else "xml", text)
        parts = name.split("/")
        group = f"soneta-kod-{repo}"
        if repo == "soneta-erp-skills":
            group = "soneta-docs-" + (parts[1] if parts[0] == "skills" and len(parts) > 2 else "ogolne")
        url = f"https://github.com/soneta/{repo}/blob/HEAD/{name.replace(' ', '%20')}"
        groups.setdefault(group, []).append(f"\n\n# Plik: {repo}/{name}\nŹródło: {url}\n\n{text}")
    out = {}
    for group, blocks in sorted(groups.items()):
        out.update(pack(group, blocks))
    return out


def site_bundles():
    urls = set()
    for name in ("system-modules", "solutions"):
        xml = fetch(f"https://enova.pl/{name}-sitemap1.xml")
        urls.update(re.findall(r"<loc>(https://enova\.pl/(?:moduly-systemu|rozwiazania)/[^<]*)</loc>", xml))
        time.sleep(2)
    if len(urls) < 50:
        raise RuntimeError(f"mapa strony zwróciła tylko {len(urls)} adresów")
    blocks = []
    for url in sorted(urls):
        page = fetch(url)  # błąd przerywa całość źródła: niepełny zestaw nie może zastąpić pełnego
        parser = Text("<main" not in page)
        parser.feed(page)
        lines, last = [], None
        for line in "".join(parser.out).split("\n"):
            line = re.sub(r"[ \t\xa0]+", " ", line).strip()
            if line and line != last and line.strip("# "):
                lines.append(line)
                last = line
        title = re.search(r"<title>(.*?)</title>", page, re.S)
        title = html.unescape(title.group(1)).split(" - ")[0].split(" | ")[0].strip() if title else url
        blocks.append(f"# enova365: {title}\nŹródło: {url}\n\n" + "\n".join(lines) + "\n\n\n")
        time.sleep(2)
    return pack("enova-strona-moduly", blocks)


def wiedza_bundles():
    """Notatki, które Jarvis sam zebrał, i poprawki użytkownika (Nextcloud: Enova/Wiedza)."""
    katalog = "/var/www/html/data/admin/files/Enova/Wiedza"
    def w_nc(*cmd):
        return subprocess.run(["docker", "exec", "nextcloud", *cmd], capture_output=True, check=True, timeout=60).stdout
    nazwy = sorted(n for n in w_nc("find", katalog, "-maxdepth", "1", "-name", "*.md", "-print0").decode().split("\0") if n)
    blocks = []
    for sciezka in nazwy:
        nazwa = sciezka.rsplit("/", 1)[-1]
        opis = ("Poprawki i wyjaśnienia użytkownika: gdy inne materiały mówią co innego, ma rację ten plik."
                if nazwa == "Zapamiętane.md" else "Notatka zebrana z internetu, niesprawdzona.")
        blocks.append(f"\n\n# Plik: Enova/Wiedza/{nazwa}\n{opis}\n\n" + w_nc("cat", sciezka).decode("utf-8-sig", "replace"))
    return pack("enova-wiedza", blocks)
def api(method, path, body=None, content_type="application/json", timeout=1800):
    req = urllib.request.Request(API + path, data=body, method=method,
                                 headers={"Authorization": "Bearer " + KEY.read_text().strip()})
    if body is not None:
        req.add_header("Content-Type", content_type)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or "null")


def preload():
    subprocess.run(["docker", "exec", "open_webui", "curl", "-s", "-m", "180", "-o", "/dev/null",
                    "http://ai_ollama:11434/api/embed", "-d",
                    '{"model":"bge-m3","input":"test","keep_alive":"30m"}'], check=False, timeout=200)


def remove(file_id):
    api("POST", f"/knowledge/{KB}/file/remove?delete_file=true", json.dumps({"file_id": file_id}).encode())


def upload(name, text):
    boundary = uuid.uuid4().hex
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="metadata"\r\n\r\n'
            f'{json.dumps({"knowledge_id": KB})}\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
            f'Content-Type: text/markdown\r\n\r\n').encode() + text.encode() + f"\r\n--{boundary}--\r\n".encode()
    for attempt in range(1, 4):
        preload()
        file_id = None
        try:
            file_id = api("POST", "/files/?process=true&process_in_background=false", body,
                          f"multipart/form-data; boundary={boundary}")["id"]
            status = (api("GET", f"/files/{file_id}").get("data") or {}).get("status")
            if status == "completed":
                return file_id
            raise RuntimeError(f"status {status}")
        except Exception as e:
            log(f"  próba {attempt} nieudana dla {name}: {e}")
            if file_id:
                try:
                    api("DELETE", f"/files/{file_id}")
                except Exception as e2:
                    log("  nie usunięto nieudanego pliku:", e2)
            time.sleep(60)
    return None


def linked_ids():
    ids, page = set(), 1
    while True:
        items = api("GET", f"/knowledge/{KB}/files?page={page}")["items"]
        new = {i["id"] for i in items} - ids
        if not new:
            return ids
        ids |= new
        page += 1


def main():
    REPOS.mkdir(parents=True, exist_ok=True)
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    # Częste sprawdzenie bez zmian nie łączy się z Open WebUI (ruch odsuwałby usypianie serwera).
    if sys.argv[1:] == ["enova-wiedza"]:
        nowe = {n: hashlib.sha256(t.encode()).hexdigest() for n, t in wiedza_bundles().items()}
        stare = {n: v["sha"] for n, v in state.items() if v["source"] == "enova-wiedza"}
        if nowe == stare or not nowe:
            return 0
    linked = linked_ids()
    failed = False
    sources = [(f"soneta-{r}", lambda r=r, e=e: repo_bundles(r, e)) for r, e in SOURCES.items()]
    sources.append(("enova-strona", site_bundles))
    sources.append(("enova-wiedza", wiedza_bundles))
    tylko = sys.argv[1:]  # np. "enova-wiedza": częste, tanie sprawdzenie samych notatek
    if tylko:
        sources = [(n, b) for n, b in sources if n in tylko]
    zmiany = False
    for source, build in sources:
        try:
            bundles = build()
            if not bundles:
                raise RuntimeError("brak plików")
        except Exception as e:
            log(f"{source}: pomijam, stare pliki zostają ({e})")
            failed = True
            continue
        ok = True
        for name, text in bundles.items():
            digest = hashlib.sha256(text.encode()).hexdigest()
            old = state.get(name)
            if old and old["sha"] == digest and old["id"] in linked:
                continue
            zmiany = True
            log(f"wgrywam {name} ({len(text) // 1000} tys. znaków)")
            file_id = upload(name, text)
            if not file_id:
                ok = False
                failed = True
                continue
            if old and old["id"] in linked:
                remove(old["id"])
            state[name] = {"id": file_id, "sha": digest, "source": source}
            STATE.write_text(json.dumps(state, indent=1))
        if ok:  # paczki, które zniknęły ze źródła
            for name in [n for n, v in state.items() if v["source"] == source and n not in bundles]:
                if state[name]["id"] in linked:
                    remove(state[name]["id"])
                log("usunięto nieaktualny", name)
                del state[name]
                STATE.write_text(json.dumps(state, indent=1))
    if failed or zmiany or not tylko:
        log("koniec" + (" z błędami" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        LOCK.unlink(missing_ok=True)
