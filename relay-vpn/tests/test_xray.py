"""Exercise the actual pinned Xray binaries with local synthetic destinations."""

import contextlib
import copy
import http.server
import importlib.util
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
import uuid

MODULE_PATH = Path(__file__).resolve().parents[1] / "manage.py"
SPEC = importlib.util.spec_from_file_location("relay_manage", MODULE_PATH)
manage = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(manage)
XRAY = os.environ.get("XRAY_BIN")
MARKER = b"relay-route-ok"
# Query: fixture.test A/IN. The fixture answers 192.0.2.10.
DNS_QUERY = bytes.fromhex("123401000001000000000000") + b"\x07fixture\x04test\x00\x00\x01\x00\x01"
DNS_REPLY = bytes.fromhex("123481800001000100000000") + DNS_QUERY[12:] + bytes.fromhex("c00c00010001000000000004c000020a")


class IPv6HTTPServer(http.server.ThreadingHTTPServer):
    address_family = socket.AF_INET6


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Length", str(len(MARKER)))
        self.end_headers()
        self.wfile.write(MARKER)

    def log_message(self, *args):
        pass


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_port(port, process):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("Xray exited before listening")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError("Xray listener did not start")


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


@unittest.skipUnless(XRAY and shutil.which("openssl") and shutil.which("curl"), "set XRAY_BIN to the official binary")
class XrayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        tls = self.directory / "tls"
        tls.mkdir()
        subprocess.run([
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
            "-keyout", str(tls / "privkey.pem"), "-out", str(tls / "fullchain.pem"),
            "-subj", "/CN=entry.test", "-addext", "subjectAltName=DNS:entry.test,DNS:exit.test",
            "-days", "1",
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.env = dict(os.environ, SSL_CERT_FILE=str(tls / "fullchain.pem"), XRAY_LOCATION_CERT=str(self.directory))
        self.entry_port, self.exit_port, self.socks_port = (free_port() for _ in range(3))
        self.inventory = {
            "entry_host": "entry.test",
            "exit_host": "exit.test",
            "entry_port": self.entry_port,
            "exit_port": self.exit_port,
            "exit_ip": "127.0.0.1",
            "transport": "xhttp",
            "hop_id": str(uuid.uuid4()),
            "devices": {"phone": str(uuid.uuid4())},
        }
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.thread.join, 2)
        self.addCleanup(self.server.shutdown)
        self.target_port = self.server.server_address[1]

    def config_file(self, name, config):
        path = self.directory / (name + ".json")
        path.write_text(json.dumps(config))
        checked = subprocess.run([XRAY, "run", "-test", "-config", str(path)], cwd=self.directory, env=self.env, capture_output=True, text=True)
        self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
        return path

    @contextlib.contextmanager
    def core(self, name, config, port):
        config = copy.deepcopy(config)
        config["log"] = {"loglevel": "debug"}
        path = self.config_file(name, config)
        with (self.directory / (name + ".log")).open("w+") as logs:
            process = subprocess.Popen([XRAY, "run", "-config", str(path)], cwd=self.directory, env=self.env, stdout=logs, stderr=logs)
            try:
                try:
                    wait_port(port, process)
                except RuntimeError:
                    logs.seek(0)
                    self.fail(logs.read())
                yield process
            except BaseException:
                logs.seek(0)
                print(name, logs.read())
                raise
            finally:
                stop(process)

    def configs(self, *, allow_test_target=True, entry_transport=None):
        inventory = copy.deepcopy(self.inventory)
        if entry_transport:
            inventory["transport"] = entry_transport
        entry = manage.entry_config(inventory)
        exit = manage.exit_config(inventory)
        entry["inbounds"][0]["port"] = self.entry_port
        exit["inbounds"][0]["port"] = self.exit_port
        # The synthetic service lives on loopback. Production deliberately blocks
        # it. Allow only this destination/port in the positive test fixture.
        if allow_test_target:
            exit["outbounds"][0]["settings"]["firewall"].insert(0, {
                "action": "allow", "ip": ["127.0.0.1", "::1"], "port": str(self.target_port),
            })
        client = {
            "log": {"loglevel": "none"},
            "inbounds": [{"port": self.socks_port, "listen": "127.0.0.1", "protocol": "socks", "settings": {"udp": True}}],
            "outbounds": [{
                "protocol": "vless",
                "settings": {
                    "address": "127.0.0.1", "port": self.entry_port,
                    "id": inventory["devices"]["phone"], "encryption": "none",
                },
                "streamSettings": manage.stream(inventory["transport"], server_name=inventory["entry_host"]),
            }],
        }
        client["outbounds"][0]["streamSettings"]["tlsSettings"]["useSystemCA"] = True
        entry["outbounds"][0]["streamSettings"]["tlsSettings"]["useSystemCA"] = True
        return client, entry, exit

    def request(self, *, ip="127.0.0.1"):
        return subprocess.run([
            "curl", "--silent", "--show-error", "--fail", "--max-time", "5",
            "--noproxy", "", "--socks5-hostname", f"127.0.0.1:{self.socks_port}",
            f"http://{ip}:{self.target_port}/",
        ], capture_output=True)

    def assert_rejected(self, client, entry, exit):
        with self.core("exit", exit, self.exit_port), self.core("entry", entry, self.entry_port), self.core("client", client, self.socks_port):
            self.assertNotEqual(self.request().returncode, 0)

    def test_production_config_validates(self):
        self.config_file("entry-original", manage.entry_config(self.inventory))
        self.config_file("exit-original", manage.exit_config(self.inventory))

    def test_xhttp_tls_chain_and_exit_loss(self):
        client, entry, exit = self.configs()
        with self.core("exit", exit, self.exit_port) as exit_process, self.core("entry", entry, self.entry_port), self.core("client", client, self.socks_port):
            result = self.request()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, MARKER)
            stop(exit_process)
            self.assertNotEqual(self.request().returncode, 0, "entry fell back to direct access")

    def test_tcp_profile(self):
        client, entry, exit = self.configs(entry_transport="tcp")
        with self.core("exit", exit, self.exit_port), self.core("entry", entry, self.entry_port), self.core("client", client, self.socks_port):
            result = self.request()
            self.assertEqual(result.stdout, MARKER, result.stderr)

    def test_ipv6_destination_over_chain(self):
        try:
            server = IPv6HTTPServer(("::1", 0), Handler)
        except OSError:
            self.skipTest("IPv6 loopback unavailable")
        with server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.target_port = server.server_address[1]
            try:
                client, entry, exit = self.configs()
                with self.core("exit", exit, self.exit_port), self.core("entry", entry, self.entry_port), self.core("client", client, self.socks_port):
                    result = self.request(ip="[::1]")
                    self.assertEqual(result.stdout, MARKER, result.stderr)
            finally:
                server.shutdown()
                thread.join(2)

    def test_domain_resolved_at_exit(self):
        client, entry, exit = self.configs()
        with self.core("exit", exit, self.exit_port), self.core("entry", entry, self.entry_port), self.core("client", client, self.socks_port):
            result = self.request(ip="localhost")
            self.assertEqual(result.stdout, MARKER, result.stderr)

    def test_revoked_device(self):
        client, entry, exit = self.configs(entry_transport="tcp")
        entry["inbounds"][0]["settings"]["clients"] = []
        self.assert_rejected(client, entry, exit)

    def test_exit_rejects_device_credential(self):
        client, entry, exit = self.configs(entry_transport="tcp")
        entry["outbounds"][0]["settings"]["id"] = self.inventory["devices"]["phone"]
        self.assert_rejected(client, entry, exit)

    def test_exit_rejects_private_destination(self):
        self.assert_rejected(*self.configs(allow_test_target=False, entry_transport="tcp"))

    def test_wrong_exit_tls_name(self):
        client, entry, exit = self.configs(entry_transport="tcp")
        entry["outbounds"][0]["streamSettings"]["tlsSettings"]["serverName"] = "wrong.test"
        self.assert_rejected(client, entry, exit)

    def test_wrong_entry_tls_name(self):
        client, entry, exit = self.configs(entry_transport="tcp")
        client["outbounds"][0]["streamSettings"]["tlsSettings"]["serverName"] = "wrong.test"
        self.assert_rejected(client, entry, exit)

    def test_dns_udp_over_both_hops(self):
        # A synthetic DNS query and response, both carried by the actual core.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as target:
            target.bind(("127.0.0.1", 0))
            self.target_port = target.getsockname()[1]
            target.settimeout(8)
            def echo():
                try:
                    data, address = target.recvfrom(512)
                    if data == DNS_QUERY:
                        target.sendto(DNS_REPLY, address)
                except OSError:
                    pass
            echo_thread = threading.Thread(target=echo, daemon=True)
            echo_thread.start()
            client, entry, exit = self.configs()
            with self.core("exit", exit, self.exit_port), self.core("entry", entry, self.entry_port), self.core("client", client, self.socks_port), socket.create_connection(("127.0.0.1", self.socks_port), timeout=5) as tcp, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
                tcp.sendall(b"\x05\x01\x00")
                self.assertEqual(tcp.recv(2), b"\x05\x00")
                tcp.sendall(b"\x05\x03\x00\x01\x00\x00\x00\x00\x00\x00")
                response = tcp.recv(10)
                self.assertEqual(response[:4], b"\x05\x00\x00\x01")
                relay_port = int.from_bytes(response[8:10], "big")
                udp.settimeout(8)
                packet = b"\x00\x00\x00\x01" + socket.inet_aton("127.0.0.1") + self.target_port.to_bytes(2, "big") + DNS_QUERY
                udp.sendto(packet, ("127.0.0.1", relay_port))
                reply, _ = udp.recvfrom(512)
                self.assertEqual(reply[10:], DNS_REPLY)
            echo_thread.join(2)


if __name__ == "__main__":
    unittest.main()
