import http.client
import json
import socket
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import zebra_printserver as server


class ServiceTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(server.subprocess, "run")
        self.run = patcher.start()
        self.addCleanup(patcher.stop)
        self.run.return_value.stdout = b"request id is zebra-1 (0 file(s))\n"
        settings = server.Settings(queue="custom-zebra", api_token="my-token")
        self.web = self.start_server(server.WebServer, server.WebHandler, settings)
        self.raw = self.start_server(server.RawServer, server.RawHandler, settings)

    def start_server(self, kind, handler, settings):
        instance = kind(("127.0.0.1", 0), handler, settings)
        self.addCleanup(instance.server_close)
        thread = threading.Thread(target=instance.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(instance.shutdown)
        return instance

    def request(self, method, path, body=None, headers=None, token=True):
        headers = {"Authorization": "Bearer my-token", **(headers or {})} if token else (headers or {})
        connection = http.client.HTTPConnection(*self.web.server_address, timeout=2)
        try:
            connection.request(method, path, body, headers)
            with connection.getresponse() as response:
                data = response.read()
                if response.getheader("Content-Type") == "application/json":
                    data = json.loads(data)
                return response.status, data
        finally:
            connection.close()

    def assert_printed(self, data, copies=1):
        self.run.assert_called_once_with(
            ["lp", "-d", "custom-zebra", "-o", "raw", "-n", str(copies), "--"],
            input=data, capture_output=True, check=True, timeout=10,
        )

    def test_page(self):
        status, page = self.request("GET", "/", token=False)
        self.assertEqual(status, 200)
        self.assertIn("Etiqueta de monodosis de café".encode("utf-8"), page)
        self.assertIn(b'name="roast_date" type="date"', page)
        self.assertIn(b"Avanzado", page)
        self.assertIn(b"<textarea", page)
        self.assertIn(b"Imprimir etiqueta de prueba", page)
        self.run.assert_not_called()

    def test_http_text_preserves_bytes(self):
        data = b"^XA^FD hola\xa1 \r\n^XZ"
        status, reply = self.request("POST", "/print", data, {"Content-Type": "text/plain"})
        self.assertEqual(status, 202)
        self.assertIn("zebra-1", reply["job"])
        self.assert_printed(data)

    def test_http_json_copies(self):
        data = "^XA^FDImpresión^FS^XZ"
        reply = self.request("POST", "/print", json.dumps({"zpl": data, "copies": 3}),
                             {"Content-Type": "application/json"})
        self.assertEqual(reply[0], 202)
        self.assert_printed(data.encode("utf-8"), 3)

    def test_invalid_requests(self):
        for data in (b'"text"', b'{"copies":1}', b'{"zpl":[]}',
                     b'{"zpl":"ok","copies":true}', b'{"zpl":"ok","copies":0}',
                     b'{"zpl":"ok","copies":101}', b'{"zpl":" "}', b'not JSON'):
            with self.subTest(data=data):
                response = self.request("POST", "/print", data, {"Content-Type": "application/json"})
                self.assertEqual(response[0], 400)
        self.assertEqual(self.request("POST", "/print", b"x", {"Content-Type": "image/png"})[0], 415)
        self.assertEqual(self.request("POST", "/print", b"", {
            "Content-Type": "text/plain", "Content-Length": str(server.MAX_JOB + 1),
        })[0], 413)
        self.run.assert_not_called()

    def coffee_request(self, **overrides):
        body = {
            "roaster": "Café Altura", "origin": "Huila, Colombia", "variety": "Piñón",
            "process": "Lavado", "roast_date": "2026-12-04", "grams": 18,
        }
        return self.request("POST", "/coffee", json.dumps({**body, **overrides}),
                            {"Content-Type": "application/json"})

    def test_coffee_label_and_copies(self):
        status, reply = self.coffee_request(grams=18.25, copies=3)
        self.assertEqual(status, 202)
        self.assertIn("zebra-1", reply["job"])
        data = self.run.call_args.kwargs["input"]
        self.assert_printed(data, 3)
        label = data.decode("utf-8")
        for command in ("^CI28", "^PW400", "^LL240", "^MNY", "^LH0,0"):
            self.assertIn(command, label.splitlines())
        for value in ("Café Altura", "Huila, Colombia", "Piñón", "Lavado", "04-12-2026", "18,25 g"):
            self.assertIn(f"^FD{value}^FS", label)
        for value in ("Origen:", "Huila, Colombia", "Variedad:", "Piñón", "Proceso:", "Lavado"):
            self.assertRegex(label, rf"\^A0N,32,\d+\^FD{value}\^FS")

    def test_coffee_truncates_sanitized_fields(self):
        self.assertEqual(self.coffee_request(roaster="^Ca\u0066e\u0301~\x00 Altura",
                                             origin="W" * 100)[0], 202)
        data = self.run.call_args.kwargs["input"]
        self.assert_printed(data, 1)
        self.assertIn("^FDCafé Altura^FS".encode("utf-8"), data)
        self.assertIn(b"^FD" + b"W" * 25 + b"...^FS", data)
        self.assertIn(b"^A0N,32,7^FD" + b"W" * 25 + b"...^FS", data)
        self.assertNotIn(b"~", data)
        self.assertNotIn(b"\x00", data)

    def test_coffee_rejects_invalid_fields_and_bodies(self):
        for fields in ({"roaster": "^ ~"}, {"origin": False}, {"variety": None}, {"process": ""},
                       {"roast_date": "2026-02-29"}, {"roast_date": "04-12-2026"},
                       {"grams": 0}, {"grams": 1000}, {"grams": 1.234}, {"grams": "18"}, {"grams": True},
                       {"copies": 0}, {"copies": 101}, {"copies": True}):
            with self.subTest(fields=fields):
                status, reply = self.coffee_request(**fields)
                self.assertEqual(status, 400)
                self.assertIn("error", reply)
        for body in (b"{", b"[]"):
            self.assertEqual(self.request("POST", "/coffee", body, {"Content-Type": "application/json"})[0],
                             400)
        self.assertEqual(self.request("POST", "/coffee", b"text", {"Content-Type": "text/plain"})[0], 415)
        self.run.assert_not_called()

    def test_token_is_required_for_api(self):
        for method, route in (("GET", "/status"), ("POST", "/test"), ("POST", "/print"), ("POST", "/coffee")):
            self.assertEqual(self.request(method, route, token=False)[0], 401)
        self.run.assert_not_called()

    def test_rejects_cross_origin_posts(self):
        self.assertEqual(self.request("POST", "/test", headers={"Origin": "https://other.test"})[0], 403)
        self.assertEqual(self.request("POST", "/coffee", headers={"Origin": "https://other.test"})[0], 403)
        self.run.assert_not_called()

    def test_test_label_replaces_and_sanitizes_hostname(self):
        with patch.object(server.socket, "gethostname", return_value="my^pi"):
            self.assertEqual(self.request("POST", "/test")[0], 202)
        data = server.LABEL_PATH.read_bytes().replace(b"{{HOSTNAME}}", b"my-pi")
        self.assertIn(b"^BC", data)
        self.assertIn(b"^BQ", data)
        for command in (b"^PW400", b"^LL240", b"^MNY", b"^LH0,0", b"^CI28"):
            self.assertIn(command, data.splitlines())
        self.assert_printed(data)

    def test_status(self):
        self.run.return_value.stdout = b"printer custom-zebra is idle.\n"
        self.assertEqual(self.request("GET", "/status"),
                         (200, {"queue": "custom-zebra", "status": "printer custom-zebra is idle."}))
        self.run.assert_called_once_with(["lpstat", "-p", "custom-zebra"], input=None,
                                         capture_output=True, check=True, timeout=10)

    def test_cups_error(self):
        self.run.side_effect = subprocess.CalledProcessError(1, ["lp"])
        with self.assertLogs(level="ERROR"):
            status, reply = self.request("POST", "/test")
        self.assertEqual(status, 503)
        self.assertIn("CUPS", reply["error"])

    def raw_job(self, data):
        with socket.create_connection(self.raw.server_address, timeout=2) as client:
            client.sendall(data)
            client.shutdown(socket.SHUT_WR)
            self.assertEqual(client.recv(1), b"")

    def test_tcp_forwards_only_after_eof(self):
        with socket.create_connection(self.raw.server_address, timeout=2) as client:
            client.sendall(b"^XA")
            self.run.assert_not_called()
            client.sendall(b"\x00^XZ")
            client.shutdown(socket.SHUT_WR)
            self.assertEqual(client.recv(1), b"")
        self.assert_printed(b"^XA\x00^XZ")

    def test_ignores_empty_and_oversized_tcp_jobs(self):
        self.raw_job(b"")
        with self.assertLogs(level="WARNING"):
            self.raw_job(b"x" * (server.MAX_JOB + 1))
        self.run.assert_not_called()


class ConfigTests(unittest.TestCase):
    def test_shipping_defaults(self):
        path = Path(server.__file__).with_name("zebra-printserver.conf")
        defaults = server.Settings()
        self.assertEqual(defaults.http_port, 8081)
        self.assertEqual(server.read_config(path), defaults)

    def test_custom_config(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "config")
            path.write_text("[server]\nqueue = My-Zebra\nbind = 127.0.0.1\n"
                            "tcp_port = 19100\nhttp_port = 18080\napi_token = token%1\n")
            self.assertEqual(server.read_config(path), server.Settings("My-Zebra", "127.0.0.1",
                                                                     19100, 18080, "token%1"))


class StartupTests(unittest.TestCase):
    def test_bind_conflict_names_the_port_and_protocol(self):
        with socket.socket() as occupied:
            occupied.bind(("127.0.0.1", 0))
            occupied.listen()
            port = occupied.getsockname()[1]
            for protocol in ("HTTP", "TCP RAW"):
                with self.subTest(protocol=protocol):
                    settings = server.Settings(tcp_port=port if protocol == "TCP RAW" else 0,
                                               http_port=port if protocol == "HTTP" else 0)
                    with patch("sys.argv", ["zebra_printserver.py"]), \
                            patch.object(server, "read_config", return_value=settings), \
                            self.assertLogs(level="ERROR") as logs:
                        self.assertEqual(server.main(), 1)
                    message = logs.output[0]
                    self.assertIn(f"{protocol} 0.0.0.0:{port}", message)
                    self.assertIn(f"sudo ss -ltnp | grep :{port}", message)
                    self.assertIn("/etc/zebra-printserver.conf", message)


if __name__ == "__main__":
    unittest.main()
