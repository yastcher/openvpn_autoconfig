# Xray relay

Xray configuration generator and Docker Compose deployment.

## Requirements

- Two hosts with Docker Engine and the Compose plugin.
- A DNS name and trusted TLS certificate for each host.
- Python 3.10+ on the machine generating configurations.

## Generate configurations

From `relay-vpn/` on the operator's machine:

```sh
python3 manage.py init \
  --entry-host entry.example.com \
  --exit-host exit.example.com \
  --exit-ip 203.0.113.5

python3 manage.py add device-1
python3 manage.py render
python3 manage.py profile device-1
```

Replace the reserved example names and IP with actual values. The default public
port is 8443/TCP; `--entry-port` and `--exit-port` change it.

Keep the inventory in `state/` offline. Device profiles contain credentials.
Copy only each host's configuration over SSH:

```sh
scp state/exit/config.json operator@exit.example.com:relay-config.json
scp state/entry/config.json operator@entry.example.com:relay-config.json
```

## Deploy

Use a separate checkout on each host and an unused public port. Start the exit first. From `relay-vpn/`
in that checkout, set the role, public port and TLS hostname:

```sh
export RELAY_ROLE=exit
export RELAY_PORT=8443
DOMAIN=exit.example.com
```

On the other host, use `RELAY_ROLE=entry` and its hostname and port.

If needed, obtain a certificate via DNS-01 (with an installed Certbot):

```sh
sudo certbot certonly --manual --preferred-challenges dns -d "$DOMAIN"
```

Create the requested DNS TXT record. Manual certificates require manual renewal
or automated DNS hooks. See the [Certbot guide](https://eff-certbot.readthedocs.io/en/stable/using.html).

Install the transferred config and certificate. Use the actual certificate
paths reported by Certbot, or equivalent paths for an existing certificate.
The container runs as UID/GID 65532.

```sh
sudo install -d -m 700 -o 65532 -g 65532 \
  "state/$RELAY_ROLE" "state/$RELAY_ROLE/tls"
sudo install -m 600 -o 65532 -g 65532 \
  ~/relay-config.json "state/$RELAY_ROLE/config.json"

for f in fullchain.pem privkey.pem; do
  sudo install -m 600 -o 65532 -g 65532 \
    "/etc/letsencrypt/live/$DOMAIN/$f" "state/$RELAY_ROLE/tls/$f"
done

docker compose -p "relay-$RELAY_ROLE" run --rm xray run -test -config config.json
docker compose -p "relay-$RELAY_ROLE" up -d
docker compose -p "relay-$RELAY_ROLE" ps
```

Remove the temporary transferred config after installation. Keep keys and
`state/` out of Git. After certificate renewal, repeat the certificate
installation, validate the config and restart Xray.

Restrict the exit listener to the entry host's public IP with a provider
firewall or Docker-aware firewall rules. Do not rely on UFW alone for
[Docker-published ports](https://docs.docker.com/engine/network/packet-filtering-firewalls/).
Keep the role and public-port environment variables set for subsequent
Compose commands.

## Profiles

Import the generated URI into the [Android client](android/README.md) or a
compatible client such as [v2rayNG](https://github.com/2dust/v2rayNG/releases)
(Android) or [v2rayN](https://github.com/2dust/v2rayN/releases) (Windows/Linux).
Check support for the selected transport and system-wide routing. Router
installation depends on the firmware and supported client core.

To switch transports, run `python3 manage.py set-transport tcp` (or `xhttp`).
To revoke a device, run `python3 manage.py revoke device-1`.
Then run `python3 manage.py render`.

Apply the changed entry configuration, validate it and restart Xray.
Re-export remaining profiles after a transport change. Revocation is effective
after the updated config is applied.

## Tests

```sh
python3 -m unittest discover -s tests -v
XRAY_BIN=/path/to/xray python3 -m unittest discover -s tests -v
```

Use the Xray version pinned in `compose.yaml` for integration tests.
Without `XRAY_BIN`, the live-core tests are skipped. CI also validates and
starts both container configurations. Test deployed hosts separately:
confirm the expected public exit IP, DNS and IPv6 routing. In a test window,
stop the exit with `docker compose -p relay-exit stop xray`; restore it with
`docker compose -p relay-exit up -d`. Run the client checks before rollout.
