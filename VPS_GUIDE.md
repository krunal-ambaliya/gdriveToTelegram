# Native VPS Deployment Guide

Drive2Telegram runs natively on Linux VPS environments without requiring Redis, PostgreSQL, MongoDB, or an external queue server. SQLite WAL mode handles single-instance queue persistence cleanly.

## 1. Install on VPS

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
```

## 2. Authenticate Headlessly

Google OAuth uses standard loopback redirect without deprecated OOB flows:

```bash
# On your local machine, forward the port:
ssh -L 8080:127.0.0.1:8080 user@your-vps

# On the VPS:
d2t login google --headless
d2t login telegram --method phone
d2t destinations select --create-channel "Drive2Telegram Backup"
```

Note: On headless servers without an OS keyring, credentials are stored in protected files under `data/credentials/` with owner-only (`0600`) permissions.

## 3. Run Unattended with systemd

Create `/etc/systemd/system/drive2telegram.service`:

```ini
[Unit]
Description=Drive2Telegram Transfer Worker
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=d2t
WorkingDirectory=/opt/drive2telegram
ExecStart=/opt/drive2telegram/.venv/bin/d2t worker
Restart=on-failure
RestartSec=30
KillSignal=SIGTERM
TimeoutStopSec=60

[Install]
WantedBy=multi-user.target
```

Enable and monitor:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now drive2telegram
sudo journalctl -u drive2telegram -f
```

Only one active `d2t worker` scheduler can own a transfer queue at a time (enforced via SQLite lock).
