# Drive2Telegram

High-speed, reliable, standalone Python CLI engine for transferring files and folders from **Google Drive** to **Telegram** (MTProto via Telethon).

## Features

- **Interactive CLI & Dashboard**: Rich terminal UI with live transfer progress, Questionary arrow-key menus, and plain-text fallback.
- **Full Non-Interactive CLI**: Scriptable `d2t` subcommands for transfers, queue control, verification, restoration, manifests, cleanup, and diagnostics.
- **Authentication**: Google Drive OAuth 2.0 (desktop browser + headless SSH port forwarding instructions) and Telegram MTProto (phone + OTP + 2FA, QR code, or session import). Credentials are stored in the OS keyring (with protected file fallback) — never in `config.toml`.
- **High-Speed Async Engine**:
  - Persistent `aiohttp` connection pooling and HTTP keep-alive.
  - Parallel HTTP Range downloads (with range probing and automatic streaming fallback).
  - Optimized parallel-part MTProto uploads with standard Telethon fallback.
  - Overlapping download/upload pipeline with bounded temporary storage and backpressure.
  - Adaptive concurrency controller (Eco, Balanced, Turbo, Custom).
- **Rate-Limit & Failure Recovery**: Shared cooldown coordination, exponential backoff + jitter, `Retry-After` & `FloodWaitError` handling, circuit breakers, SQLite WAL persistence, and crash recovery.
- **Large File & Workspace Support**: Lossless binary splitting with SHA-256 manifests and reconstruction; Google Docs/Sheets/Slides/Drawings export to DOCX/XLSX/PPTX/PDF/PNG.
- **Integrity, Restore & Safe Cleanup**: Standard/Full/Restore verification levels, standalone manifest restore, and strictly guarded Google Drive cleanup (copy-only default, trash, or confirmed permanent deletion).

## Installation

### Windows (PowerShell)

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
d2t
```

Or run `.\scripts\install.ps1`.

### Linux and macOS

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
d2t
```

Or run `./scripts/install.sh`.

## Quick Start

```bash
d2t setup                 # Interactive 5-step setup wizard
d2t doctor                # System, DNS/TLS, DB, and disk diagnostics
d2t login google          # Authenticate Google Drive
d2t login telegram        # Authenticate Telegram (phone/qr/import)
d2t destinations select   # Choose or create a private backup channel
d2t transfer --folder ID  # Transfer a folder
d2t transfer --all --min-size 500MB --dry-run
d2t verify --job JOB_ID   # Full SHA-256 verification from Telegram
d2t restore --job JOB_ID --output ./restored
d2t cleanup --job JOB_ID --mode move_to_trash
```

## Security Notice

- Telegram cloud storage is **not** end-to-end encrypted by default.
- Never commit `.env`, `config.toml`, `*.session`, `data/`, or `logs/`.
- Telegram is not a guaranteed archival service; keep another copy of critical files before permanently deleting Google Drive originals.

## Additional Guides

- [Troubleshooting Guide](TROUBLESHOOTING.md)
- [VPS Deployment Guide](VPS_GUIDE.md)
