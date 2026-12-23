# Xray relay

Xray configuration generator and Docker Compose deployment.

```sh
python3 manage.py --help
python3 manage.py init --help
python3 -m unittest discover -s tests -v
```

Keep `state/` and TLS keys out of version control. Each instance needs its own trusted TLS certificate. The container runs as UID 65532.

[Android client](android/README.md)
