#!/usr/bin/env python3
import argparse
import configparser
import errno
import hmac
import json
import logging
import re
import socket
import socketserver
import subprocess
import threading
import time
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

MAX_JOB = 1024 * 1024
READ_TIMEOUT = 15
MAX_COPIES = 100
COFFEE_TEXT_LIMIT = 28
LABEL_PATH = Path(__file__).with_name("test-label.zpl")

PAGE = """<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Impresión Zebra</title>
<style>
* { box-sizing: border-box; }
body { font: 1rem/1.5 system-ui, sans-serif; max-width: 60rem; margin: 2.5rem auto; padding: 0 1rem; background: #f6f3ed; color: #2c241f; }
h1, h2, p { margin: 0 0 0.5rem; }
.eyebrow { font-size: 0.8rem; text-transform: uppercase; letter-spacing: 0.1em; color: #674a3b; font-weight: 700; }
.workspace { display: grid; grid-template-columns: 3fr 2fr; gap: 1.25rem; align-items: start; margin-top: 1.25rem; }
.panel { min-width: 0; padding: 1.25rem; background: #fff; border: 1px solid #ded6cb; border-radius: 0.75rem; }
form { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 1rem; }
label { display: block; font-weight: 600; }
.wide { grid-column: 1 / -1; }
input, textarea, button { font: inherit; }
input, textarea { display: block; margin-top: 0.25rem; padding: 0.45rem 0.6rem; width: 100%; background: #fff; color: inherit; border: 1px solid #887a70; border-radius: 0.35rem; }
textarea { min-height: 8rem; font-family: monospace; }
button { padding: 0.6rem 0.85rem; border: 1px solid #733c23; border-radius: 0.35rem; background: #fff; color: #733c23; font-weight: 650; cursor: pointer; }
#coffee-submit { background: #733c23; color: #fff; justify-self: start; }
button:disabled { opacity: 0.65; cursor: wait; }
details { margin-top: 1.25rem; }
summary { font-weight: 700; cursor: pointer; }
details label, .actions { margin-top: 0.8rem; }
.actions { display: flex; flex-wrap: wrap; gap: 0.5rem; }
.preview { margin-top: 0.75rem; padding: 0.85rem; border: 1px dashed #887a70; border-radius: 0.45rem; aspect-ratio: 5 / 3; color: #161616; display: flex; flex-direction: column; gap: 0.2rem; }
.preview-title { font-size: 1.2rem; }
.preview-row { display: grid; grid-template-columns: 5.5rem minmax(0, 1fr); gap: 0.2rem; font-size: 1.125rem; line-height: 1.16; }
.preview-row span, .preview-title { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.preview-footer { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: baseline; border-top: 1px solid #000; padding-top: 0.25rem; margin-top: auto; }
#result { white-space: pre-wrap; overflow-wrap: anywhere; margin-top: 1rem; }
@media (max-width: 42rem) { .workspace { grid-template-columns: minmax(0, 1fr); } }
</style>
</head>
<body>
<header>
  <p class="eyebrow">Impresión Zebra · Café de especialidad</p>
  <h1>Etiqueta de monodosis de café</h1>
  <p>Formato de 50 × 30 mm · Rellena los datos para enviarlos directo a la impresora.</p>
</header>
<main>
  <div class="workspace">
    <form id="coffee" class="panel">
      <label class="wide">Tostador <input name="roaster" maxlength="28" placeholder="Café Altura" required></label>
      <label>Origen <input name="origin" maxlength="28" placeholder="Huila, Colombia" required></label>
      <label>Variedad <input name="variety" maxlength="28" placeholder="Pink Bourbon" required></label>
      <label>Proceso <input name="process" maxlength="28" placeholder="Lavado" required></label>
      <label>Fecha de Tueste <input name="roast_date" type="date" required></label>
      <label>Gramos <input name="grams" type="number" min="0.01" max="999.99" step="0.01" placeholder="18" required></label>
      <label>Copias <input name="copies" type="number" min="1" max="100" step="1" value="1" required></label>
      <button id="coffee-submit" class="wide" type="submit">Imprimir etiqueta</button>
    </form>
    <section class="panel" aria-labelledby="preview-heading">
      <h2 id="preview-heading">Vista previa</h2>
      <span>Orientativa · 50 × 30 mm</span>
      <div class="preview">
        <strong id="preview-roaster" class="preview-title"></strong>
        <div class="preview-row"><b>Origen:</b><span id="preview-origin"></span></div>
        <div class="preview-row"><b>Variedad:</b><span id="preview-variety"></span></div>
        <div class="preview-row"><b>Proceso:</b><span id="preview-process"></span></div>
        <div class="preview-footer"><span>Tueste <span id="preview-date"></span></span><b id="preview-grams"></b></div>
      </div>
    </section>
  </div>
  <p id="result" role="status"></p>
  <details class="panel">
    <summary>Avanzado · Token, código ZPL y pruebas</summary>
    <label for="token">Token de API (solo si está configurado)</label>
    <input id="token" type="password" autocomplete="off">
    <label for="zpl">Código ZPL</label>
    <textarea id="zpl" placeholder="^XA … ^XZ"></textarea>
    <div class="actions">
      <button id="print" type="button">Enviar ZPL</button>
      <button id="test" type="button">Imprimir etiqueta de prueba</button>
      <button id="status" type="button">Consultar estado</button>
    </div>
  </details>
</main>
<script>
async function request(path, method, body, contentType) {
  const result = document.getElementById("result");
  const token = document.getElementById("token").value;
  const headers = {};
  if (token) headers.Authorization = "Bearer " + token;
  if (contentType) headers["Content-Type"] = contentType;
  result.textContent = "Enviando…";
  try {
    const response = await fetch(path, {method, headers, body});
    const data = await response.json();
    result.textContent = data.error || data.status || ("Enviado a la cola: " + data.job);
  } catch {
    result.textContent = "No se pudo conectar con el servidor.";
  }
}
const form = document.getElementById("coffee");
const storageKey = "zebra-coffee-label";
const fields = ["roaster", "origin", "variety", "process", "roast_date", "grams", "copies"];
const now = new Date();
form.elements.roast_date.value = new Date(now.getTime() - now.getTimezoneOffset() * 60000)
  .toISOString().slice(0, 10);
try {
  const saved = JSON.parse(localStorage.getItem(storageKey));
  if (saved) for (const name of fields) {
    if (typeof saved[name] === "string" && saved[name]) form.elements[name].value = saved[name];
  }
} catch {}

function updatePreview() {
  for (const [field, fallback] of Object.entries({
    roaster: "Tu tostador", origin: "—", variety: "—", process: "—"
  })) {
    document.getElementById("preview-" + field).textContent = form.elements[field].value || fallback;
  }
  document.getElementById("preview-date").textContent =
    form.elements.roast_date.value.split("-").reverse().join("-");
  document.getElementById("preview-grams").textContent =
    (form.elements.grams.value.replace(".", ",") || "—") + " g";
}
form.addEventListener("input", updatePreview);
updatePreview();
form.addEventListener("submit", async event => {
  event.preventDefault();
  const values = Object.fromEntries(new FormData(form));
  try { localStorage.setItem(storageKey, JSON.stringify(values)); } catch {}
  const body = JSON.stringify({...values, grams: form.elements.grams.valueAsNumber,
    copies: form.elements.copies.valueAsNumber});
  const button = document.getElementById("coffee-submit");
  button.disabled = true;
  await request("/coffee", "POST", body, "application/json");
  button.disabled = false;
});
document.getElementById("print").onclick = () =>
  request("/print", "POST", document.getElementById("zpl").value, "text/plain; charset=utf-8");
document.getElementById("test").onclick = () => request("/test", "POST");
document.getElementById("status").onclick = () => request("/status", "GET");
</script>
</body></html>""".encode("utf-8")


@dataclass(frozen=True)
class Settings:
    queue: str = "zebra"
    bind: str = "0.0.0.0"
    tcp_port: int = 9100
    http_port: int = 8081
    api_token: str = ""


def read_config(path):
    config = configparser.ConfigParser(interpolation=None)
    with open(path, encoding="utf-8") as handle:
        config.read_file(handle)
    section = config["server"]
    defaults = Settings()
    settings = Settings(
        section.get("queue", defaults.queue),
        section.get("bind", defaults.bind),
        section.getint("tcp_port", defaults.tcp_port),
        section.getint("http_port", defaults.http_port),
        section.get("api_token", defaults.api_token),
    )
    if not re.fullmatch(r"[a-zA-Z0-9_.][a-zA-Z0-9_.-]{0,126}", settings.queue):
        raise ValueError("Nombre de cola inválido")
    if not all(1 <= port <= 65535 for port in (settings.tcp_port, settings.http_port)):
        raise ValueError("Los puertos deben estar entre 1 y 65535")
    if settings.tcp_port == settings.http_port:
        raise ValueError("TCP y HTTP deben usar puertos diferentes")
    if settings.api_token and not re.fullmatch(r"[!-~]{1,256}", settings.api_token):
        raise ValueError("El token debe ser ASCII visible, sin espacios, de hasta 256 caracteres")
    return settings


def cups_command(args, data=None):
    result = subprocess.run(args, input=data, capture_output=True, check=True, timeout=10)
    return result.stdout.decode("utf-8", errors="replace").strip()


def submit(queue, data, copies=1):
    return cups_command(["lp", "-d", queue, "-o", "raw", "-n", str(copies), "--"], data)


def test_label():
    host = re.sub(r"[^a-zA-Z0-9.-]", "-", socket.gethostname())[:23]
    return LABEL_PATH.read_bytes().replace(b"{{HOSTNAME}}", host.encode("ascii"))


def read_raw_job(sock):
    deadline = time.monotonic() + READ_TIMEOUT
    data = bytearray()
    while len(data) <= MAX_JOB:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Tiempo de recepción agotado")
        sock.settimeout(remaining)
        chunk = sock.recv(min(65536, MAX_JOB + 1 - len(data)))
        if not chunk:
            return bytes(data)
        data.extend(chunk)
    raise ValueError("Trabajo demasiado grande")


class RawHandler(socketserver.BaseRequestHandler):
    def handle(self):
        try:
            data = read_raw_job(self.request)
            if data:
                submit(self.server.settings.queue, data)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            logging.warning("Trabajo TCP fallido desde %s: %s", self.client_address[0], error)


class RequestError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def validated_copies(value):
    if type(value) is not int or not 1 <= value <= MAX_COPIES:
        raise RequestError(400, f"copies debe ser un entero entre 1 y {MAX_COPIES}.")
    return value


def coffee_text(value, name):
    if not isinstance(value, str):
        raise RequestError(400, f"Ingresa {name}.")
    value = unicodedata.normalize("NFC", " ".join(value.split()))
    value = "".join(char for char in value if char.isprintable() and char not in "^~").strip()
    if not value:
        raise RequestError(400, f"Ingresa {name}.")
    return value if len(value) <= COFFEE_TEXT_LIMIT else value[:COFFEE_TEXT_LIMIT - 3] + "..."


def coffee_label(payload):
    if not isinstance(payload, dict):
        raise RequestError(400, "El cuerpo debe ser un objeto JSON.")
    roaster = coffee_text(payload.get("roaster"), "el tostador")
    origin = coffee_text(payload.get("origin"), "el origen")
    variety = coffee_text(payload.get("variety"), "la variedad")
    process = coffee_text(payload.get("process"), "el proceso")
    copies = validated_copies(payload.get("copies", 1))

    value = payload.get("roast_date")
    try:
        if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            raise ValueError
        roast_date = date.fromisoformat(value)
    except ValueError:
        raise RequestError(400, "Ingresa una fecha de tueste válida (AAAA-MM-DD).") from None
    printed_date = f"{roast_date.day:02d}-{roast_date.month:02d}-{roast_date.year:04d}"

    grams = payload.get("grams")
    if (type(grams) not in (int, Decimal)
            or not Decimal("0.01") <= grams <= Decimal("999.99") or grams != round(grams, 2)):
        raise RequestError(400, "Ingresa entre 0,01 y 999,99 gramos, con hasta dos decimales.")
    printed_grams = f"{grams:.2f}".rstrip("0").rstrip(".").replace(".", ",") + " g"

    def text(x, y, height, width, value):
        width = min(width, (384 - x) * 3 // (4 * len(value)))
        return f"^FO{x},{y}^A0N,{height},{width}^FD{value}^FS"

    lines = [
        "^XA", "^CI28", "^PW400", "^LL240", "^MNY", "^LH0,0",
        text(16, 9, 35, 31, roaster),
        text(16, 49, 32, 24, "Origen:"),
        text(122, 49, 32, 25, origin),
        text(16, 84, 32, 24, "Variedad:"),
        text(122, 84, 32, 25, variety),
        text(16, 119, 32, 24, "Proceso:"),
        text(122, 119, 32, 25, process),
        "^FO16,157^GB368,2,2^FS",
        text(16, 169, 18, 14, "Fecha de Tueste"),
        text(16, 193, 25, 20, printed_date),
        text(218, 180, 40, 28, printed_grams),
        "^XZ",
    ]
    return "\n".join(lines).encode("utf-8"), copies


class WebHandler(BaseHTTPRequestHandler):
    timeout = READ_TIMEOUT

    def setup(self):
        super().setup()
        self.deadline = time.monotonic() + READ_TIMEOUT

    def respond(self, code, body, content_type, headers=()):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, code, payload, headers=()):
        self.respond(code, json.dumps(payload).encode("utf-8"), "application/json", headers)

    def authorized(self):
        token = self.server.settings.api_token
        if not token:
            return True
        auth = self.headers.get("Authorization", "").encode("latin-1")
        if hmac.compare_digest(auth, ("Bearer " + token).encode("ascii")):
            return True
        self.send_json(401, {"error": "Token requerido o inválido."},
                       (("WWW-Authenticate", "Bearer"),))
        return False

    def read_body(self):
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,10}", lengths[0]):
            raise RequestError(411, "Se requiere un Content-Length válido.")
        size = int(lengths[0])
        if size > MAX_JOB:
            raise RequestError(413, "El trabajo supera 1 MiB.")
        if self.headers.get("Transfer-Encoding"):
            raise RequestError(400, "Transfer-Encoding no admitido.")
        data = bytearray()
        while len(data) < size:
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            self.connection.settimeout(remaining)
            chunk = self.rfile.read1(min(65536, size - len(data)))
            if not chunk:
                raise RequestError(400, "El cuerpo está incompleto.")
            data.extend(chunk)
        return bytes(data)

    def print_body(self):
        content_type = self.headers.get_content_type()
        if content_type not in ("text/plain", "application/octet-stream", "application/json"):
            raise RequestError(415, "Usa text/plain, application/octet-stream o application/json.")
        data = self.read_body()
        copies = 1
        if content_type == "application/json":
            try:
                payload = json.loads(data)
                data = payload["zpl"].encode("utf-8")
                copies = payload.get("copies", 1)
            except (ValueError, KeyError, AttributeError, TypeError, RecursionError):
                raise RequestError(400, "El JSON debe contener zpl como texto.") from None
            copies = validated_copies(copies)
            if len(data) > MAX_JOB:
                raise RequestError(413, "El trabajo supera 1 MiB.")
        if not data.strip():
            raise RequestError(400, "El trabajo está vacío.")
        return data, copies

    def coffee_body(self):
        if self.headers.get_content_type() != "application/json":
            raise RequestError(415, "Usa application/json.")
        body = self.read_body()
        try:
            payload = json.loads(body, parse_float=Decimal)
        except (ValueError, InvalidOperation, RecursionError):
            raise RequestError(400, "Ingresa un objeto JSON válido.") from None
        return coffee_label(payload)

    def do_GET(self):
        if self.path == "/":
            self.respond(200, PAGE, "text/html; charset=utf-8")
        elif self.path == "/status":
            if self.authorized():
                queue = self.server.settings.queue
                try:
                    status = cups_command(["lpstat", "-p", queue])
                except (OSError, subprocess.SubprocessError) as error:
                    self.cups_error(error)
                else:
                    self.send_json(200, {"queue": queue, "status": status})
        else:
            self.send_json(404, {"error": "Ruta no encontrada."})

    def do_POST(self):
        if self.path not in ("/print", "/test", "/coffee"):
            self.send_json(404, {"error": "Ruta no encontrada."})
            return
        origin = self.headers.get("Origin")
        if self.headers.get("Sec-Fetch-Site") == "cross-site" or (
            origin is not None and origin != "http://" + self.headers.get("Host", "")
        ):
            self.send_json(403, {"error": "Origen no permitido."})
            return
        if not self.authorized():
            return
        try:
            if self.path == "/coffee":
                data, copies = self.coffee_body()
            elif self.path == "/print":
                data, copies = self.print_body()
            else:
                data, copies = test_label(), 1
        except RequestError as error:
            self.send_json(error.code, {"error": str(error)})
            return
        except TimeoutError:
            self.send_json(408, {"error": "Tiempo de recepción agotado."})
            return
        except OSError as error:
            logging.error("No se pudo leer la etiqueta de prueba: %s", error)
            self.send_json(500, {"error": "No se pudo leer la etiqueta de prueba."})
            return
        try:
            job = submit(self.server.settings.queue, data, copies)
        except (OSError, subprocess.SubprocessError) as error:
            self.cups_error(error)
        else:
            self.send_json(202, {"job": job})

    def cups_error(self, error):
        logging.error("Fallo de CUPS: %s", error)
        self.send_json(503, {"error": "CUPS no pudo procesar la solicitud; revisa el servicio y la cola."})


class BoundedThreads(socketserver.ThreadingMixIn):
    daemon_threads = True

    def __init__(self, address, handler, settings):
        self.settings = settings
        self.slots = threading.BoundedSemaphore(16)
        super().__init__(address, handler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


class RawServer(BoundedThreads, socketserver.TCPServer):
    allow_reuse_address = True


class WebServer(BoundedThreads, HTTPServer):
    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address


def open_listener(server_type, handler, settings, protocol, port):
    try:
        return server_type((settings.bind, port), handler, settings)
    except OSError as error:
        if error.errno != errno.EADDRINUSE:
            raise
        raise OSError(
            error.errno,
            f"{protocol} {settings.bind}:{port} está en uso. "
            f"Identifica el proceso con `sudo ss -ltnp | grep :{port}` "
            "y elige otro puerto en /etc/zebra-printserver.conf.",
        ) from error


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="/etc/zebra-printserver.conf")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    try:
        settings = read_config(args.config)
        with open_listener(RawServer, RawHandler, settings, "TCP RAW", settings.tcp_port) as raw:
            with open_listener(WebServer, WebHandler, settings, "HTTP", settings.http_port) as web:
                threading.Thread(target=raw.serve_forever, daemon=True).start()
                logging.info("Cola %s: HTTP %s:%d, TCP %s:%d", settings.queue,
                             settings.bind, settings.http_port, settings.bind, settings.tcp_port)
                try:
                    web.serve_forever()
                finally:
                    raw.shutdown()
    except (OSError, configparser.Error, KeyError, ValueError) as error:
        logging.error("No se pudo iniciar el servidor: %s", error)
        return 1
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
