"""Pośrednik paperless-gpt -> Ollama: dopisuje think=false do /api/chat i /api/generate,
a przy obrazach karę za powtórzenia i limit długości.

paperless-gpt przekazuje OLLAMA_THINK tylko modelowi tekstowemu; przy obrazach qwen3.5
„myślał” do końca kontekstu i zwracał pusty tekst.
"""
import json
import os
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CEL = os.environ.get("CEL", "http://host.docker.internal:11434")


class Posrednik(BaseHTTPRequestHandler):
    def _przekaz(self):
        dlugosc = int(self.headers.get("Content-Length") or 0)
        dane = self.rfile.read(dlugosc) if dlugosc else None
        if dane and self.path in ("/api/chat", "/api/generate"):
            tresc = json.loads(dane)
            tresc["think"] = False
            obraz = tresc.get("images") or any(m.get("images") for m in tresc.get("messages") or [])
            if obraz:  # bez tego model potrafi powtarzać w kółko „&nbsp;” do końca kontekstu
                tresc["options"] = {**(tresc.get("options") or {}), "repeat_penalty": 1.05, "num_predict": 1800}
            dane = json.dumps(tresc).encode()
        zapytanie = urllib.request.Request(CEL + self.path, dane, {"Content-Type": "application/json"}, method=self.command)
        try:
            odpowiedz = urllib.request.urlopen(zapytanie, timeout=900)
        except urllib.error.HTTPError as blad:
            odpowiedz = blad
        with odpowiedz:
            self.send_response(odpowiedz.status)
            self.send_header("Content-Type", odpowiedz.headers.get("Content-Type", "application/json"))
            self.end_headers()
            while porcja := odpowiedz.read1(65536):
                self.wfile.write(porcja)

    do_GET = do_POST = do_HEAD = _przekaz

    def log_message(self, *args):
        pass


ThreadingHTTPServer(("0.0.0.0", 11434), Posrednik).serve_forever()
