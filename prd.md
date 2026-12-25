# MASTER PRODUCT REQUIREMENTS DOCUMENT

# Drive2Telegram — High-Speed Google Drive to Telegram Transfer Engine

## 1. Project overview

Develop a complete, production-ready, standalone Python CLI application named **Drive2Telegram**.

The application must transfer files and folders from Google Drive to Telegram using the fastest sustainable download and upload mechanisms available through supported APIs.

The application must allow users to free up Google Drive storage by securely transferring files to Telegram and optionally deleting the original files after successful verification.

The entire application must operate through an interactive command-line interface.

Do not build a web interface, desktop GUI, REST API server or unnecessary frontend.

### Primary objectives

- Maximum sustainable download speed.
- Maximum sustainable upload speed.
- Concurrent file transfers.
- Automatic rate-limit management.
- Automatic network failure recovery.
- Persistent transfer queues.
- Resume interrupted transfers.
- Minimal temporary storage consumption.
- Complete Google Drive authentication.
- Complete Telegram authentication.
- Multiple account management.
- Professional and interactive terminal interface.
- Safe source file deletion.
- File integrity verification.
- No unhandled exceptions during normal operation.
- No raw Python tracebacks in normal CLI mode.
- Cross-platform compatibility.
- Support for unattended VPS operation.

The application must be fully functional, not a demonstration, prototype or partially implemented project.

---

## 2. Mandatory technology stack

| Component | Technology |
|---|---|
| Programming language | Python 3.12+ |
| Asynchronous processing | asyncio |
| Telegram integration | Telethon MTProto |
| Google Drive integration | Google Drive API v3 |
| Google authentication | google-auth, google-auth-oauthlib |
| HTTP client | aiohttp |
| CLI framework | Typer |
| Terminal interface | Rich |
| Interactive menus | Questionary |
| Database | SQLite |
| Async database | aiosqlite |
| Data validation | Pydantic |
| Configuration | TOML |
| Secure credential storage | Keyring where available |
| File operations | aiofiles |
| Retry management | Tenacity and custom retry policies |
| System monitoring | psutil |
| Testing | pytest, pytest-asyncio |
| Packaging | pyproject.toml |
| Deployment | Native Python |

Use stable, maintained and mutually compatible dependency versions.

Pin tested dependency versions.

Do not blindly install the latest versions without checking compatibility.

Do not use the standard Telegram Bot HTTP API as the primary upload mechanism. Use an authenticated Telegram user account through MTProto to support larger files and better control over transfers.

---

## 3. System architecture

Implement the following transfer pipeline:

```text
Google Drive API
       |
       v
File Discovery and Scanner
       |
       v
Persistent Transfer Queue
       |
       v
Download Scheduler
       |
       v
Temporary File Storage
       |
       v
Telegram Upload Scheduler
       |
       v
Transfer Verification
       |
       v
Telegram Message Mapping
       |
       v
Optional Google Drive Cleanup
```

The download and upload systems must operate independently and concurrently.

While one file is uploading, other files should be downloading.

The system must use bounded queues and backpressure to prevent excessive RAM usage, disk consumption and uncontrolled concurrency.

Do not load entire large files into memory.

---

## 4. First-time setup wizard

When the application is launched for the first time, automatically start an interactive configuration wizard.

```text
==================================================
                 DRIVE2TELEGRAM
          High-Speed Transfer Engine
==================================================

Welcome! Initial setup is required.

[1/5] Configure Google Drive
[2/5] Configure Telegram
[3/5] Select destination
[4/5] Configure transfer engine
[5/5] Run connection diagnostics
```

The wizard must:

1. Detect the operating system.
2. Detect available RAM.
3. Detect available CPU cores.
4. Detect available disk space.
5. Create required directories.
6. Initialize the SQLite database.
7. Configure Google Drive authentication.
8. Configure Telegram authentication.
9. Select a Telegram destination.
10. Configure recommended transfer settings.
11. Test all connections.
12. Save configuration securely.

If any setup step fails, display a meaningful explanation and allow the user to retry, go back or exit safely.

Never force the user to restart the entire setup process.

---

## 5. Google Drive authentication

Implement Google OAuth 2.0 authentication.

### Supported authentication methods

- Desktop browser OAuth login.
- Headless VPS authentication using a supported OAuth redirect workflow, such as SSH port forwarding.
- Existing OAuth credential import.
- Multiple Google account profiles.

### Authentication workflow

```text
Google Drive Authentication

1. Login with Google
2. Import OAuth credentials
3. Select existing account
4. Manage saved accounts
5. Back
```

If OAuth client credentials are unavailable, provide detailed instructions for:

1. Creating a Google Cloud project.
2. Enabling Google Drive API.
3. Configuring the OAuth consent screen.
4. Creating a Desktop Application OAuth client.
5. Downloading the credentials JSON file.
6. Importing the credentials into the application.

Do not require users to manually modify Python source code.

Automatically open the authorization URL when a browser is available.

For headless environments, provide supported browser-based authentication instructions. Do not rely on deprecated out-of-band OAuth flows.

### Required functionality

- Automatic access-token refresh.
- Refresh-token persistence.
- Expired-token recovery.
- Revoked-token detection.
- Account switching.
- Account removal.
- Authentication status checking.
- Google Drive storage quota information.
- User email and account name display.

Request read-only access by default.

Request broader permissions only when the user explicitly enables Google Drive cleanup functionality.

---

## 6. Telegram authentication

Use Telethon with Telegram MTProto.

### Login menu

```text
Telegram Authentication

1. Login using phone number
2. Login using QR code
3. Import existing Telethon session
4. Select saved account
5. Manage accounts
6. Back
```

### Required login workflow

- Telegram API ID input.
- Telegram API hash input.
- Phone number input with country code.
- Telegram verification code input.
- Two-factor authentication password input.
- QR-code login where supported.
- Session creation and persistence.
- Session validity checking.
- Automatic reconnection.
- Expired-session recovery.

Provide instructions for obtaining Telegram API credentials from:

https://my.telegram.org

Never display passwords, authentication codes, session strings or API hashes in logs.

Mask sensitive terminal inputs.

### Account management

Support multiple saved Telegram accounts for legitimate account selection and independent transfer profiles.

Do not automatically rotate accounts to circumvent Telegram restrictions or flood-wait requirements.

Display:

- Account name.
- Username.
- Masked phone number.
- Premium status, where available.
- Session status.
- Selected destination.

---

## 7. Main CLI dashboard

After authentication, display a professional interactive terminal dashboard.

```text
========================================================
                  DRIVE2TELEGRAM v1.0
========================================================

 Google Drive : Connected
 Account      : user@example.com
 Storage      : 13.8 GB / 15 GB

 Telegram     : Connected
 Account      : @username
 Destination  : Personal Backup

 Transfer     : Idle
 Queue        : 0 files
 Temp Storage : 0 MB

--------------------------------------------------------

 [1] Browse Google Drive
 [2] Transfer Files and Folders
 [3] Transfer Entire Google Drive
 [4] Transfer from Google Drive Link
 [5] Transfer Queue
 [6] Transfer History
 [7] Resume Interrupted Transfers
 [8] Restore Files from Telegram
 [9] Google Drive Cleanup
 [10] Account Management
 [11] Transfer Settings
 [12] Speed Test and Diagnostics
 [13] View Logs
 [0] Exit

 Select an option:
```

Use Rich for panels, tables, progress bars and status indicators.

Use Questionary for interactive selections.

Support:

- Arrow-key navigation.
- Numeric menu selection.
- Multi-select checkboxes.
- Searchable selections.
- Back navigation.
- Confirmation dialogs.
- Password masking.
- Terminal resizing.
- Plain-text fallback.
- Non-interactive CLI execution.

Invalid input must never terminate the application.

---

## 8. Google Drive file explorer

Build a complete CLI-based Google Drive file explorer.

```text
Google Drive / My Drive / Documents

 ID   Name                   Type       Size
 ------------------------------------------------
 01   Projects               Folder       -
 02   Videos                 Folder       -
 03   Backup.zip             ZIP        2.1 GB
 04   Notes.pdf              PDF        15 MB
 05   Recording.mp4          Video      850 MB

 [Space] Select
 [Enter] Open
 [A]     Select all
 [S]     Search
 [B]     Back
 [T]     Transfer selected
```

### Required functionality

- Browse root directory.
- Browse nested folders.
- Shared with me.
- Accessible shared drives.
- Search by filename.
- Search by extension.
- Filter by file size.
- Filter by modification date.
- Sort by name, size and date.
- Select multiple files.
- Select entire folders.
- Recursive folder scanning.
- Pagination.
- Display total selected file count and size.
- Detect shortcuts and prevent recursive loops.
- Identify files without download permissions.
- Skip inaccessible files with clear explanations.

Support large Google Drive accounts containing thousands of files.

Use API pagination and incremental scanning instead of loading the entire Drive into memory.

---

## 9. Supported transfer modes

### Mode 1: Single file transfer

Select and transfer an individual file.

### Mode 2: Multiple file transfer

Select multiple files from the file explorer.

### Mode 3: Folder transfer

Recursively transfer every eligible file within a selected folder.

### Mode 4: Entire Google Drive transfer

Scan and transfer all eligible files owned by or accessible to the authenticated account.

### Mode 5: Google Drive link transfer

Accept:

```text
https://drive.google.com/file/d/FILE_ID/view
https://drive.google.com/drive/folders/FOLDER_ID
https://drive.google.com/open?id=FILE_ID
```

Extract and validate the resource identifier.

Use authenticated API requests.

Support resource keys where required.

Respect file access and download permissions.

### Mode 6: Large-file-only transfer

Allow the user to specify a minimum file size.

Example:

```text
Transfer all files larger than:

1. 100 MB
2. 500 MB
3. 1 GB
4. 2 GB
5. Custom size
```

This mode should be particularly useful for freeing up Google Drive storage quickly.

### Mode 7: Transfer by file type

Support:

- Videos.
- Images.
- Documents.
- ZIP archives.
- Audio files.
- Software files.
- Custom extensions.
- All files.

---

## 10. Telegram destination management

Allow the user to select:

- Saved Messages.
- Private channels.
- Public channels with upload permissions.
- Groups with upload permissions.
- Supergroups.
- Forum topics where supported.

Display available destinations in a searchable list.

Allow the user to create a private backup channel through supported Telegram API operations, subject to account permissions.

Validate destination permissions before starting a transfer.

Save destination profiles.

Support a default destination and per-job destination overrides.

### Recommended default

A private Telegram channel dedicated to Google Drive backups.

---

## 11. High-speed transfer engine

This is the most important component of the application.

Prioritize maximum sustainable network throughput without sacrificing reliability or violating API restrictions.

### 11.1 Asynchronous processing

Use asyncio to manage:

- Concurrent downloads.
- Concurrent uploads.
- Queue scheduling.
- Network requests.
- Progress updates.
- Database updates.
- Retry scheduling.
- Rate-limit coordination.

Avoid blocking the event loop.

Use dedicated threads only for operations that cannot be performed asynchronously.

### 11.2 Download optimization

Implement:

- Persistent HTTP sessions.
- HTTP connection pooling.
- HTTP keep-alive.
- Streaming downloads.
- Configurable download chunks.
- HTTP Range requests where supported.
- Resumable downloads.
- Parallel range downloads where supported and beneficial.
- Automatic chunk-size adjustment.
- File preallocation where appropriate.
- Download integrity checks.
- Retry only failed ranges where possible.

Before enabling segmented downloading, validate that the remote resource supports byte-range requests.

If range downloading is unsupported, automatically fall back to standard streaming.

Never repeatedly restart an entire large download because of a single failed chunk when partial recovery is possible.

### 11.3 Telegram upload optimization

Implement:

- MTProto file uploads.
- Persistent authenticated Telegram connections.
- Reusable upload workers.
- Concurrent file uploads.
- Supported parallel upload-part processing.
- Protocol-compliant upload part sizes.
- Data-center-aware connection handling.
- Upload progress callbacks.
- Automatic reconnection.
- Bounded in-flight upload parts.

Do not assume that standard Telethon uploads automatically provide maximum parallel throughput.

Create an isolated optimized uploader module using supported MTProto operations.

Provide a reliable standard Telethon uploader as a fallback.

The optimized uploader must be thoroughly tested before being enabled by default.

### 11.4 Pipeline processing

Downloads and uploads must overlap.

```text
Download Worker 1 ---> File A ---> Upload Worker 1
Download Worker 2 ---> File B ---> Upload Worker 2
Download Worker 3 ---> File C ---> Waiting Queue
Download Worker 4 ---> File D ---> Waiting Queue
```

Use a bounded temporary-storage queue.

When temporary storage reaches its configured limit, pause new downloads while allowing uploads to continue.

Automatically resume downloads when storage becomes available.

### 11.5 Optional experimental streaming mode

Provide an experimental low-disk mode that attempts to transfer data from Google Drive to Telegram using bounded buffers and upload parts.

Enable this mode only if:

- File size is known.
- Required protocol operations are supported.
- Retry behavior is reliable.
- Integrity can be verified.
- Failed parts can be retrieved again.

Fall back to temporary-file-based transfers when these conditions are not met.

Do not make experimental streaming the default.

---

## 12. Adaptive concurrency controller

Implement an intelligent concurrency controller that adjusts transfer settings based on actual performance.

Monitor:

- Download throughput.
- Upload throughput.
- Network latency.
- Request failures.
- Rate-limit responses.
- CPU usage.
- RAM usage.
- Available disk space.
- Queue backlog.
- Connection stability.

Start with conservative settings.

Increase concurrency gradually when the network and APIs remain stable.

Reduce concurrency when:

- Rate-limit responses occur.
- Throughput decreases.
- Network errors increase.
- Disk space becomes insufficient.
- Memory usage becomes excessive.
- Telegram requests require waiting.

### Initial transfer profiles

| Setting | Eco | Balanced | Turbo |
|---|---:|---:|---:|
| Download workers | 1 | 3 | 6 |
| Upload workers | 1 | 2 | 3 |
| Download segments per file | 1 | 2 | 4 |
| Upload parts in flight | 1 | 4 | 8 |
| Adaptive concurrency | Yes | Yes | Yes |

These are initial tuning values, not guaranteed optimal settings.

Provide a custom profile.

Never use unlimited workers.

Never increase concurrency beyond applicable API or protocol restrictions.

---

## 13. Rate-limit management

The application must handle rate limits automatically.

It must not promise to eliminate or bypass service-enforced limits.

### Google Drive rate-limit handling

Detect:

- HTTP 429.
- HTTP 403 rateLimitExceeded.
- HTTP 403 userRateLimitExceeded.
- HTTP 403 downloadQuotaExceeded.
- HTTP 500.
- HTTP 502.
- HTTP 503.
- HTTP 504.

Implement:

- Exponential backoff.
- Randomized jitter.
- Retry-After header handling.
- Shared request-rate coordination.
- Temporary worker reduction.
- Adaptive request scheduling.
- Circuit breaker for repeated service failures.

Differentiate permanent permission errors from temporary quota errors.

Do not repeatedly retry files whose access is denied.

### Telegram rate-limit handling

Detect and handle:

- FloodWaitError.
- SlowModeWaitError.
- PeerFloodError.
- File-reference expiration.
- Data-center migration.
- RPC failures.
- Temporary server errors.
- Connection timeouts.
- Session authorization errors.

For FloodWaitError, respect the server-provided wait duration.

Persist long cooldowns in the database.

Display a countdown:

```text
Telegram rate limit detected.

Required wait : 128 seconds
Remaining     : 96 seconds
Action        : Uploads temporarily paused
Downloads     : Continuing within storage limits

Transfer will resume automatically.
```

Do not use proxy rotation, account rotation or other mechanisms to evade restrictions.

For account-level restrictions, stop affected operations and explain the required user action.

---

## 14. Large file handling

Telegram imposes per-file upload limits that depend on account capabilities and current service rules.

Typical supported limits are approximately:

- Standard account: 2 GB per file.
- Premium account: 4 GB per file.

Determine applicable capabilities where possible.

Keep limits configurable rather than permanently hardcoding assumptions.

### Oversized file options

```text
File exceeds Telegram upload limit.

File: Full_Backup.zip
Size: 12.6 GB

1. Split automatically
2. Configure custom part size
3. Skip file
4. Cancel transfer
```

Implement lossless binary splitting.

Example:

```text
Full_Backup.zip.part001
Full_Backup.zip.part002
Full_Backup.zip.part003
Full_Backup.zip.manifest.json
```

Use a safety margin below the applicable Telegram limit.

The manifest must include:

- Original filename.
- Original size.
- Original SHA-256 checksum.
- Number of parts.
- Individual part sizes.
- Individual part checksums.
- Telegram message IDs.
- Destination identifier.
- Reconstruction order.

Provide a built-in reconstruction command.

Do not recompress already compressed files unnecessarily.

Delete temporary parts only after successful verification.

---

## 15. Google Workspace file handling

Google Docs, Sheets and Slides are not ordinary binary files.

Support exporting them into standard formats.

| Google file type | Default export |
|---|---|
| Google Docs | DOCX |
| Google Sheets | XLSX |
| Google Slides | PPTX |
| Google Drawings | PDF or PNG |

Allow configurable export formats.

Handle Google Drive export-size restrictions.

Warn users that exporting Google Workspace files may not preserve:

- Version history.
- Comments.
- Sharing permissions.
- Some formatting.
- Google-specific functionality.

Do not automatically delete original Google Workspace documents by default.

---

## 16. Folder structure preservation

Telegram does not provide a traditional nested filesystem.

Preserve the original Google Drive folder structure through metadata.

For each uploaded file, optionally include a caption:

```text
File: Lecture_01.pdf

Original path:
My Drive/College/Semester 5/Java/

Size: 15.2 MB
Backup ID: D2T-000012
```

Maintain a local backup manifest containing:

- Google Drive file ID.
- Original filename.
- Original relative path.
- MIME type.
- File size.
- Source modification timestamp.
- File checksum.
- Telegram channel ID.
- Telegram message ID.
- Upload timestamp.
- Split-file information.
- Verification status.

Upload periodic manifest backups to the destination channel.

The user must be able to reconstruct the original folder structure during restoration.

---

## 17. Real-time transfer dashboard

Create a live Rich terminal dashboard.

Example:

```text
========================================================
                    ACTIVE TRANSFERS
========================================================

 Overall Progress  [████████████░░░░░░░░] 62%

 Total Files       : 125
 Completed         : 78
 Downloading       : 4
 Uploading         : 3
 Pending           : 38
 Failed            : 2

 Total Data        : 28.4 GB
 Transferred       : 17.6 GB

 Download Speed    : 48.2 MB/s
 Upload Speed      : 21.5 MB/s
 Estimated Time    : 8m 42s

 Temporary Storage : 3.2 GB / 10 GB
 RAM Usage         : 245 MB

--------------------------------------------------------

 File             Stage       Progress     Speed
 Movie.mp4        Uploading      72%      12.4 MB/s
 Backup.zip       Downloading    85%      18.2 MB/s
 Photos.zip       Uploading      45%       8.1 MB/s
 Notes.pdf        Verifying     100%           -

--------------------------------------------------------

 [P] Pause   [R] Resume   [C] Cancel
 [S] Settings             [L] Logs
```

Display:

- Individual file progress.
- Overall progress.
- Instantaneous and average speeds.
- Downloaded bytes.
- Uploaded bytes.
- Verified bytes.
- Estimated remaining time.
- Current worker count.
- Active retry count.
- Rate-limit cooldowns.
- Failed files.
- Temporary disk usage.
- CPU and RAM usage.

Use rolling averages to prevent unstable speed and ETA values.

Limit terminal refresh frequency to avoid unnecessary CPU usage.

Displayed example speeds are illustrative, not performance guarantees.

---

## 18. Persistent transfer queue

Use SQLite to persist every transfer job.

The queue must survive:

- Application restarts.
- Computer restarts.
- Network disconnections.
- Unexpected process termination.
- VPS restarts.
- Authentication expiration.

### Transfer states

```text
DISCOVERED
QUEUED
DOWNLOADING
DOWNLOADED
SPLITTING
UPLOAD_QUEUED
UPLOADING
UPLOADED
VERIFYING
VERIFIED
COMPLETED

PAUSED
RETRY_WAIT
RATE_LIMITED
AUTH_REQUIRED
FAILED
CANCELLED
SKIPPED
```

Track cleanup status separately from transfer status.

### Queue operations

- Pause individual file.
- Resume individual file.
- Cancel individual file.
- Retry failed file.
- Change priority.
- Move file to top.
- Pause all.
- Resume all.
- Cancel all.
- Remove completed entries.
- Export queue.

Use transactional database updates to prevent inconsistent transfer states.

Enable SQLite WAL mode and appropriate busy-timeout handling.

---

## 19. Resume and crash recovery

On every startup:

1. Inspect unfinished transfer jobs.
2. Check temporary files.
3. Validate saved download offsets.
4. Check source modification information.
5. Inspect saved Telegram message mappings.
6. Reconcile ambiguous upload outcomes.
7. Restore pending cooldowns.
8. Rebuild the transfer queue.

Display:

```text
Interrupted transfer detected.

Previous job : Backup_2026
Completed    : 42 / 100 files
Remaining    : 58 files
Recovered    : 8.4 GB

1. Resume transfer
2. Inspect previous job
3. Start a new transfer
4. Cancel previous job
```

### Download recovery

Resume from the last valid byte or completed range when supported.

If the source file changed, invalidate the outdated partial download.

### Upload recovery

Reuse previously uploaded parts only when Telegram still accepts the upload state.

Telegram temporary upload parts may expire.

If upload continuation is unavailable, restart only the affected file upload using the existing local download.

Do not download the file again unnecessarily.

---

## 20. Duplicate detection

Prevent unnecessary repeated uploads.

Use:

- Google Drive file ID.
- Source modification timestamp.
- Source file size.
- Available Google Drive checksums.
- Locally calculated SHA-256.
- Destination identifier.
- Existing Telegram message mapping.

Provide duplicate policies:

```text
1. Skip verified duplicates
2. Upload changed files only
3. Replace previous backup
4. Keep both versions
5. Always upload
```

Default to skipping verified duplicates.

Use persistent operation identifiers and supported MTProto idempotency mechanisms to reduce duplicate messages after ambiguous network failures.

Never assume an upload failed solely because the client did not receive a response.

---

## 21. File integrity verification

A transfer must not be considered complete merely because an upload request returned successfully.

Implement verification levels.

### Level 1: Standard verification

- Confirm successful source download.
- Verify source size.
- Compare Google Drive checksum when available.
- Calculate local SHA-256.
- Confirm Telegram message creation.
- Confirm uploaded document size.
- Save Telegram message mapping.

### Level 2: Full verification

- Download the uploaded Telegram document.
- Calculate SHA-256.
- Compare with the original downloaded file.
- Verify every part of split files.
- Verify reconstructed checksum where applicable.

### Level 3: Restore verification

- Perform a complete restoration.
- Reconstruct split files.
- Restore original filenames and paths.
- Verify final checksums.

Use standard verification for copy-only transfers.

Require full verification before automated source cleanup.

Clearly explain that full verification consumes additional bandwidth.

Never mark an unverified file as safe to delete.

---

## 22. Google Drive storage cleanup

This is a critical data-safety component.

The primary purpose of this application is to free up Google Drive storage.

Provide three cleanup modes.

### Mode A: Copy only

Transfer files to Telegram without deleting Google Drive originals.

This must be the default.

### Mode B: Move to trash

Move successfully transferred and fully verified files to Google Drive trash after user confirmation.

Explain that files in trash may continue consuming storage until permanently deleted.

### Mode C: Permanent deletion

Allow permanent deletion only after:

- Full transfer verification.
- Source modification revalidation.
- Destination message existence verification.
- Manifest persistence.
- Confirmation of file ownership and permissions.
- Explicit user confirmation.

Display:

```text
Cleanup Summary

Verified files       : 125
Eligible files       : 120
Potential space freed: 12.8 GB
Skipped files        : 5

WARNING:
Permanent deletion cannot be undone.

Telegram is not a guaranteed archival storage service.
Keep another backup of important files.

Type DELETE 120 FILES to continue:
```

Never permanently delete files silently.

Never delete:

- Failed transfers.
- Partially uploaded files.
- Unverified files.
- Files modified after backup.
- Files without a valid destination mapping.
- Shared files without appropriate authorization.
- Google Workspace originals without specific confirmation.

Do not delete entire folders recursively without verifying every affected file.

Show actual Google Drive storage usage before and after cleanup.

Distinguish estimated reclaimed storage from confirmed reclaimed storage.

---

## 23. Restore files from Telegram

Implement a complete reverse-transfer system.

Allow the user to:

- Browse backup history.
- Search backed-up filenames.
- Select files to restore.
- Restore entire folders.
- Restore an entire backup job.
- Download split files.
- Reconstruct original files.
- Verify restored checksums.
- Restore to a local directory.
- Optionally restore to Google Drive.

Support restoration using an exported manifest even if the original local database is lost.

Prevent path traversal and unsafe filenames during restoration.

Handle Windows-reserved filenames and path-length limitations.

Never overwrite existing local files without a configured conflict policy.

---

## 24. Global error handling

The application must not expose unhandled Python exceptions during normal usage.

Implement centralized exception handling and structured error classification.

### Error categories

| Code | Category |
|---|---|
| D2T-1000 | Configuration error |
| D2T-2000 | Google authentication error |
| D2T-2100 | Google Drive API error |
| D2T-3000 | Telegram authentication error |
| D2T-3100 | Telegram upload error |
| D2T-3200 | Telegram rate limit |
| D2T-4000 | Network error |
| D2T-5000 | Disk or filesystem error |
| D2T-6000 | Database error |
| D2T-7000 | File integrity error |
| D2T-8000 | Cleanup error |
| D2T-9000 | Unexpected internal error |

### Error display format

```text
--------------------------------------------------------
ERROR: D2T-4001
--------------------------------------------------------

Problem:
Internet connection was interrupted.

Affected file:
Backup.zip

Transfer progress:
1.8 GB / 3.2 GB

Action taken:
Partial download saved successfully.

Recovery:
Automatic retry in 15 seconds.

Your original Google Drive file has not been modified.
--------------------------------------------------------
```

Every error must explain:

- What happened.
- Why it happened, if known.
- Which operation was affected.
- Whether the error is temporary or permanent.
- Whether data is safe.
- What recovery action was taken.
- Whether user intervention is required.

### Handle all common failures

- No internet connection.
- DNS failure.
- SSL/TLS failure.
- Connection timeout.
- Invalid credentials.
- Incorrect OTP.
- Incorrect 2FA password.
- Expired OAuth token.
- Revoked OAuth token.
- Invalid Google Drive link.
- Missing file.
- Permission denied.
- Telegram destination unavailable.
- Telegram upload restriction.
- Disk full.
- File locked.
- Invalid filename.
- Database locked.
- Database corruption.
- Invalid configuration.
- Unsupported terminal.
- Keyboard interruption.
- Unexpected worker failure.

Use bounded retries for temporary failures.

Do not infinitely retry permanent errors.

When an unrecoverable error occurs, save the current state and return to the main menu or exit safely with a meaningful exit code.

---

## 25. Graceful shutdown

Handle:

- Ctrl+C.
- SIGINT.
- SIGTERM.
- Terminal closure where detectable.
- VPS shutdown signals.

On interruption:

```text
Shutdown requested.

Pausing active transfers...
Saving download checkpoints...
Saving transfer queue...
Closing Telegram connections...
Closing database...

Progress saved successfully.

Run the application again to resume.
```

Allow a second Ctrl+C to request a faster shutdown.

Do not mark incomplete files as completed.

Ensure database commits and temporary-file consistency.

---

## 26. Logging system

Implement structured logging with automatic rotation.

Directory structure:

```text
logs/
    application.log
    transfer.log
    errors.log
    authentication.log
    debug.log
```

Log levels:

- DEBUG
- INFO
- WARNING
- ERROR
- CRITICAL

Normal CLI mode must not show raw tracebacks.

Detailed tracebacks must be available in debug logs.

Provide:

```bash
d2t logs
d2t logs --errors
d2t logs --follow
d2t --debug
```

Automatically redact:

- Access tokens.
- Refresh tokens.
- API hashes.
- Session strings.
- Authentication codes.
- Passwords.
- Authorization headers.

Allow exporting sanitized diagnostic reports.

---

## 27. CLI command support

The application must support both interactive and non-interactive execution.

```bash
d2t
d2t setup
d2t doctor
d2t status
d2t login google
d2t login telegram
d2t accounts list
d2t accounts remove
d2t drive browse
d2t drive search "backup"
d2t drive storage
d2t destinations list
d2t destinations select
```

### Transfer commands

```bash
d2t transfer --file FILE_ID

d2t transfer --folder FOLDER_ID

d2t transfer --link "GOOGLE_DRIVE_URL"

d2t transfer --all

d2t transfer --min-size 500MB

d2t transfer --extension mp4

d2t transfer --profile turbo

d2t transfer --dry-run
```

### Queue commands

```bash
d2t queue list
d2t queue pause
d2t queue resume
d2t queue retry-failed
d2t queue cancel
```

### Backup commands

```bash
d2t history
d2t verify --job JOB_ID
d2t restore --job JOB_ID
d2t manifest export
d2t manifest import
d2t cleanup --job JOB_ID
```

### Diagnostics commands

```bash
d2t speedtest
d2t doctor
d2t config show
d2t config edit
d2t logs --errors
```

Support `--help` for every command.

Provide clear command examples.

Do not require interactive input when running in explicitly configured non-interactive mode.

If required information is missing, exit with a readable explanation.

---

## 28. Configuration system

Use a TOML configuration file.

Example:

```toml
[application]
name = "Drive2Telegram"
log_level = "INFO"
auto_resume = true

[transfer]
profile = "balanced"
adaptive_concurrency = true
download_workers = 3
upload_workers = 2
download_segments = 2
upload_parts_in_flight = 4
download_chunk_mb = 8
max_temp_storage_gb = 10
max_memory_buffer_mb = 128

[network]
connect_timeout_seconds = 30
read_timeout_seconds = 120
max_retries = 8
initial_retry_delay = 2
max_retry_delay = 300

[telegram]
upload_as_document = true
preserve_filename = true
auto_split_large_files = true
standard_upload_fallback = true

[verification]
default_mode = "standard"
cleanup_requires_full_verification = true

[cleanup]
enabled = false
default_mode = "copy_only"
require_confirmation = true

[interface]
refresh_rate = 4
show_live_dashboard = true

[storage]
temp_directory = "./data/temp"
database_path = "./data/transfer.db"
```

Validate all configuration values.

Recover safely from invalid configuration files.

Offer to restore default settings.

Never store sensitive credentials directly inside the ordinary TOML configuration file.

---

## 29. Database design

Create the following SQLite tables.

### accounts

Store account profile metadata and secure credential references.

### destinations

Store Telegram destination identifiers and configuration.

### transfer_jobs

Store:

- Job ID.
- Job name.
- Source account.
- Destination account.
- Destination ID.
- Transfer mode.
- Total files.
- Total bytes.
- Job status.
- Created timestamp.
- Updated timestamp.

### transfer_files

Store:

- File ID.
- Job ID.
- Google Drive file ID.
- Original filename.
- Original path.
- MIME type.
- File size.
- Source checksum.
- Local checksum.
- Source modification timestamp.
- Downloaded bytes.
- Uploaded bytes.
- Transfer status.
- Verification status.
- Retry count.
- Last error.
- Temporary file path.

### transfer_parts

Store split-file and resumable transfer information.

### telegram_messages

Store destination and Telegram message mappings.

### retry_queue

Store retry scheduling and cooldown information.

### transfer_history

Store completed transfer statistics.

### cleanup_history

Store source deletion operations and their results.

### settings

Store application preferences.

### schema_version

Track database migrations.

Implement indexes, foreign keys, uniqueness constraints and migration support.

---

## 30. Recommended project structure

```text
drive2telegram/
│
├── pyproject.toml
├── requirements.txt
├── README.md
├── LICENSE
├── .gitignore
├── .env.example
├── config.example.toml
│
├── src/
│   └── drive2telegram/
│       ├── __init__.py
│       ├── __main__.py
│       ├── app.py
│       ├── cli.py
│       │
│       ├── auth/
│       │   ├── google_auth.py
│       │   ├── telegram_auth.py
│       │   ├── credential_store.py
│       │   └── account_manager.py
│       │
│       ├── google_drive/
│       │   ├── client.py
│       │   ├── explorer.py
│       │   ├── scanner.py
│       │   ├── downloader.py
│       │   ├── exporter.py
│       │   └── cleanup.py
│       │
│       ├── telegram/
│       │   ├── client.py
│       │   ├── destinations.py
│       │   ├── uploader.py
│       │   ├── fast_uploader.py
│       │   └── downloader.py
│       │
│       ├── engine/
│       │   ├── scheduler.py
│       │   ├── pipeline.py
│       │   ├── download_worker.py
│       │   ├── upload_worker.py
│       │   ├── concurrency.py
│       │   ├── rate_limiter.py
│       │   ├── retry_manager.py
│       │   ├── recovery.py
│       │   └── state_machine.py
│       │
│       ├── storage/
│       │   ├── database.py
│       │   ├── repositories.py
│       │   ├── migrations.py
│       │   └── temp_manager.py
│       │
│       ├── backup/
│       │   ├── manifest.py
│       │   ├── verifier.py
│       │   ├── splitter.py
│       │   ├── merger.py
│       │   ├── duplicate_checker.py
│       │   └── restore.py
│       │
│       ├── ui/
│       │   ├── dashboard.py
│       │   ├── menus.py
│       │   ├── wizard.py
│       │   ├── progress.py
│       │   └── error_display.py
│       │
│       ├── core/
│       │   ├── config.py
│       │   ├── exceptions.py
│       │   ├── logging.py
│       │   ├── signals.py
│       │   └── constants.py
│       │
│       └── utils/
│           ├── checksum.py
│           ├── formatting.py
│           ├── filesystem.py
│           ├── network.py
│           └── diagnostics.py
│
├── tests/
│   ├── unit/
│   ├── integration/
│   └── fixtures/
│
├── scripts/
│   ├── install.ps1
│   ├── install.sh
│   └── start.sh
│
├── data/
│   ├── sessions/
│   ├── credentials/
│   ├── temp/
│   ├── manifests/
│   └── transfer.db
│
└── logs/
```

Maintain clear separation of responsibilities.

Do not put the entire application inside one Python file.

Avoid unnecessary architectural abstractions.

---

## 31. Speed testing and diagnostics

Implement a built-in diagnostics system.

Test:

- Internet connectivity.
- Google Drive API connectivity.
- Telegram connectivity.
- OAuth validity.
- Telegram session validity.
- Destination upload permissions.
- Available disk space.
- Disk read/write performance.
- Database integrity.
- DNS resolution.
- TLS connectivity.
- Installed dependency compatibility.

Provide an optional actual transfer benchmark using a user-approved test file and destination.

Display:

```text
System Diagnostics

Python version        : PASS
Google Drive API      : PASS
Google authentication : PASS
Telegram connection   : PASS
Upload permission     : PASS
SQLite database       : PASS
Temporary storage     : PASS

Measured download     : 42.5 MB/s
Measured upload       : 18.2 MB/s

Recommended profile   : Balanced
```

The benchmark must clean up its temporary files.

Do not delete Telegram benchmark messages without user authorization or an explicitly enabled benchmark cleanup setting.

Use measured results to recommend concurrency settings.

---

## 32. Resource management

The application must work on low-resource computers and VPS environments.

### Target minimum environment

- 1 CPU core.
- 1 GB RAM.
- Python-compatible operating system.
- Internet connection.
- Sufficient temporary disk space for the selected transfer mode.

### Requirements

- Bounded memory buffers.
- No full-file RAM loading.
- Configurable temporary storage limits.
- Automatic disk-space monitoring.
- Worker reduction under memory pressure.
- Automatic temporary-file cleanup.
- File descriptor management.
- Connection reuse.
- No uncontrolled background tasks.

For oversized files, use segmented or split-file processing where feasible to reduce temporary disk requirements.

Never start a download when required storage cannot be safely allocated.

---

## 33. Security requirements

Implement practical security without unnecessary complexity.

- Use official authentication mechanisms.
- Use HTTPS with certificate verification.
- Never disable SSL verification to resolve connection errors.
- Store credentials securely.
- Restrict session-file permissions.
- Protect Telegram session files.
- Mask sensitive CLI inputs.
- Redact sensitive logs.
- Exclude credentials from Git.
- Validate external input.
- Sanitize filenames.
- Prevent directory traversal.
- Confirm destructive operations.
- Apply least-privilege Google OAuth scopes.

For headless systems without a keyring, use protected credential files and clearly document the storage security limitations.

Telegram cloud storage is not end-to-end encrypted by default.

Provide an optional client-side encrypted backup mode using established cryptographic libraries and authenticated encryption.

Never invent custom cryptographic algorithms.

---

## 34. VPS deployment

Configure background operation through an explicit non-interactive worker command.

Ensure only one active scheduler owns a given transfer queue.

Provide a systemd service example for native VPS installations.

Do not require Redis, PostgreSQL, MongoDB or an external queue server.

SQLite must be sufficient for a single-instance deployment.

---

## 35. Installation experience

Provide simple installation instructions.

### Windows

```powershell
git clone <repository-url>
cd drive2telegram

python -m venv .venv

.venv\Scripts\Activate.ps1

python -m pip install -e .

d2t
```

### Linux and macOS

```bash
git clone <repository-url>
cd drive2telegram

python3 -m venv .venv

source .venv/bin/activate

python -m pip install -e .

d2t
```

Provide optional installation scripts.

The scripts must detect missing Python versions, dependency installation failures and unsupported environments.

Display clear recovery instructions.

---

## 36. Testing requirements

Write comprehensive automated tests.

### Authentication tests

- Invalid Google credentials.
- Expired OAuth tokens.
- Revoked refresh tokens.
- Invalid Telegram OTP.
- Incorrect Telegram 2FA.
- Expired Telegram session.

### Transfer tests

- Small file transfer.
- Large file transfer.
- Multiple simultaneous transfers.
- Empty file handling.
- Unicode filenames.
- Duplicate filenames.
- Nested folders.
- Large-file splitting.
- File reconstruction.
- Google Workspace export.
- Unsupported file types.

### Failure recovery tests

- Internet disconnected during download.
- Internet disconnected during upload.
- Google API HTTP 429.
- Google API HTTP 403 quota error.
- Telegram FloodWaitError.
- Telegram server failure.
- Disk full.
- Database locked.
- Process interruption.
- Unexpected worker exception.
- Application restart during transfer.
- Source file changed during transfer.
- Upload response lost after message creation.

### Cleanup safety tests

- Attempt to delete an unverified file.
- Attempt to delete a partially uploaded file.
- Attempt to delete a modified source file.
- Missing Telegram message.
- Failed checksum verification.
- Cancelled deletion confirmation.
- Insufficient deletion permissions.

Use mocks for automated API tests.

Use explicitly configured test accounts for real integration tests.

Never run destructive tests against a user's actual Google Drive files.

---

## 37. Acceptance criteria

The project is considered complete only when:

1. A new user can install and launch the application.
2. Google Drive login works.
3. Telegram login works.
4. Authentication persists across restarts.
5. Google Drive browsing works.
6. Telegram destination selection works.
7. Single-file transfer works.
8. Multi-file transfer works.
9. Recursive folder transfer works.
10. Concurrent downloading and uploading work.
11. Adaptive concurrency works.
12. Rate-limit responses are handled automatically.
13. Network interruptions do not lose queue progress.
14. Interrupted downloads resume where supported.
15. Failed uploads recover without unnecessary redownloading.
16. Large files are split and reconstructed correctly.
17. File integrity verification works.
18. Duplicate detection works.
19. Transfer history persists.
20. Restoration from Telegram works.
21. Verified Google Drive cleanup works.
22. Unsafe deletion attempts are blocked.
23. Ctrl+C saves transfer progress.
24. Normal CLI mode does not display raw tracebacks.
25. All recoverable errors provide actionable messages.
26. Installation instructions are complete.
27. Automated tests pass.
28. No essential functionality is left as a placeholder.
29. Performance measurements are documented using actual test results.

---

## 38. Development phases

Implement the application in the following order.

### Phase 1: Foundation

- Project structure.
- Dependency management.
- Configuration.
- Database.
- Logging.
- Global exception handling.
- CLI navigation.

### Phase 2: Authentication

- Google OAuth.
- Telegram MTProto login.
- Credential persistence.
- Account management.

### Phase 3: File discovery

- Google Drive explorer.
- Search and filtering.
- Recursive scanning.
- Telegram destination selection.

### Phase 4: Reliable transfer engine

- Streaming downloads.
- Standard Telegram uploads.
- Persistent queues.
- Progress dashboard.
- File integrity verification.

### Phase 5: Performance optimization

- Parallel range downloads.
- Optimized MTProto uploader.
- Adaptive concurrency.
- Pipeline processing.
- Rate-limit coordination.
- Benchmarking.

### Phase 6: Recovery and large files

- Resumable downloads.
- Upload recovery.
- Crash recovery.
- File splitting.
- Duplicate detection.

### Phase 7: Backup management

- Manifest generation.
- Folder structure preservation.
- Restore functionality.
- Verified Google Drive cleanup.

### Phase 8: Production readiness

- Automated tests.
- Error simulations.
- VPS deployment.
- Documentation.
- Performance validation.

Do not proceed to aggressive performance optimization until the standard transfer engine is stable.

---

## 39. Mandatory instructions for Antigravity

Act as a senior Python developer, software architect, asynchronous networking engineer and QA engineer.

Before implementation:

1. Analyze this complete PRD.
2. Inspect the current workspace.
3. Create an implementation plan.
4. Verify current Google Drive and Telegram API documentation.
5. Verify dependency compatibility.
6. Identify unsupported or deprecated API operations.
7. Establish testable milestones.

During implementation:

- Generate actual working source files.
- Do not provide only code snippets.
- Do not leave TODO placeholders for required features.
- Do not use fake transfer implementations.
- Do not simulate successful API responses in production code.
- Do not hardcode credentials.
- Do not silently ignore exceptions.
- Do not use empty exception handlers.
- Do not expose raw exceptions in normal CLI mode.
- Do not use unsupported API bypass mechanisms.
- Do not introduce unnecessary dependencies.
- Do not implement unlimited concurrency.
- Do not delete source files before verification.
- Test each completed module.
- Automatically fix identified implementation errors.
- Run linting and automated tests.
- Verify cross-platform behavior where possible.
- Preserve working functionality when making improvements.

If a feature cannot be implemented using supported API capabilities, document the limitation and implement the safest functional fallback.

Never falsely report that a feature works without testing it.

Continue implementation until all achievable acceptance criteria are satisfied.

---

## 40. Final deliverables

Provide:

- Complete Python source code.
- Fully functional interactive CLI.
- Non-interactive CLI commands.
- Google Drive authentication.
- Telegram authentication.
- High-speed asynchronous transfer engine.
- Adaptive concurrency controller.
- Rate-limit management.
- Persistent transfer queue.
- Crash recovery.
- File splitting and reconstruction.
- Backup manifests.
- Restore functionality.
- Verified cleanup system.
- SQLite database migrations.
- Comprehensive error handling.
- Automated tests.
- Windows installation script.
- Linux installation script.
- VPS deployment guide.
- README documentation.
- Troubleshooting guide.
- Actual performance benchmark report.

The final application must prioritize:

**Speed + Reliability + Data Integrity + Recoverability + Ease of Use.**

The user should be able to authenticate, select files, choose a Telegram destination and start transferring without manually editing source code or handling ordinary API errors.

# END OF MASTER PRD