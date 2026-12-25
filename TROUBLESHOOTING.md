# Troubleshooting Guide

## Common Error Codes

| Code | Meaning | Resolution |
|---|---|---|
| `D2T-1001` / `D2T-1002` | Invalid `config.toml` syntax or value | Run `d2t config show`, fix the file, or reset defaults in Transfer Settings. |
| `D2T-2001`–`D2T-2007` | Google OAuth missing, expired, or revoked | Re-import OAuth JSON if needed and run `d2t login google`. |
| `D2T-2101` | Google Drive rate limit / quota exceeded | Automatic backoff and worker reduction are active; wait or lower profile to `eco`. |
| `D2T-2103` | Permission denied by Google Drive | Verify sharing/ownership permissions; for cleanup re-login with `--cleanup-scope`. |
| `D2T-3000`–`D2T-3008` | Telegram login or session error | Check API ID/Hash from https://my.telegram.org and run `d2t login telegram`. |
| `D2T-3201` / `D2T-3202` | Telegram `FloodWaitError` / slow mode | Automatically paused for the server-mandated cooldown. Do not rotate accounts. |
| `D2T-3203` | Telegram `PeerFloodError` | Stop transfers and check `@SpamBot` in Telegram. |
| `D2T-4001`–`D2T-4003` | Network, DNS, or TLS error | Check internet, system clock, and CA certificates. SSL verification is never disabled. |
| `D2T-5001`–`D2T-5004` | Disk full, locked file, or temp limit exceeded | Free disk space or adjust `max_temp_storage_gb` in `config.toml`. |
| `D2T-6003`–`D2T-6005` | SQLite locked, corrupted, or another scheduler running | Close duplicate `d2t` instances; use an exported manifest if DB needs rebuild. |
| `D2T-7001`–`D2T-7010` | Checksum or size mismatch | File is marked unsafe and never eligible for deletion. Re-transfer and verify. |
| `D2T-8001` | Permanent cleanup confirmation mismatch | Re-run and type the exact `DELETE <N> FILES` phrase. |

## Logs & Diagnostics

- View application logs: `d2t logs`
- View warnings/errors: `d2t logs --errors`
- Follow live logs: `d2t logs --follow`
- Run with full tracebacks: `d2t --debug <command>`
- Detailed logs live in `logs/` (`application.log`, `transfer.log`, `errors.log`, `authentication.log`, `debug.log`) with automatic secret redaction.
