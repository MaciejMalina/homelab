#!/usr/bin/env python3
"""
wake_proxy.py - proxy budzące PC przy pierwszym zapytaniu (Wake-on-LAN) i przekazujące ruch do llama-server.

Działa na Raspberry Pi (tylko biblioteka standardowa, Python 3.8+).
Klienci (OpenCode, Aider, Claude Code itp.) wskazują na to proxy zamiast na PC.

Konfiguracja przez zmienne środowiskowe:
  BACKEND_URL      adres serwera na PC, np. https://host.example.ts.net  (bez końcowego /)      [wymagane]
  PC_MAC           MAC PC do Wake-on-LAN, np. AA:BB:CC:DD:EE:FF                              [wymagane]
  API_KEY          klucz, który musi przyjść od klienta (Bearer lub x-api-key); bez klucza  [zalecane]
                   zapytanie jest odrzucane BEZ budzenia PC. Przekazywany dalej do backendu bez zmian.
  LISTEN_HOST      domyślnie 127.0.0.1 (wystaw przez `tailscale serve`)
  LISTEN_PORT      domyślnie 8080
  WOL_BROADCAST    domyślnie 255.255.255.255 (adres rozgłoszeniowy LAN, np. 192.0.2.255)
  WOL_PORT         domyślnie 9
  WAKE_TIMEOUT     ile sekund czekać na PC po wysłaniu pakietu, domyślnie 300
  WOL_REPEAT       co ile sekund powtarzać pakiet WoL podczas czekania, domyślnie 20
  UPSTREAM_TIMEOUT limit odczytu z backendu w sekundach (ładowanie modelu), domyślnie 600
  STALL_TIMEOUT    po pierwszym fragmencie strumienia (SSE): ile sekund ciszy kończy go błędem, domyślnie 120
  KEEPALIVE        co ile sekund wysyłać komentarz SSE podczas czekania (stream), domyślnie 10
  HEALTH_PATH      domyślnie /health; wartość "tcp" = gotowość oznacza samo udane połączenie TCP z BACKEND_URL

  MODELS           lista modeli po przecinku; zwracana na GET /v1/models, gdy PC śpi

GET nigdy nie budzi PC (Open WebUI odpytuje listę modeli przy samym otwarciu strony):
przy śpiącym PC /v1/models i /models zwracają listę z MODELS, inne GET dostają 503.

Endpointy własne: GET /_status (stan, bez budzenia), GET /_wake (wymaga klucza; budzi i czeka),
GET /_activity (bez klucza): od kiedy proxy budziło PC i kiedy był ostatni POST - czyta to auto-wyłączanie na PC.
"""
import http.client
import json
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

HOP_BY_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te",
              "trailers", "transfer-encoding", "upgrade", "host", "content-length"}


def env(name, default=None, cast=lambda x: x):
    v = os.environ.get(name)
    if v is None or v == "":
        return default
    return cast(v)


BACKEND_URL = str(env("BACKEND_URL", "")).rstrip("/")
PC_MAC = str(env("PC_MAC", ""))
API_KEY = str(env("API_KEY", ""))
AGENT_URL = os.environ.get("AGENT_URL", "")
AGENT_TOKEN = os.environ.get("AGENT_TOKEN", "")
LISTEN_HOST = str(env("LISTEN_HOST", "127.0.0.1"))
LISTEN_PORT = env("LISTEN_PORT", 8080, int)
WOL_BROADCAST = str(env("WOL_BROADCAST", "255.255.255.255"))
WOL_PORT = env("WOL_PORT", 9, int)
WAKE_TIMEOUT = env("WAKE_TIMEOUT", 300, float)
WOL_REPEAT = env("WOL_REPEAT", 20, float)
UPSTREAM_TIMEOUT = env("UPSTREAM_TIMEOUT", 600, float)
STALL_TIMEOUT = env("STALL_TIMEOUT", 120, float)
KEEPALIVE = env("KEEPALIVE", 10, float)
HEALTH_PATH = str(env("HEALTH_PATH", "/health"))
MODELS = [m.strip() for m in str(env("MODELS", "")).split(",") if m.strip()]


def log(msg):
    sys.stderr.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    sys.stderr.flush()


def magic_packet(mac):
    raw = bytes.fromhex(mac.replace(":", "").replace("-", ""))
    if len(raw) != 6:
        raise ValueError("PC_MAC musi mieć 6 bajtów")
    return b"\xff" * 6 + raw * 16


def send_wol():
    pkt = magic_packet(PC_MAC)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.sendto(pkt, (WOL_BROADCAST, WOL_PORT))


def backend_conn(timeout):
    u = urlsplit(BACKEND_URL)
    cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
    return cls(u.hostname, u.port, timeout=timeout), (u.path or "")


def backend_ready():
    """True, jeśli backend odpowiada na /health kodem 200 (krótki timeout; uśpiony PC = False)."""
    if HEALTH_PATH == "tcp":
        try:
            u = urlsplit(BACKEND_URL)
            port = u.port or (443 if u.scheme == "https" else 80)
            with socket.create_connection((u.hostname, port), timeout=3):
                return True
        except Exception:
            return False
    try:
        conn, base = backend_conn(3)
        try:
            conn.request("GET", base + HEALTH_PATH)
            return conn.getresponse().status == 200
        finally:
            conn.close()
    except Exception:
        return False


def agent_call(path, data=None):
    """Zapytanie do pc-agenta; zwraca kod HTTP albo 0, gdy nie odpowiada."""
    req = urllib.request.Request(AGENT_URL.rstrip("/") + path, data=data,
                                 headers={"X-Agent-Token": AGENT_TOKEN, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=4) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:  # noqa: BLE001
        return 0


def gaming():
    """True, gdy agent mówi, że na PC trwa gra (model jest wtedy zatrzymany, nie ma na co czekać)."""
    if not AGENT_URL:
        return False
    req = urllib.request.Request(AGENT_URL.rstrip("/") + "/api/wezel", headers={"X-Agent-Token": AGENT_TOKEN})
    try:
        with urllib.request.urlopen(req, timeout=4) as r:
            return json.load(r).get("stan") == "gra"
    except Exception:  # noqa: BLE001
        return False  # agent nie odpowiada: PC śpi albo jest wyłączony


def claim_session():
    """Po WoL zgłasza agentowi, że to proxy obudziło PC (dzięki temu agent sam go wyłączy)."""
    deadline = time.time() + 180
    while time.time() < deadline:
        code = agent_call("/api/wezel/obudzil", json.dumps({"zrodlo": "llm-proxy"}).encode())
        if code:
            log("agent /obudzil -> %d" % code)
            return
        time.sleep(3)


class WakeState:
    """Jedno wspólne budzenie dla wielu równoległych zapytań."""

    def __init__(self):
        self.lock = threading.Lock()
        self.last_wol = 0.0
        self.wake_start = 0.0  # pierwszy pakiet ostatniego budzenia
        self.active = 0        # zapytania POST w toku
        self.last_post = 0.0   # koniec ostatniego zapytania POST

    def busy(self, delta):
        with self.lock:
            self.active += delta
            self.last_post = time.time()

    def activity(self):
        now = time.time()
        age = lambda t: round(now - t) if t else None
        with self.lock:
            return {"wake_age": age(self.wake_start), "post_age": age(self.last_post), "active": self.active}

    def poke(self):
        with self.lock:
            if time.time() - self.last_wol >= WOL_REPEAT:
                if time.time() - self.last_wol >= 120:  # dłuższa przerwa = nowe budzenie, nie powtórka
                    self.wake_start = time.time()
                    # Tylko gdy PC naprawdę nie działał: działający należy do właściciela.
                    if AGENT_URL and not agent_call("/api/wezel"):
                        threading.Thread(target=claim_session, daemon=True).start()
                try:
                    send_wol()
                    log("wysłano pakiet WoL do %s" % PC_MAC)
                except Exception as e:  # noqa: BLE001
                    log("błąd WoL: %s" % e)
                self.last_wol = time.time()


WAKE = WakeState()


def authorized(headers):
    if not API_KEY:
        return True
    auth = headers.get("Authorization", "")
    if auth.startswith("Bearer ") and auth[7:].strip() == API_KEY:
        return True
    return headers.get("x-api-key", "").strip() == API_KEY


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"  # odpowiedź kończy się zamknięciem połączenia: prosty streaming bez chunkingu
    server_version = "wake-proxy/1.0"

    def log_message(self, format, *args):  # noqa: A002
        log("%s %s" % (self.address_string(), format % args))

    # ---- pomocnicze odpowiedzi
    def _send_json(self, code, obj, extra=None):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_gaming(self):
        return self._send_json(503, {"error": "trwa gra na PC, spróbuj później"}, {"Retry-After": "300"})

    def _read_body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n > 0 else b""

    # ---- czekanie na PC
    def _wait_ready(self, keepalive_sse=False):
        """Budzi PC i czeka. Zwraca True/False. Przy keepalive_sse wysyła komentarze SSE."""
        deadline = time.time() + WAKE_TIMEOUT
        last_ka = 0.0
        while True:
            if backend_ready():
                return True
            if time.time() >= deadline:
                return False
            WAKE.poke()
            # krótkie kroki po 1 s, żeby keepalive szedł regularnie niezależnie od tempa odpytywania PC
            for _ in range(2):
                if keepalive_sse and time.time() - last_ka >= KEEPALIVE:
                    self.wfile.write(b": waking PC\n\n")
                    self.wfile.flush()
                    last_ka = time.time()
                time.sleep(1)

    # ---- główna obsługa
    def do_GET(self):
        self._handle()

    def do_POST(self):
        WAKE.busy(1)
        try:
            self._handle()
        finally:
            WAKE.busy(-1)

    def do_PUT(self):
        self._handle()

    def do_DELETE(self):
        self._handle()

    def do_OPTIONS(self):
        self._handle()

    def _handle(self):
        path = self.path.split("?", 1)[0]
        if path == "/_status":
            return self._send_json(200, {"pc_ready": backend_ready()})
        if path == "/_activity":
            return self._send_json(200, WAKE.activity())
        if not authorized(self.headers):
            self._read_body()
            return self._send_json(401, {"error": "unauthorized"})  # bez budzenia PC
        if path == "/_wake":
            if not backend_ready() and gaming():
                return self._send_gaming()
            ok = backend_ready() or self._wait_ready()
            return self._send_json(200 if ok else 503, {"pc_ready": ok})

        if self.command == "GET" and not backend_ready():
            if path in ("/v1/models", "/models") and MODELS:
                data = [{"id": m, "object": "model", "created": 0, "owned_by": "wake-proxy"} for m in MODELS]
                return self._send_json(200, {"object": "list", "data": data})
            return self._send_json(503, {"error": "PC śpi"}, {"Retry-After": "30"})

        try:
            body = self._read_body()
        except Exception:
            return self._send_json(400, {"error": "bad request body"})
        wants_stream = False
        if body:
            try:
                wants_stream = bool(json.loads(body).get("stream"))
            except Exception:
                pass

        sse_started = False
        if not backend_ready():
            if gaming():
                return self._send_gaming()
            if wants_stream:
                # trzymaj klienta przy życiu: od razu 200 + komentarze SSE (ignorowane przez klientów SSE)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                sse_started = True
                self.wfile.flush()
            ok = self._wait_ready(keepalive_sse=wants_stream)
            if not ok:
                msg = "PC nie wstał w %d s" % WAKE_TIMEOUT
                log(msg)
                if sse_started:
                    self.wfile.write(("data: " + json.dumps({"error": {"message": msg}}) + "\n\n").encode())
                    return
                return self._send_json(503, {"error": msg}, {"Retry-After": "30"})

        self._forward(body, sse_started)

    def _forward(self, body, sse_started):
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_BY_HOP}
        try:
            conn, base = backend_conn(UPSTREAM_TIMEOUT)
            conn.request(self.command, base + self.path, body=body or None, headers=headers)
            sock = conn.sock  # getresponse() potrafi odpiąć gniazdo od conn
            resp = conn.getresponse()
        except Exception as e:  # noqa: BLE001
            msg = "błąd połączenia z backendem: %s" % e
            log(msg)
            if sse_started:
                self.wfile.write(("data: " + json.dumps({"error": {"message": msg}}) + "\n\n").encode())
                return
            return self._send_json(502, {"error": msg})

        try:
            if sse_started:
                # nagłówki 200 już poszły; przekaż treść, a błąd backendu zamień na zdarzenie SSE
                if resp.status != 200:
                    txt = resp.read().decode("utf-8", "replace")
                    self.wfile.write(("data: " + json.dumps({"error": {"status": resp.status, "message": txt}}) + "\n\n").encode())
                    return
            else:
                self.send_response(resp.status)
                for k, v in resp.getheaders():
                    if k.lower() not in HOP_BY_HOP:
                        self.send_header(k, v)
                self.end_headers()
            sse = resp.status == 200 and "text/event-stream" in (resp.getheader("Content-Type") or "")
            started = False
            while True:
                try:
                    chunk = resp.read1(8192)
                except socket.timeout:
                    limit = STALL_TIMEOUT if started and sse else UPSTREAM_TIMEOUT
                    msg = "backend przestał odpowiadać (cisza %d s), odpowiedź jest niepełna" % limit
                    log(msg)
                    if sse:
                        self.wfile.write(("\n\ndata: " + json.dumps({"error": {"message": msg}}) + "\n\n").encode())
                    break
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
                if sse and not started:
                    # pierwszy fragment przyszedł: model załadowany, dłuższa cisza to zawieszenie
                    started = True
                    sock.settimeout(STALL_TIMEOUT)
        except (BrokenPipeError, ConnectionResetError):
            pass  # klient się rozłączył
        finally:
            conn.close()


def main():
    missing = [n for n, v in (("BACKEND_URL", BACKEND_URL), ("PC_MAC", PC_MAC)) if not v]
    if missing:
        sys.exit("Brak wymaganych zmiennych: " + ", ".join(missing))
    magic_packet(PC_MAC)  # walidacja MAC
    if not API_KEY:
        log("UWAGA: brak API_KEY - każdy w tailnecie może budzić PC")
    srv = ThreadingHTTPServer((LISTEN_HOST, LISTEN_PORT), Handler)
    srv.daemon_threads = True
    log("nasłuch na %s:%d -> %s (WoL %s)" % (LISTEN_HOST, LISTEN_PORT, BACKEND_URL, PC_MAC))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
