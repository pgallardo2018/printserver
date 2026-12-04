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
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

MAX_JOB = 1024 * 1024
READ_TIMEOUT = 15
MAX_COPIES = 100
LABEL_PATH = Path(__file__).with_name("test-label.zpl")

PAGE = """<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Impresión Zebra</title>
<style>
body { font: 1rem system-ui, sans-serif; max-width: 42rem; margin: 2rem auto; padding: 0 1rem; }
label, textarea { display: block; margin: 0.75rem 0; }
textarea { box-sizing: border-box; width: 100%; min-height: 12rem; font-family: monospace; }
button { margin: 0 0.5rem 0.5rem 0; }
pre { white-space: pre-wrap; }
</style>
</head>
<body>
<h1>Impresión Zebra</h1>
<label for="zpl">Código ZPL</label>
<textarea id="zpl" placeholder="^XA … ^XZ"></textarea>
<label for="token">Token de API (solo si está configurado)</label>
<input id="token" type="password" autocomplete="off">
<p>
  <button id="print">Enviar ZPL</button>
  <button id="test">Imprimir etiqueta de prueba</button>
  <button id="status">Consultar estado</button>
</p>
<pre id="result" role="status"></pre>
<script>
async function request(path, method, body) {
  const result = document.getElementById("result");
  const token = document.getElementById("token").value;
  const headers = {};
  if (token) headers.Authorization = "Bearer " + token;
  if (body !== undefined) headers["Content-Type"] = "text/plain; charset=utf-8";
  try {
    const response = await fetch(path, {method, headers, body});
    const data = await response.json();
    result.textContent = data.error || data.status || data.job;
  } catch {
    result.textContent = "No se pudo conectar con el servidor.";
  }
}
document.getElementById("print").onclick = () =>
  request("/print", "POST", document.getElementById("zpl").value);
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
            if type(copies) is not int or not 1 <= copies <= MAX_COPIES:
                raise RequestError(400, f"copies debe ser un entero entre 1 y {MAX_COPIES}.")
            if len(data) > MAX_JOB:
                raise RequestError(413, "El trabajo supera 1 MiB.")
        if not data.strip():
            raise RequestError(400, "El trabajo está vacío.")
        return data, copies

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
        if self.path not in ("/print", "/test"):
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
            data, copies = self.print_body() if self.path == "/print" else (test_label(), 1)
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
