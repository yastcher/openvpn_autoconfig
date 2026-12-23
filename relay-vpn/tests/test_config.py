import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import parse_qs, urlsplit

CLI = Path(__file__).resolve().parents[1] / "manage.py"


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name) / "state"
        self.run_cli("init", "--entry-host", "entry.example.com", "--exit-host", "exit.example.com", "--exit-ip", "203.0.113.5")

    def run_cli(self, *args, ok=True):
        run = subprocess.run([sys.executable, str(CLI), "--state", str(self.state), *args], capture_output=True, text=True)
        if ok:
            self.assertEqual(run.returncode, 0, run.stderr)
        else:
            self.assertNotEqual(run.returncode, 0)
        return run.stdout

    def render(self):
        self.run_cli("render")
        return tuple(json.loads((self.state / role / "config.json").read_text()) for role in ("entry", "exit"))

    def test_chain_and_profile(self):
        self.run_cli("add", "phone")
        self.run_cli("add", "router")
        entry, exit = self.render()
        inbound = entry["inbounds"][0]
        clients = inbound["settings"]["clients"]
        self.assertEqual(len({c["id"] for c in clients}), 2)
        self.assertEqual(len(entry["outbounds"]), 1)
        hop = entry["outbounds"][0]
        self.assertEqual(hop["protocol"], "vless")
        self.assertEqual(hop["settings"]["address"], "203.0.113.5")
        self.assertEqual(hop["streamSettings"]["tlsSettings"]["serverName"], "exit.example.com")
        self.assertNotIn("allowInsecure", hop["streamSettings"]["tlsSettings"])
        self.assertEqual(hop["settings"]["id"], exit["inbounds"][0]["settings"]["clients"][0]["id"])
        self.assertNotIn(exit["inbounds"][0]["settings"]["clients"][0]["id"], [c["id"] for c in clients])
        profile = urlsplit(self.run_cli("profile", "phone").strip())
        self.assertEqual((profile.hostname, profile.port), ("entry.example.com", 8443))
        self.assertEqual(profile.username, clients[0]["id"])
        params = parse_qs(profile.query)
        self.assertEqual(params["security"], ["tls"])
        self.assertEqual(params["type"], ["xhttp"])
        self.assertEqual(params["path"], ["/connect"])
        self.assertEqual(params["sni"], ["entry.example.com"])
        for config in (entry, exit):
            self.assertEqual(config["log"]["access"], "none")
            self.assertFalse(config["log"]["dnsLog"])
        self.assertEqual(exit["outbounds"][0]["streamSettings"]["sockopt"]["domainStrategy"], "UseIP")
        self.assertEqual(exit["outbounds"][0]["settings"]["firewall"][0]["action"], "block")
        self.assertEqual(exit["outbounds"][0]["protocol"], "freedom")

    def test_revoke_and_duplicate(self):
        self.run_cli("add", "phone")
        first = self.run_cli("profile", "phone")
        self.run_cli("add", "phone", ok=False)
        self.assertEqual(self.run_cli("profile", "phone"), first)
        self.assertNotIn(urlsplit(first).username, self.run_cli("list"))
        self.run_cli("revoke", "phone")
        self.run_cli("profile", "phone", ok=False)
        self.assertEqual(self.render()[0]["inbounds"][0]["settings"]["clients"], [])
        self.run_cli("add", "phone")
        self.assertNotEqual(self.run_cli("profile", "phone"), first)

    def test_state_and_bundle_private(self):
        self.run_cli("render")
        for path in (self.state, self.state / "entry", self.state / "exit"):
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o700)
        for path in (self.state / "inventory.json", self.state / "entry" / "config.json", self.state / "exit" / "config.json"):
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        self.run_cli("init", "--entry-host", "other.example.com", "--exit-host", "exit.example.com", "--exit-ip", "203.0.113.5", ok=False)

    def test_transport_switch_preserves_credentials(self):
        self.run_cli("add", "phone")
        initial = urlsplit(self.run_cli("profile", "phone"))
        self.run_cli("set-transport", "tcp")
        changed = urlsplit(self.run_cli("profile", "phone"))
        self.assertEqual(initial.username, changed.username)
        self.assertEqual(parse_qs(changed.query)["type"], ["tcp"])
        self.assertEqual(self.render()[0]["inbounds"][0]["streamSettings"]["network"], "tcp")

    def test_invalid_inputs(self):
        self.run_cli("add", "../../secret", ok=False)
        self.run_cli("revoke", "missing", ok=False)
        self.assertEqual(self.run_cli("list"), "")


if __name__ == "__main__":
    unittest.main()
