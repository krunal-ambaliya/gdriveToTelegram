"""Typer CLI entrypoint supporting interactive and non-interactive commands."""

from __future__ import annotations

import asyncio
import os
import sys
import time
from collections.abc import Coroutine
from pathlib import Path
from typing import Any

import typer
from rich.console import Console
from rich.table import Table

from drive2telegram.app import Drive2TelegramApp
from drive2telegram.core.config import DEFAULT_CONFIG_PATH, save_config
from drive2telegram.core.constants import (
    VERSION,
    CleanupMode,
    TransferProfileName,
    TransferState,
)
from drive2telegram.core.logging import get_log_dir
from drive2telegram.google_drive.cleanup import GoogleDriveCleanup
from drive2telegram.google_drive.explorer import GoogleDriveExplorer
from drive2telegram.google_drive.scanner import GoogleDriveScanner, ScanFilter
from drive2telegram.ui.dashboard import render_diagnostics_report
from drive2telegram.ui.error_display import display_error
from drive2telegram.ui.menus import confirm, prompt_password, prompt_text, select_option
from drive2telegram.ui.wizard import run_setup_wizard
from drive2telegram.utils.diagnostics import run_diagnostics
from drive2telegram.utils.formatting import format_bytes, format_speed, parse_size
from drive2telegram.utils.network import parse_google_drive_link

console = Console()

app = typer.Typer(
    name="d2t",
    help="Drive2Telegram — High-speed Google Drive to Telegram transfer engine.",
    no_args_is_help=False,
)
login_app = typer.Typer(help="Authenticate Google Drive or Telegram accounts.")
accounts_app = typer.Typer(help="Manage saved accounts.")
drive_app = typer.Typer(help="Browse and search Google Drive.")
destinations_app = typer.Typer(help="Manage Telegram backup destinations.")
queue_app = typer.Typer(help="Inspect and control the persistent transfer queue.")
manifest_app = typer.Typer(help="Export or restore from standalone backup manifests.")
config_app = typer.Typer(help="Inspect or edit configuration.")

app.add_typer(login_app, name="login")
app.add_typer(accounts_app, name="accounts")
app.add_typer(drive_app, name="drive")
app.add_typer(destinations_app, name="destinations")
app.add_typer(queue_app, name="queue")
app.add_typer(manifest_app, name="manifest")
app.add_typer(config_app, name="config")


class _CLIState:
    debug: bool = False
    config_path: Path = DEFAULT_CONFIG_PATH


_state = _CLIState()


def _run(coro: Coroutine[Any, Any, Any]) -> Any:
    try:
        return asyncio.run(coro)
    except KeyboardInterrupt:
        console.print("\n[yellow]Interrupted. Progress saved.[/yellow]")
        raise typer.Exit(code=130) from None
    except typer.Exit:
        raise
    except Exception as exc:
        display_error(console, exc, debug=_state.debug)
        raise typer.Exit(code=1) from (exc if _state.debug else None)


@app.callback(invoke_without_command=True)
def root(
    ctx: typer.Context,
    debug: bool = typer.Option(False, "--debug", help="Show detailed diagnostic tracebacks."),
    config: Path = typer.Option(
        DEFAULT_CONFIG_PATH, "--config", help="Path to TOML configuration file."
    ),
    version: bool = typer.Option(False, "--version", help="Show version and exit."),
) -> None:
    _state.debug = debug
    _state.config_path = config
    if version:
        console.print(f"Drive2Telegram v{VERSION}")
        raise typer.Exit(0)
    if ctx.invoked_subcommand is None:
        async def _go() -> None:
            async with Drive2TelegramApp(config_path=_state.config_path, debug=_state.debug) as d2t:
                await d2t.run_interactive(console)

        _run(_go())


@app.command()
def setup() -> None:
    """Run the interactive first-time setup wizard."""
    async def _go() -> None:
        async with Drive2TelegramApp(config_path=_state.config_path, debug=_state.debug) as d2t:
            await run_setup_wizard(d2t, console)

    _run(_go())


@app.command()
def doctor() -> None:
    """Run system, connectivity, database, and storage diagnostics."""
    async def _go() -> None:
        async with Drive2TelegramApp(config_path=_state.config_path, debug=_state.debug) as d2t:
            await d2t._diagnostics_menu(console)

    _run(_go())


@app.command()
def speedtest() -> None:
    """Run disk I/O and environment diagnostics and recommend a transfer profile."""
    async def _go() -> None:
        async with Drive2TelegramApp(config_path=_state.config_path, debug=_state.debug) as d2t:
            report = await run_diagnostics(d2t.config, d2t.db)
            render_diagnostics_report(console, report)

    _run(_go())


@app.command()
def status() -> None:
    """Show configured accounts, destination, and queue summary."""
    async def _go() -> None:
        async with Drive2TelegramApp(config_path=_state.config_path, debug=_state.debug) as d2t:
            await d2t._render_status_header(console)

    _run(_go())


@login_app.command("google")
def login_google(
    credentials: Path | None = typer.Option(None, "--credentials", help="OAuth client JSON path."),
    cleanup_scope: bool = typer.Option(False, "--cleanup-scope", help="Request full Drive scope for cleanup."),
    headless: bool = typer.Option(False, "--headless", help="Do not auto-open browser."),
) -> None:
    """Authenticate a Google Drive account using OAuth 2.0."""
    async def _go() -> None:
        async with Drive2TelegramApp(config_path=_state.config_path, debug=_state.debug) as d2t:
            if credentials is not None:
                d2t.google_auth.import_client_secrets(credentials)
            elif not d2t.google_auth.has_client_secrets():
                path_str = await prompt_text(console, "Path to Google OAuth client credentials JSON")
                if not path_str:
                    console.print("[red]Credentials JSON path is required.[/red]")
                    raise typer.Exit(1)
                d2t.google_auth.import_client_secrets(Path(path_str))
            acct = await d2t.google_auth.login_interactive(
                include_cleanup_scope=cleanup_scope,
                open_browser=not headless,
            )
            console.print(f"[green]Connected Google Drive account:[/green] {acct['display_name']}")

    _run(_go())


@login_app.command("telegram")
def login_telegram(
    method: str = typer.Option("phone", "--method", help="Login method: phone, qr, or import."),
    session: str | None = typer.Option(None, "--session", help="Session file path or StringSession."),
) -> None:
    """Authenticate a Telegram account using MTProto (Telethon)."""
    async def _go() -> None:
        async with Drive2TelegramApp(config_path=_state.config_path, debug=_state.debug) as d2t:
            api_id_raw = await prompt_text(console, "Telegram API ID")
            api_hash = await prompt_password(console, "Telegram API Hash")
            if not api_id_raw.isdigit() or not api_hash.strip():
                console.print("[red]Valid numeric API ID and API Hash are required.[/red]")
                raise typer.Exit(1)
            api_id = int(api_id_raw)

            async def _pw() -> str:
                return await prompt_password(console, "Two-factor password (2FA)")

            if method == "qr":
                from drive2telegram.auth.telegram_auth import render_qr_ascii

                acct = await d2t.telegram_auth.login_with_qr(
                    api_id=api_id,
                    api_hash=api_hash,
                    display_qr_callback=lambda url: console.print(render_qr_ascii(url) + f"\n{url}"),
                    password_callback=_pw,
                )
            elif method == "import":
                src = session or await prompt_text(console, "Path to .session file or StringSession")
                acct = await d2t.telegram_auth.import_session(
                    api_id=api_id, api_hash=api_hash, session_source=src
                )
            else:
                phone = await prompt_text(console, "Phone number (with country code)")

                async def _code() -> str:
                    return await prompt_password(console, "Verification code")

                acct = await d2t.telegram_auth.login_with_phone(
                    api_id=api_id,
                    api_hash=api_hash,
                    phone=phone,
                    code_callback=_code,
                    password_callback=_pw,
                )
            console.print(f"[green]Connected Telegram account:[/green] {acct['display_name']}")

    _run(_go())


@accounts_app.command("list")
def accounts_list() -> None:
    """List saved Google Drive and Telegram accounts."""
    async def _go() -> None:
        async with Drive2TelegramApp(config_path=_state.config_path, debug=_state.debug) as d2t:
            table = Table(title="Saved Accounts")
            table.add_column("ID")
            table.add_column("Provider")
            table.add_column("Name")
            table.add_column("Email / Username")
            table.add_column("Active")
            for provider in ("google", "telegram"):
                for a in await d2t.accounts_repo.list_by_provider(provider):
                    table.add_row(
                        a["id"],
                        provider,
                        a["display_name"],
                        a["email_or_username"] or a["masked_phone"],
                        "Yes" if a["is_active"] else "No",
                    )
            console.print(table)

    _run(_go())


@accounts_app.command("remove")
def accounts_remove(account_id: str = typer.Argument(..., help="Account ID to remove.")) -> None:
    """Remove a saved account and its stored credentials."""
    async def _go() -> None:
        async with Drive2TelegramApp(config_path=_state.config_path, debug=_state.debug) as d2t:
            ok = await d2t.accounts.remove_account(account_id)
            if ok:
                console.print(f"[green]Removed account {account_id}.[/green]")
            else:
                console.print(f"[yellow]Account not found: {account_id}[/yellow]")

    _run(_go())


@drive_app.command("browse")
def drive_browse(folder_id: str = typer.Option("root", "--folder", help="Folder ID to list.")) -> None:
    """List contents of a Google Drive folder."""
    async def _go() -> None:
        async with Drive2TelegramApp(config_path=_state.config_path, debug=_state.debug) as d2t:
            explorer = GoogleDriveExplorer(d2t.get_drive_client())
            page = await explorer.list_folder(folder_id)
            table = Table(title=f"Google Drive ({folder_id})")
            table.add_column("ID")
            table.add_column("Name")
            table.add_column("Type")
            table.add_column("Size", justify="right")
            for item in page.items:
                is_dir = explorer.is_folder(item)
                table.add_row(
                    item["id"],
                    item["name"],
                    "Folder" if is_dir else "File",
                    "-" if is_dir else format_bytes(int(item.get("size", 0) or 0)),
                )
            console.print(table)

    _run(_go())


@drive_app.command("search")
def drive_search(query: str = typer.Argument(..., help="Filename search text.")) -> None:
    """Search Google Drive files by name."""
    async def _go() -> None:
        async with Drive2TelegramApp(config_path=_state.config_path, debug=_state.debug) as d2t:
            explorer = GoogleDriveExplorer(d2t.get_drive_client())
            page = await explorer.search(name_contains=query)
            table = Table(title=f"Search: {query}")
            table.add_column("ID")
            table.add_column("Name")
            table.add_column("Size", justify="right")
            for item in page.items:
                table.add_row(item["id"], item["name"], format_bytes(int(item.get("size", 0) or 0)))
            console.print(table)

    _run(_go())


@drive_app.command("storage")
def drive_storage() -> None:
    """Show Google Drive storage quota usage."""
    async def _go() -> None:
        async with Drive2TelegramApp(config_path=_state.config_path, debug=_state.debug) as d2t:
            quota = await d2t.get_drive_client().get_about()
            limit = format_bytes(quota.limit_bytes) if quota.limit_bytes else "Unlimited"
            console.print(f"Account : {quota.user_name} ({quota.user_email})")
            console.print(f"Used    : {format_bytes(quota.usage_bytes)} / {limit}")
            console.print(f"Drive   : {format_bytes(quota.usage_in_drive_bytes)}")
            console.print(f"Trash   : {format_bytes(quota.usage_in_trash_bytes)}")

    _run(_go())


@destinations_app.command("list")
def destinations_list() -> None:
    """List saved and available Telegram destinations."""
    async def _go() -> None:
        async with Drive2TelegramApp(config_path=_state.config_path, debug=_state.debug) as d2t:
            dm = await d2t.get_destination_manager()
            avail = await dm.list_available()
            table = Table(title="Available Telegram Destinations")
            table.add_column("Peer ID")
            table.add_column("Title")
            table.add_column("Type")
            for d in avail:
                table.add_row(str(d.peer_id), d.title, d.destination_type)
            console.print(table)

    _run(_go())


@destinations_app.command("select")
def destinations_select(
    create_channel: str | None = typer.Option(None, "--create-channel", help="Create a new private backup channel."),
) -> None:
    """Select or create the default Telegram backup destination."""
    async def _go() -> None:
        async with Drive2TelegramApp(config_path=_state.config_path, debug=_state.debug) as d2t:
            dm = await d2t.get_destination_manager()
            if create_channel:
                saved = await dm.create_private_backup_channel(title=create_channel, set_default=True)
                console.print(f"[green]Created default destination:[/green] {saved['title']}")
                return
            avail = await dm.list_available()
            chosen = await select_option(
                console,
                "Select default destination",
                [(f"{d.title} ({d.destination_type})", str(i)) for i, d in enumerate(avail)],
            )
            if chosen is not None:
                saved = await dm.save_destination(avail[int(chosen)], set_default=True)
                console.print(f"[green]Default destination set to:[/green] {saved['title']}")

    _run(_go())


@app.command()
def transfer(
    file: str | None = typer.Option(None, "--file", help="Google Drive file ID."),
    folder: str | None = typer.Option(None, "--folder", help="Google Drive folder ID."),
    link: str | None = typer.Option(None, "--link", help="Google Drive file or folder URL."),
    all_files: bool = typer.Option(False, "--all", help="Transfer entire Google Drive."),
    min_size: str | None = typer.Option(None, "--min-size", help="Minimum file size (e.g. 500MB)."),
    extension: str | None = typer.Option(None, "--extension", help="Filter by extension (e.g. mp4)."),
    profile: str | None = typer.Option(None, "--profile", help="Transfer profile: eco, balanced, turbo."),
    dry_run: bool = typer.Option(False, "--dry-run", help="List files without transferring."),
) -> None:
    """Transfer files or folders from Google Drive to Telegram."""
    async def _go() -> None:
        async with Drive2TelegramApp(config_path=_state.config_path, debug=_state.debug) as d2t:
            if profile:
                d2t.config.transfer.apply_profile(TransferProfileName(profile.lower()))
            sfilter = ScanFilter(
                min_size_bytes=parse_size(min_size) if min_size else None,
                extensions={extension} if extension else None,
            )
            scanner = GoogleDriveScanner(d2t.get_drive_client())
            if file:
                items = [await scanner.scan_file(file)]
                mode, name = "single_file", f"File_{file[:8]}"
            elif folder:
                items = [sf async for sf in scanner.scan_folder(folder, scan_filter=sfilter)]
                mode, name = "folder", f"Folder_{folder[:8]}"
            elif link:
                parsed = parse_google_drive_link(link)
                if parsed.is_folder:
                    items = [sf async for sf in scanner.scan_folder(parsed.resource_id, scan_filter=sfilter)]
                else:
                    meta = await d2t.get_drive_client().get_file_metadata(parsed.resource_id, resource_key=parsed.resource_key or "")
                    if GoogleDriveExplorer.is_folder(meta):
                        items = [sf async for sf in scanner.scan_folder(parsed.resource_id, scan_filter=sfilter)]
                    else:
                        items = [await scanner.scan_file(parsed.resource_id, resource_key=parsed.resource_key or "")]
                mode, name = "link", f"Link_{parsed.resource_id[:8]}"
            elif all_files:
                items = [sf async for sf in scanner.scan_entire_drive(scan_filter=sfilter)]
                mode, name = "entire_drive", "Entire_Drive"
            else:
                console.print("[red]Specify one of --file, --folder, --link, or --all.[/red]")
                raise typer.Exit(1)

            await d2t.queue_and_run_transfer(console, items, job_name=name, transfer_mode=mode, dry_run=dry_run)

    _run(_go())


@app.command()
def worker() -> None:
    """Run unfinished queued transfer jobs non-interactively (for unattended VPS/systemd)."""
    async def _go() -> None:
        async with Drive2TelegramApp(config_path=_state.config_path, debug=_state.debug) as d2t:
            unfinished = await d2t.recovery_manager.inspect_unfinished_jobs()
            if not unfinished:
                console.print("No pending jobs to process.")
                return
            for summary in unfinished:
                if d2t.shutdown.is_stopping:
                    break
                jid = summary.job["job_id"]
                await d2t.recovery_manager.reconcile_job(jid)
                await d2t.execute_job(console, jid)

    _run(_go())


@queue_app.command("list")
def queue_list(job: str | None = typer.Option(None, "--job", help="Filter by job ID.")) -> None:
    """List queued transfer files."""
    async def _go() -> None:
        async with Drive2TelegramApp(config_path=_state.config_path, debug=_state.debug) as d2t:
            await d2t._show_queue_menu(console, job)

    _run(_go())


@queue_app.command("pause")
def queue_pause(job: str | None = typer.Option(None, "--job", help="Job ID to pause.")) -> None:
    """Mark queued/active files as PAUSED."""
    async def _go() -> None:
        async with Drive2TelegramApp(config_path=_state.config_path, debug=_state.debug) as d2t:
            rows = await d2t.transfer_repo.list_files(job_id=job, statuses=(TransferState.QUEUED.value,))
            for r in rows:
                await d2t.transfer_repo.update_file(r["file_id"], transfer_status=TransferState.PAUSED)
            console.print(f"Paused {len(rows)} queued file(s).")

    _run(_go())


@queue_app.command("resume")
def queue_resume(job: str | None = typer.Option(None, "--job", help="Job ID to resume.")) -> None:
    """Resume paused or interrupted transfer jobs."""
    async def _go() -> None:
        async with Drive2TelegramApp(config_path=_state.config_path, debug=_state.debug) as d2t:
            if job:
                await d2t.recovery_manager.reconcile_job(job)
                await d2t.execute_job(console, job)
            else:
                await d2t._resume_menu(console)

    _run(_go())


@queue_app.command("retry-failed")
def queue_retry_failed(job: str | None = typer.Option(None, "--job", help="Job ID.")) -> None:
    """Re-queue FAILED files for retry."""
    async def _go() -> None:
        async with Drive2TelegramApp(config_path=_state.config_path, debug=_state.debug) as d2t:
            rows = await d2t.transfer_repo.list_files(job_id=job, statuses=(TransferState.FAILED.value,))
            for r in rows:
                await d2t.transfer_repo.update_file(r["file_id"], transfer_status=TransferState.QUEUED, retry_count=0)
            console.print(f"Re-queued {len(rows)} failed file(s).")

    _run(_go())


@queue_app.command("cancel")
def queue_cancel(job: str | None = typer.Option(None, "--job", help="Job ID to cancel.")) -> None:
    """Cancel queued or paused entries."""
    async def _go() -> None:
        async with Drive2TelegramApp(config_path=_state.config_path, debug=_state.debug) as d2t:
            rows = await d2t.transfer_repo.list_files(
                job_id=job,
                statuses=(TransferState.QUEUED.value, TransferState.PAUSED.value, TransferState.RETRY_WAIT.value),
            )
            for r in rows:
                await d2t.transfer_repo.update_file(r["file_id"], transfer_status=TransferState.CANCELLED)
            if job:
                await d2t.transfer_repo.update_job_status(job, "CANCELLED")
            console.print(f"Cancelled {len(rows)} file(s).")

    _run(_go())


@app.command()
def history(search: str = typer.Option("", "--search", help="Filter by filename or path.")) -> None:
    """Show completed transfer history."""
    async def _go() -> None:
        async with Drive2TelegramApp(config_path=_state.config_path, debug=_state.debug) as d2t:
            rows = await d2t.transfer_repo.list_history(limit=100, query=search)
            table = Table(title="Transfer History")
            table.add_column("Filename")
            table.add_column("Size", justify="right")
            table.add_column("Avg Speed", justify="right")
            table.add_column("Verification")
            table.add_column("Completed")
            for r in rows:
                table.add_row(
                    str(r["filename"])[:42],
                    format_bytes(int(r["file_size"])),
                    format_speed(float(r["average_speed_bps"])),
                    str(r["verification_level"]),
                    str(r["completed_at"]),
                )
            console.print(table)

    _run(_go())


@app.command()
def verify(job: str = typer.Option(..., "--job", help="Job ID to verify in full.")) -> None:
    """Re-download Telegram documents for a job and verify SHA-256 checksums."""
    async def _go() -> None:
        async with Drive2TelegramApp(config_path=_state.config_path, debug=_state.debug) as d2t:
            passed, failed = await d2t.verify_job_full(console, job)
            console.print(f"Full verification complete: {passed} passed, {failed} failed.")

    _run(_go())


@app.command()
def restore(
    job: str = typer.Option(..., "--job", help="Job ID to restore."),
    output: Path = typer.Option(Path("./restored"), "--output", help="Local destination directory."),
) -> None:
    """Restore files from Telegram for a transfer job."""
    async def _go() -> None:
        async with Drive2TelegramApp(config_path=_state.config_path, debug=_state.debug) as d2t:
            from drive2telegram.backup.restore import RestoreManager
            from drive2telegram.telegram.downloader import TelegramDownloader

            tg = await d2t.get_telegram_client()
            mgr = RestoreManager(TelegramDownloader(tg), d2t.manifest_manager)
            report = await mgr.restore_from_job(
                job,
                output,
                temp_dir=Path(d2t.config.storage.temp_directory) / "restore",
            )
            console.print(
                f"Restored {report.restored_count}, skipped {report.skipped_count}, failed {report.failed_count}."
            )

    _run(_go())


@manifest_app.command("export")
def manifest_export(
    job: str = typer.Option(..., "--job", help="Job ID to export."),
    output: Path | None = typer.Option(None, "--output", help="Destination manifest JSON path."),
) -> None:
    """Export a backup manifest JSON for a job."""
    async def _go() -> None:
        async with Drive2TelegramApp(config_path=_state.config_path, debug=_state.debug) as d2t:
            path = await d2t.export_manifest(job, output)
            console.print(f"[green]Manifest exported:[/green] {path}")

    _run(_go())


@manifest_app.command("import")
def manifest_import(
    file: Path = typer.Argument(..., help="Manifest JSON path."),
    output: Path = typer.Option(Path("./restored"), "--output", help="Target directory."),
) -> None:
    """Restore backed-up files directly from an exported manifest JSON."""
    async def _go() -> None:
        async with Drive2TelegramApp(config_path=_state.config_path, debug=_state.debug) as d2t:
            report = await d2t.import_manifest(file, output)
            console.print(
                f"Restored {report.restored_count}, skipped {report.skipped_count}, failed {report.failed_count}."
            )

    _run(_go())


@app.command()
def cleanup(
    job: str = typer.Option(..., "--job", help="Job ID to clean up in Google Drive."),
    mode: str = typer.Option("move_to_trash", "--mode", help="move_to_trash or permanent_delete."),
    confirm_phrase: str = typer.Option("", "--confirm", help="Exact phrase for permanent deletion."),
) -> None:
    """Safely trash or permanently delete fully verified Google Drive files."""
    async def _go() -> None:
        async with Drive2TelegramApp(config_path=_state.config_path, debug=_state.debug) as d2t:
            c_mode = CleanupMode(mode)
            tg = await d2t.get_telegram_client()
            cleaner = GoogleDriveCleanup(
                d2t.get_drive_client(),
                d2t.transfer_repo,
                message_exists_checker=tg.message_exists,
            )
            cands = await cleaner.evaluate_job(
                job,
                require_full_verification=d2t.config.verification.cleanup_requires_full_verification,
            )
            eligible = [c for c in cands if c.eligible]
            console.print(f"Eligible: {len(eligible)} | Skipped: {len(cands) - len(eligible)}")
            if not eligible:
                return
            phrase = confirm_phrase
            if c_mode == CleanupMode.PERMANENT_DELETE and not phrase:
                phrase = await prompt_text(console, f"Type DELETE {len(eligible)} FILES to continue")
            elif c_mode == CleanupMode.MOVE_TO_TRASH and not await confirm(
                console, f"Move {len(eligible)} verified file(s) to trash?", default=False
            ):
                return
            report = await cleaner.execute_cleanup(
                job,
                c_mode,
                confirmation_text=phrase,
                require_full_verification=d2t.config.verification.cleanup_requires_full_verification,
            )
            console.print(
                f"Cleanup done: {report.succeeded_count} succeeded, {report.failed_count} failed, "
                f"estimated {format_bytes(report.estimated_bytes)}, "
                f"confirmed freed {format_bytes(report.confirmed_freed_bytes)}."
            )

    _run(_go())


@config_app.command("show")
def config_show() -> None:
    """Display the active validated configuration."""
    async def _go() -> None:
        async with Drive2TelegramApp(config_path=_state.config_path, debug=_state.debug) as d2t:
            import tomli_w

            console.print(tomli_w.dumps(d2t.config.model_dump(mode="json")))

    _run(_go())


@config_app.command("edit")
def config_edit() -> None:
    """Create config.toml if needed and open it in the default editor."""
    async def _go() -> None:
        async with Drive2TelegramApp(config_path=_state.config_path, debug=_state.debug) as d2t:
            if not d2t.config_path.exists():
                save_config(d2t.config, d2t.config_path)
            editor = os.environ.get("EDITOR") or ("notepad" if sys.platform == "win32" else "nano")
            console.print(f"Open {d2t.config_path} with: {editor} {d2t.config_path}")

    _run(_go())


@app.command()
def logs(
    errors: bool = typer.Option(False, "--errors", help="Show warnings and errors only."),
    follow: bool = typer.Option(False, "--follow", help="Follow log output."),
    lines: int = typer.Option(50, "--lines", help="Number of trailing lines."),
) -> None:
    """View redacted application or error logs."""
    async def _go() -> None:
        async with Drive2TelegramApp(config_path=_state.config_path, debug=_state.debug) as d2t:
            fname = "errors.log" if errors else "application.log"
            path = get_log_dir() / fname
            if not follow:
                d2t._show_logs(console, errors_only=errors, lines=lines)
                return
            if not path.exists():
                console.print(f"Waiting for {path}...")
                return
            with open(path, encoding="utf-8", errors="replace") as handle:
                handle.seek(0, os.SEEK_END)
                while True:
                    line = handle.readline()
                    if line:
                        console.print(line, end="")
                    else:
                        time.sleep(0.5)

    _run(_go())


def main() -> None:
    app()
