#!/usr/bin/env python3
"""Manage offline credentials and generate separate Xray deployment bundles."""

import argparse
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import urlencode
import uuid

DEFAULT_PORT = 8443
PROFILE_PATH = "/connect"
TRANSPORTS = ("xhttp", "tcp")
INVENTORY = "inventory.json"
PRIVATE_DESTINATIONS = [
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8",
    "169.254.0.0/16", "172.16.0.0/12", "192.168.0.0/16",
    "198.18.0.0/15", "224.0.0.0/4", "240.0.0.0/4",
    "::/128", "::1/128", "fc00::/7", "fe80::/10", "ff00::/8",
]


def hostname(value):
    if len(value) > 253 or not re.fullmatch(
        r"(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+"
        r"[a-zA-Z](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", value
    ):
        raise argparse.ArgumentTypeError("use a DNS hostname for TLS")
    return value.lower()


def port(value):
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("invalid TCP port") from exc
    if not 1024 <= number <= 65535:
        raise argparse.ArgumentTypeError("choose a TCP port between 1024 and 65535")
    return number


def literal_ip(value):
    try:
        return str(ipaddress.IPv4Address(value))
    except ValueError as exc:
        raise argparse.ArgumentTypeError("provide the exit VPS IPv4 address") from exc


def device_name(value):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", value):
        raise argparse.ArgumentTypeError("use a device name with letters, numbers, _ or -")
    return value


def private_directory(path):
    path.mkdir(mode=0o700, exist_ok=True)
    stat = path.stat()
    if path.is_symlink() or stat.st_uid != os.getuid() or stat.st_mode & 0o077:
        raise ValueError("state directories must be private and owned by the operator")


def write_private(path, value):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as output:
        temp = Path(output.name)
        try:
            json.dump(value, output, ensure_ascii=False, indent=2)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        except BaseException:
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def stream(transport, *, server_name=None):
    tls = {"minVersion": "1.3"}
    if server_name is None:
        tls["certificates"] = [{
            "certificateFile": "tls/fullchain.pem",
            "keyFile": "tls/privkey.pem",
        }]
    else:
        tls["serverName"] = server_name
    result = {"network": transport, "security": "tls", "tlsSettings": tls}
    if transport == "xhttp":
        result["xhttpSettings"] = {"path": PROFILE_PATH, "mode": "auto"}
    return result


def inbound(credentials, transport):
    return {
        "tag": "incoming",
        "listen": "0.0.0.0",
        "port": DEFAULT_PORT,
        "protocol": "vless",
        "settings": {
            "clients": [{"id": credential} for credential in credentials],
            "decryption": "none",
        },
        "streamSettings": stream(transport),
    }


def entry_config(inventory):
    return {
        "log": {"access": "none", "error": "none", "loglevel": "none", "dnsLog": False},
        "inbounds": [inbound(inventory["devices"].values(), inventory["transport"])],
        "outbounds": [{
            "tag": "exit-hop",
            "protocol": "vless",
            "settings": {
                "address": inventory["exit_ip"],
                "port": inventory["exit_port"],
                "id": inventory["hop_id"],
                "encryption": "none",
            },
            "streamSettings": stream("tcp", server_name=inventory["exit_host"]),
        }],
        "routing": {
            "domainStrategy": "AsIs",
            "rules": [{"type": "field", "network": "tcp,udp", "outboundTag": "exit-hop"}],
        },
    }


def exit_config(inventory):
    return {
        "log": {"access": "none", "error": "none", "loglevel": "none", "dnsLog": False},
        "inbounds": [inbound([inventory["hop_id"]], "tcp")],
        "outbounds": [{
            "tag": "internet",
            "protocol": "freedom",
            "settings": {
                "firewall": [{"action": "block", "ip": PRIVATE_DESTINATIONS + [inventory["exit_ip"]]}],
            },
            "streamSettings": {"sockopt": {"domainStrategy": "UseIP"}},
        }],
    }


def profile(inventory, name):
    params = {
        "encryption": "none",
        "security": "tls",
        "sni": inventory["entry_host"],
        "type": inventory["transport"],
    }
    if inventory["transport"] == "xhttp":
        params.update(path=PROFILE_PATH, mode="auto")
    return (
        f'vless://{inventory["devices"][name]}@{inventory["entry_host"]}:'
        f'{inventory["entry_port"]}?{urlencode(params)}#{name}'
    )


def manage(args):
    private_directory(args.state)
    lock_fd = os.open(args.state / ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(lock_fd, "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = args.state / INVENTORY
        if args.command == "init":
            if path.exists():
                raise ValueError("inventory already exists; it was not changed")
            if args.entry_host == args.exit_host:
                raise ValueError("entry and exit must have distinct TLS names")
            write_private(path, {
                "entry_host": args.entry_host,
                "entry_port": args.entry_port,
                "exit_host": args.exit_host,
                "exit_ip": args.exit_ip,
                "exit_port": args.exit_port,
                "transport": args.transport,
                "hop_id": str(uuid.uuid4()),
                "devices": {},
            })
            return
        if not path.is_file():
            raise ValueError("initialize the inventory first")
        inventory = json.loads(path.read_text())
        devices = inventory["devices"]
        if args.command == "add":
            if args.name in devices:
                raise ValueError("device already exists")
            devices[args.name] = str(uuid.uuid4())
            write_private(path, inventory)
        elif args.command == "revoke":
            if args.name not in devices:
                raise ValueError("unknown device")
            del devices[args.name]
            write_private(path, inventory)
        elif args.command == "set-transport":
            inventory["transport"] = args.transport
            write_private(path, inventory)
        elif args.command == "profile":
            if args.name not in devices:
                raise ValueError("unknown device")
            print(profile(inventory, args.name))
        elif args.command == "list":
            for name in sorted(devices):
                print(name)
        elif args.command == "render":
            for role, config, public_port in (
                ("entry", entry_config(inventory), inventory["entry_port"]),
                ("exit", exit_config(inventory), inventory["exit_port"]),
            ):
                directory = args.state / role
                private_directory(directory)
                write_private(directory / "config.json", config)
                print(f"{role}: {public_port}/tcp (container: {DEFAULT_PORT}/tcp)")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, default=Path(__file__).parent / "state")
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init")
    init.add_argument("--entry-host", required=True, type=hostname)
    init.add_argument("--entry-port", default=DEFAULT_PORT, type=port)
    init.add_argument("--exit-host", required=True, type=hostname)
    init.add_argument("--exit-ip", required=True, type=literal_ip)
    init.add_argument("--exit-port", default=DEFAULT_PORT, type=port)
    init.add_argument("--transport", choices=TRANSPORTS, default="xhttp")
    for name in ("add", "revoke", "profile"):
        commands.add_parser(name).add_argument("name", type=device_name)
    commands.add_parser("set-transport").add_argument("transport", choices=TRANSPORTS)
    commands.add_parser("list")
    commands.add_parser("render")
    args = parser.parse_args()
    try:
        manage(args)
    except (OSError, ValueError, KeyError) as exc:
        if isinstance(exc, (OSError, json.JSONDecodeError, KeyError)):
            print("relay-vpn: could not read or write private state", file=sys.stderr)
        else:
            print(f"relay-vpn: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
