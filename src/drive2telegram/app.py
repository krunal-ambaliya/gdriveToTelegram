"""Application facade and interactive CLI workflow orchestration."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from drive2telegram.auth.account_manager import AccountManager
from drive2telegram.auth.credential_store import CredentialStore
from drive2telegram.auth.google_auth import GOOGLE_OAUTH_SETUP_GUIDE, GoogleAuthManager
from drive2telegram.auth.telegram_auth import TELEGRAM_API_SETUP_GUIDE, TelegramAuthManager
from drive2telegram.backup.duplicate_checker import DuplicateChecker
from drive2telegram.backup.manifest import BackupManifest, ManifestManager
from drive2telegram.backup.restore import RestoreManager
from drive2telegram.backup.verifier import IntegrityVerifier
from drive2telegram.core.config import (
    AppConfig,
    backup_and_reset_config,
    load_config,
    save_config,
)
from drive2telegram.core.constants import (
    DEFAULT_CONFIG_PATH,
    CleanupMode,
    DuplicatePolicy,
    TransferProfileName,
    TransferState,
    VerificationLevel,
)
from drive2telegram.core.exceptions import ConfigurationError, D2TError
from drive2telegram.core.logging import export_sanitized_diagnostics, get_log_dir, get_logger, setup_logging
from drive2telegram.core.signals import ShutdownCoordinator
from drive2telegram.engine.pipeline import PipelineControl
from drive2telegram.engine.recovery import RecoveryManager
from drive2telegram.engine.scheduler import TransferScheduler
from drive2telegram.google_drive.cleanup import GoogleDriveCleanup
from drive2telegram.google_drive.client import GoogleDriveClient
from drive2telegram.google_drive.downloader import GoogleDriveDownloader
from drive2telegram.google_drive.explorer import GoogleDriveExplorer
from drive2telegram.google_drive.exporter import WORKSPACE_EXPORT_WARNING
from drive2telegram.google_drive.scanner import GoogleDriveScanner, ScanFilter, ScannedFile
from drive2telegram.storage.database import Database
from drive2telegram.storage.repositories import (
    AccountRepository,
    DestinationRepository,
    SettingsRepository,
    TransferRepository,
)
from drive2telegram.storage.temp_manager import TempStorageManager
from drive2telegram.telegram.client import ManagedTelegramClient
from drive2telegram.telegram.destinations import DestinationManager
from drive2telegram.telegram.downloader import TelegramDownloader
from drive2telegram.ui.dashboard import render_diagnostics_report, render_main_dashboard
from drive2telegram.ui.error_display import display_error
from drive2telegram.ui.menus import (
    confirm,
    main_menu_choices,
    prompt_password,
    prompt_text,
    select_many,
    select_option,
)
from drive2telegram.ui.progress import LiveDashboardController
from drive2telegram.ui.wizard import run_setup_wizard
from drive2telegram.utils.diagnostics import run_diagnostics
from drive2telegram.utils.formatting import format_bytes, format_speed, parse_size
from drive2telegram.utils.network import parse_google_drive_link

logger = get_logger("app")


class Drive2TelegramApp:
    """Wires configuration, SQLite repositories, auth, Drive, Telegram, and engine."""

    def __init__(self, config_path: Path = DEFAULT_CONFIG_PATH, debug: bool = False) -> None:
        self.config_path = Path(config_path)
        self.debug = debug
        self.config: AppConfig = self._safe_load_config()
        self.config.ensure_directories()
        setup_logging(
            log_dir=Path(self.config.storage.logs_directory),
            log_level=self.config.application.log_level,
            debug=debug,
        )
        self.db = Database(Path(self.config.storage.database_path))
        self.settings_repo = SettingsRepository(self.db)
        self.accounts_repo = AccountRepository(self.db)
        self.destinations_repo = DestinationRepository(self.db)
        self.transfer_repo = TransferRepository(self.db)
        self.credential_store = CredentialStore(Path(self.config.storage.credentials_directory))
        self.accounts = AccountManager(self.accounts_repo, self.credential_store)
        self.google_auth = GoogleAuthManager(
            self.accounts_repo,
            self.credential_store,
            Path(self.config.storage.credentials_directory),
        )
        self.telegram_auth = TelegramAuthManager(
            self.accounts_repo,
            self.credential_store,
            Path(self.config.storage.sessions_directory),
        )
        self.temp_manager = TempStorageManager(
            Path(self.config.storage.temp_directory),
            max_storage_gb=self.config.transfer.max_temp_storage_gb,
        )
        self.manifest_manager = ManifestManager(
            self.transfer_repo,
            Path(self.config.storage.manifests_directory),
        )
        self.recovery_manager = RecoveryManager(self.transfer_repo)
        self.duplicate_checker = DuplicateChecker(self.transfer_repo)
        self.shutdown = ShutdownCoordinator()
        self._tg_client: ManagedTelegramClient | None = None
        self._drive_client: GoogleDriveClient | None = None

    def _safe_load_config(self) -> AppConfig:
        try:
            return load_config(self.config_path)
        except ConfigurationError as exc:
            logger.error("Invalid config file: %s", exc.details.reason)
            return AppConfig()

    async def startup(self) -> None:
        await self.db.connect()
        self.shutdown.install(asyncio.get_running_loop())

    async def close(self) -> None:
        if self._tg_client is not None:
            await self._tg_client.disconnect()
            self._tg_client = None
        if self._drive_client is not None:
            await self._drive_client.close()
            self._drive_client = None
        await self.db.close()
        self.shutdown.uninstall()

    async def __aenter__(self) -> Drive2TelegramApp:
        await self.startup()
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.close()

    def get_drive_client(self) -> GoogleDriveClient:
        if self._drive_client is None:
            self._drive_client = GoogleDriveClient(
                self.google_auth,
                self.config.network,
                acknowledge_abuse=self.config.transfer.acknowledge_abuse,
            )
        return self._drive_client

    async def get_telegram_client(self) -> ManagedTelegramClient:
        if self._tg_client is None:
            self._tg_client = ManagedTelegramClient(self.telegram_auth)
        await self._tg_client.ensure_connected()
        return self._tg_client

    async def get_destination_manager(self) -> DestinationManager:
        tg_acct = await self.accounts.get_active_telegram()
        if not tg_acct:
            raise D2TError("No Telegram account configured.", code="D2T-3002")
        tg_client = await self.get_telegram_client()
        return DestinationManager(tg_client, self.destinations_repo, tg_acct["id"])

    async def get_default_destination(self) -> dict[str, Any]:
        tg_acct = await self.accounts.get_active_telegram()
        if not tg_acct:
            raise D2TError(
                "No Telegram account is configured.",
                code="D2T-3002",
                recovery="Run `d2t login telegram` first.",
            )
        dest = await self.destinations_repo.get_default(tg_acct["id"])
        if not dest:
            raise D2TError(
                "No Telegram destination is selected.",
                code="D2T-3103",
                recovery="Run `d2t destinations select` to choose a backup destination.",
            )
        return dest

    async def _choose_transfer_destination(
        self,
        console: Console,
        *,
        suggested_title: str = "Drive2Telegram Backup",
    ) -> dict[str, Any] | None:
        """Let the user keep the previous Telegram destination, pick another, or create a new channel."""
        plain = self.config.interface.plain_text_fallback
        tg_acct = await self.accounts.get_active_telegram()
        if not tg_acct:
            raise D2TError(
                "No Telegram account is configured.",
                code="D2T-3002",
                recovery="Run `d2t login telegram` first.",
            )

        current = await self.destinations_repo.get_default(tg_acct["id"])
        options: list[tuple[str, str]] = []
        if current:
            options.append(
                (f"Same as previous ({current['title']} — {current['destination_type']})", "same")
            )
        options.append(("Choose an existing Telegram channel / chat / Saved Messages", "existing"))
        options.append(("Create a new private backup channel", "new"))
        options.append(("Cancel transfer", "cancel"))

        while True:
            choice = await select_option(
                console,
                "Where should these files be saved in Telegram?",
                options,
                plain_text=plain,
            )
            if choice in (None, "cancel"):
                console.print("[yellow]Transfer cancelled.[/yellow]")
                return None
            if choice == "same" and current is not None:
                return current

            dm = await self.get_destination_manager()
            if choice == "existing":
                avail = await dm.list_available()
                if not avail:
                    console.print("[yellow]No writable Telegram destinations found.[/yellow]")
                    continue
                chosen = await select_option(
                    console,
                    "Select Telegram destination",
                    [(f"{d.title} ({d.destination_type})", str(i)) for i, d in enumerate(avail)],
                    plain_text=plain,
                )
                if chosen is None:
                    continue
                saved = await dm.save_destination(avail[int(chosen)], set_default=True)
                console.print(f"[green]Saving to: {saved['title']}[/green]")
                return saved

            if choice == "new":
                default_name = suggested_title.strip() or "Drive2Telegram Backup"
                title = await prompt_text(
                    console,
                    "New private channel title",
                    default=default_name,
                    plain_text=plain,
                )
                if not title:
                    console.print("[yellow]Channel title cannot be empty.[/yellow]")
                    continue
                saved = await dm.create_private_backup_channel(title=title, set_default=True)
                console.print(f"[green]Created and saving to: {saved['title']}[/green]")
                return saved

    async def queue_and_run_transfer(
        self,
        console: Console,
        items: list[ScannedFile],
        *,
        job_name: str,
        transfer_mode: str,
        dry_run: bool = False,
        verification_mode: VerificationLevel | None = None,
        duplicate_policy: DuplicatePolicy | None = None,
        destination: dict[str, Any] | None = None,
    ) -> str | None:
        if not items:
            console.print("[yellow]No eligible files matched the selection.[/yellow]")
            return None

        has_ws = any(i.is_workspace_doc for i in items)
        if has_ws:
            console.print(Panel(WORKSPACE_EXPORT_WARNING, title="Google Workspace Notice", border_style="yellow"))

        dest = destination if destination is not None else await self.get_default_destination()
        policy = duplicate_policy or DuplicatePolicy(self.config.transfer.duplicate_policy)
        v_mode = verification_mode or VerificationLevel(self.config.verification.default_mode)

        eligible: list[ScannedFile] = []
        skipped_msgs: list[tuple[str, str]] = []
        for item in items:
            if not item.can_download:
                skipped_msgs.append((item.filename, item.skip_reason or "No download permission"))
                continue
            dup = await self.duplicate_checker.evaluate(item, dest["id"], policy)
            if dup.should_skip:
                skipped_msgs.append((item.filename, dup.reason))
                continue
            eligible.append(item)

        if skipped_msgs:
            console.print(f"[dim]Skipping {len(skipped_msgs)} file(s) (duplicates or inaccessible).[/dim]")

        if dry_run:
            table = Table(title=f"Dry Run — {job_name} ({len(eligible)} files)")
            table.add_column("Path")
            table.add_column("Size", justify="right")
            total_b = 0
            for item in eligible[:50]:
                total_b += item.size_bytes
                table.add_row(item.relative_path, format_bytes(item.size_bytes))
            console.print(table)
            console.print(f"Total eligible: {len(eligible)} files ({format_bytes(total_b)})")
            return None

        if not eligible:
            console.print("[green]All selected files are already backed up or inaccessible.[/green]")
            return None

        g_acct = await self.accounts.get_active_google()
        tg_acct = await self.accounts.get_active_telegram()
        job_id = f"job_{uuid.uuid4().hex[:10]}"
        await self.transfer_repo.create_job(
            job_id=job_id,
            job_name=job_name,
            source_account_id=g_acct["id"] if g_acct else "unknown",
            destination_account_id=tg_acct["id"] if tg_acct else "unknown",
            destination_id=dest["id"],
            transfer_mode=transfer_mode,
            verification_mode=v_mode.value,
            duplicate_policy=policy.value,
            cleanup_mode=self.config.cleanup.default_mode,
        )
        for item in eligible:
            await self.transfer_repo.add_file(
                file_id=f"f_{uuid.uuid4().hex[:12]}",
                job_id=job_id,
                gdrive_file_id=item.gdrive_file_id,
                original_filename=item.filename,
                original_path=item.relative_path,
                mime_type=item.mime_type,
                file_size=item.size_bytes,
                source_checksum=item.sha256_checksum,
                source_md5=item.md5_checksum,
                source_modified_time=item.modified_time,
                resource_key=item.resource_key,
                is_workspace_doc=item.is_workspace_doc,
                export_mime_type=item.export_mime_type,
            )
        await self.transfer_repo.refresh_job_totals(job_id)
        return await self.execute_job(console, job_id)

    async def execute_job(self, console: Console, job_id: str) -> str:
        job = await self.transfer_repo.get_job(job_id)
        if not job:
            raise D2TError(f"Job not found: {job_id}", code="D2T-6006")
        dest = await self.destinations_repo.get(job["destination_id"])
        if not dest:
            raise D2TError("Job destination no longer exists.", code="D2T-3103")

        drive_client = self.get_drive_client()
        await drive_client.ensure_session()
        tg_client = await self.get_telegram_client()
        downloader = GoogleDriveDownloader(
            drive_client,
            chunk_bytes=self.config.transfer.download_chunk_mb * 1024 * 1024,
            segments=self.config.transfer.download_segments,
        )
        control = PipelineControl(stop_event=self.shutdown.stop_event)
        dashboard = LiveDashboardController(
            console,
            refresh_rate=self.config.interface.refresh_rate,
            enabled=self.config.interface.show_live_dashboard,
        )
        scheduler = TransferScheduler(
            config=self.config,
            transfer_repo=self.transfer_repo,
            settings_repo=self.settings_repo,
            temp_manager=self.temp_manager,
            manifest_manager=self.manifest_manager,
            drive_downloader=downloader,
            tg_client=tg_client,
            destination=dest,
            control=control,
            on_metrics=dashboard.update,
        )

        dashboard.start(scheduler.metrics)
        try:
            metrics = await scheduler.run_job(job_id)
        finally:
            dashboard.stop()

        if self.shutdown.is_stopping:
            console.print(
                Panel(
                    "Shutdown requested.\n\n"
                    "Progress saved successfully.\n"
                    "Run the application again to resume.",
                    title="[yellow]Graceful Shutdown[/yellow]",
                    border_style="yellow",
                )
            )
        else:
            console.print(
                f"\n[bold green]Job {job_id} finished:[/bold green] "
                f"{metrics.completed_files}/{metrics.total_files} completed, "
                f"{metrics.failed_files} failed, {metrics.skipped_files} skipped."
            )
            if metrics.failed_files > 0:
                failed_rows = await self.transfer_repo.list_files(
                    job_id=job_id,
                    statuses=(TransferState.FAILED.value,),
                )
                err_table = Table(title="Failed Files", border_style="red")
                err_table.add_column("File")
                err_table.add_column("Error")
                for row in failed_rows[:10]:
                    err_table.add_row(str(row["original_filename"]), str(row["last_error"] or "Unknown error"))
                console.print(err_table)
                if len(failed_rows) > 10:
                    console.print(f"[dim]... and {len(failed_rows) - 10} more. Run `d2t logs --errors` for details.[/dim]")
        return job_id

    async def run_interactive(self, console: Console) -> None:
        if not self.config.application.setup_completed and not await self.accounts.get_active_google():
            await run_setup_wizard(self, console)

        # Startup crash recovery check
        unfinished = await self.recovery_manager.inspect_unfinished_jobs()
        if unfinished:
            top = unfinished[0]
            console.print(
                Panel(
                    f"Previous job : {top.job['job_name']} ({top.job['job_id']})\n"
                    f"Completed    : {top.completed_files} / {top.total_files} files\n"
                    f"Remaining    : {top.remaining_files} files\n"
                    f"Recovered    : {format_bytes(top.recovered_bytes)}",
                    title="[yellow]Interrupted transfer detected[/yellow]",
                    border_style="yellow",
                )
            )
            choice = await select_option(
                console,
                "How would you like to proceed?",
                [
                    ("Resume transfer", "resume"),
                    ("Inspect previous job", "inspect"),
                    ("Start a new transfer", "new"),
                    ("Cancel previous job", "cancel"),
                ],
                plain_text=self.config.interface.plain_text_fallback,
            )
            if choice == "resume":
                await self.recovery_manager.reconcile_job(top.job["job_id"])
                await self.execute_job(console, top.job["job_id"])
            elif choice == "cancel":
                await self.transfer_repo.update_job_status(top.job["job_id"], "CANCELLED")
            elif choice == "inspect":
                await self._show_queue_menu(console, top.job["job_id"])

        while not self.shutdown.is_stopping:
            await self._render_status_header(console)
            action = await select_option(
                console,
                "Select an option",
                main_menu_choices(),
                plain_text=self.config.interface.plain_text_fallback,
            )
            if action in (None, "exit"):
                break
            try:
                if action == "browse":
                    await self._browse_drive_menu(console, start_transfer=False)
                elif action == "transfer_select":
                    await self._browse_drive_menu(console, start_transfer=True)
                elif action == "transfer_all":
                    await self._transfer_entire_drive_menu(console)
                elif action == "transfer_link":
                    await self._transfer_link_menu(console)
                elif action == "queue":
                    await self._show_queue_menu(console)
                elif action == "history":
                    await self._show_history_menu(console)
                elif action == "resume":
                    await self._resume_menu(console)
                elif action == "restore":
                    await self._restore_menu(console)
                elif action == "cleanup":
                    await self._cleanup_menu(console)
                elif action == "accounts":
                    await self._accounts_menu(console)
                elif action == "settings":
                    await self._settings_menu(console)
                elif action == "diagnostics":
                    await self._diagnostics_menu(console)
                elif action == "logs":
                    self._show_logs(console)
            except KeyboardInterrupt:
                console.print("\n[yellow]Action cancelled.[/yellow]")
            except Exception as exc:
                display_error(console, exc, debug=self.debug)

    async def _render_status_header(self, console: Console) -> None:
        g_acct = await self.accounts.get_active_google()
        tg_acct = await self.accounts.get_active_telegram()
        dest = await self.destinations_repo.get_default(tg_acct["id"]) if tg_acct else None
        pending = await self.transfer_repo.list_files(
            statuses=(TransferState.QUEUED.value, TransferState.PAUSED.value, TransferState.RETRY_WAIT.value)
        )
        storage_label = "Not connected"
        if g_acct:
            storage_label = "Connected (use Diagnostics for live quota)"
        render_main_dashboard(
            console,
            google_status="[green]Connected[/green]" if g_acct else "[yellow]Not connected[/yellow]",
            google_account=g_acct["display_name"] if g_acct else "",
            google_storage=storage_label,
            telegram_status="[green]Connected[/green]" if tg_acct else "[yellow]Not connected[/yellow]",
            telegram_account=tg_acct["email_or_username"] or tg_acct["display_name"] if tg_acct else "",
            destination=dest["title"] if dest else "",
            transfer_state="Idle",
            queue_count=len(pending),
            temp_storage_bytes=self.temp_manager.current_usage_bytes(),
        )

    async def _browse_drive_menu(self, console: Console, *, start_transfer: bool) -> None:
        explorer = GoogleDriveExplorer(self.get_drive_client())
        scanner = GoogleDriveScanner(self.get_drive_client())
        stack: list[tuple[str, str]] = [("root", "My Drive")]
        plain = self.config.interface.plain_text_fallback

        while True:
            folder_id, folder_label = stack[-1]
            page = await explorer.list_folder(folder_id)
            table = Table(title=f"Google Drive / {folder_label}")
            table.add_column("#", width=4)
            table.add_column("Name")
            table.add_column("Type", width=10)
            table.add_column("Size", width=12, justify="right")
            for idx, item in enumerate(page.items, start=1):
                is_dir = explorer.is_folder(item)
                table.add_row(
                    str(idx),
                    str(item.get("name", "")),
                    "Folder" if is_dir else "File",
                    "-" if is_dir else format_bytes(int(item.get("size", 0) or 0)),
                )
            console.print(table)
            action = await select_option(
                console,
                f"Folder: {folder_label}",
                [
                    ("Open subfolder", "open"),
                    ("Select items to transfer", "select"),
                    ("Search files", "search"),
                    ("Back", "back"),
                ],
                plain_text=plain,
            )
            if action in (None, "back"):
                if len(stack) > 1:
                    stack.pop()
                    continue
                return
            if action == "open":
                folders = [it for it in page.items if explorer.is_folder(it)]
                if not folders:
                    console.print("[dim]No subfolders here.[/dim]")
                    continue
                chosen = await select_option(
                    console,
                    "Choose subfolder",
                    [(str(f["name"]), f["id"]) for f in folders],
                    plain_text=plain,
                )
                if chosen:
                    match = next(f for f in folders if f["id"] == chosen)
                    stack.append((match["id"], f"{folder_label}/{match['name']}"))
            elif action == "search":
                q = await prompt_text(console, "Search filename contains", plain_text=plain)
                if q:
                    res = await explorer.search(name_contains=q)
                    if not res.items:
                        console.print("[yellow]No matching files found.[/yellow]")
                    else:
                        chosen = await select_many(
                            console,
                            "Select search results to transfer",
                            [(f"{it['name']} ({format_bytes(int(it.get('size', 0) or 0))})", it["id"]) for it in res.items],
                            plain_text=plain,
                        )
                        if chosen:
                            scanned: list[ScannedFile] = []
                            for fid in chosen:
                                meta = await self.get_drive_client().get_file_metadata(fid)
                                if explorer.is_folder(meta):
                                    async for sf in scanner.scan_folder(fid, base_path=meta["name"]):
                                        scanned.append(sf)
                                else:
                                    scanned.append(await scanner.scan_file(fid))
                            dest = await self._choose_transfer_destination(
                                console,
                                suggested_title=q,
                            )
                            if dest is None:
                                return
                            await self.queue_and_run_transfer(
                                console,
                                scanned,
                                job_name=f"Search_{q}",
                                transfer_mode="multi_file",
                                destination=dest,
                            )
                            return
            elif action == "select" or start_transfer:
                if not page.items:
                    console.print("[dim]Folder is empty.[/dim]")
                    return
                chosen = await select_many(
                    console,
                    "Select files/folders to transfer",
                    [
                        (
                            f"{'[DIR] ' if explorer.is_folder(it) else ''}{it['name']} "
                            f"({format_bytes(int(it.get('size', 0) or 0)) if not explorer.is_folder(it) else 'Folder'})",
                            it["id"],
                        )
                        for it in page.items
                    ],
                    plain_text=plain,
                )
                if not chosen:
                    return
                scanned = []
                selected_names: list[str] = []
                for fid in chosen:
                    it = next(x for x in page.items if x["id"] == fid)
                    selected_names.append(str(it["name"]))
                    if explorer.is_folder(it):
                        async for sf in scanner.scan_folder(fid, base_path=f"{folder_label}/{it['name']}"):
                            scanned.append(sf)
                    else:
                        scanned.append(await scanner.scan_file(fid, folder_path=folder_label))
                suggested = selected_names[0] if len(selected_names) == 1 else folder_label.split("/")[-1]
                dest = await self._choose_transfer_destination(
                    console,
                    suggested_title=suggested,
                )
                if dest is None:
                    return
                await self.queue_and_run_transfer(
                    console,
                    scanned,
                    job_name=f"Transfer_{folder_label.split('/')[-1]}",
                    transfer_mode="selected",
                    destination=dest,
                )
                return

    async def _transfer_entire_drive_menu(self, console: Console) -> None:
        plain = self.config.interface.plain_text_fallback
        min_choice = await select_option(
            console,
            "Minimum file size filter",
            [
                ("All files", "0"),
                ("Larger than 100 MB", "100MB"),
                ("Larger than 500 MB", "500MB"),
                ("Larger than 1 GB", "1GB"),
                ("Larger than 2 GB", "2GB"),
                ("Custom size", "custom"),
            ],
            plain_text=plain,
        )
        if min_choice is None:
            return
        if min_choice == "custom":
            min_choice = await prompt_text(console, "Enter size (e.g. 250MB)", default="0", plain_text=plain)
        min_bytes = parse_size(min_choice) if min_choice and min_choice != "0" else None

        ftype = await select_option(
            console,
            "File type filter",
            [
                ("All files", "all"),
                ("Videos", "videos"),
                ("Images", "images"),
                ("Documents", "documents"),
                ("ZIP archives", "archives"),
                ("Audio files", "audio"),
                ("Software files", "software"),
            ],
            plain_text=plain,
        )
        if ftype is None:
            return

        scanner = GoogleDriveScanner(self.get_drive_client())
        sfilter = ScanFilter(min_size_bytes=min_bytes, file_type=ftype)
        console.print("[cyan]Scanning Google Drive...[/cyan]")
        items: list[ScannedFile] = [sf async for sf in scanner.scan_entire_drive(scan_filter=sfilter)]
        if not items:
            console.print("[yellow]No eligible files matched the selection.[/yellow]")
            return
        dest = await self._choose_transfer_destination(
            console,
            suggested_title="Entire Drive Backup",
        )
        if dest is None:
            return
        await self.queue_and_run_transfer(
            console,
            items,
            job_name="Entire_Drive_Backup",
            transfer_mode="entire_drive",
            destination=dest,
        )

    async def _transfer_link_menu(self, console: Console) -> None:
        link = await prompt_text(console, "Paste Google Drive file or folder URL", plain_text=self.config.interface.plain_text_fallback)
        if not link:
            return
        parsed = parse_google_drive_link(link)
        scanner = GoogleDriveScanner(self.get_drive_client())
        suggested = "Drive2Telegram Backup"
        if parsed.is_folder:
            items = [sf async for sf in scanner.scan_folder(parsed.resource_id)]
            mode = "folder_link"
        else:
            meta = await self.get_drive_client().get_file_metadata(parsed.resource_id, resource_key=parsed.resource_key or "")
            suggested = str(meta.get("name", suggested))
            if GoogleDriveExplorer.is_folder(meta):
                items = [sf async for sf in scanner.scan_folder(parsed.resource_id, base_path=suggested)]
                mode = "folder_link"
            else:
                items = [await scanner.scan_file(parsed.resource_id, resource_key=parsed.resource_key or "")]
                mode = "file_link"
        if not items:
            console.print("[yellow]No eligible files matched the selection.[/yellow]")
            return
        dest = await self._choose_transfer_destination(
            console,
            suggested_title=suggested,
        )
        if dest is None:
            return
        await self.queue_and_run_transfer(
            console,
            items,
            job_name=f"Link_{parsed.resource_id[:8]}",
            transfer_mode=mode,
            destination=dest,
        )

    async def _show_queue_menu(self, console: Console, job_id: str | None = None) -> None:
        files = await self.transfer_repo.list_files(job_id=job_id)
        table = Table(title="Transfer Queue")
        table.add_column("File")
        table.add_column("Status", width=14)
        table.add_column("Size", width=12, justify="right")
        table.add_column("Retries", width=8, justify="right")
        for f in files[:40]:
            table.add_row(
                str(f["original_filename"])[:42],
                str(f["transfer_status"]),
                format_bytes(int(f["file_size"])),
                str(f["retry_count"]),
            )
        console.print(table)
        if not files:
            console.print("[dim]Queue is empty.[/dim]")

    async def _show_history_menu(self, console: Console) -> None:
        rows = await self.transfer_repo.list_history(limit=50)
        table = Table(title="Transfer History")
        table.add_column("Filename")
        table.add_column("Size", justify="right")
        table.add_column("Speed", justify="right")
        table.add_column("Verified")
        table.add_column("Completed")
        for r in rows:
            table.add_row(
                str(r["filename"])[:40],
                format_bytes(int(r["file_size"])),
                format_speed(float(r["average_speed_bps"])),
                str(r["verification_level"]),
                str(r["completed_at"]),
            )
        console.print(table)

    async def _resume_menu(self, console: Console) -> None:
        summaries = await self.recovery_manager.inspect_unfinished_jobs()
        if not summaries:
            console.print("[green]No interrupted transfers found.[/green]")
            return
        chosen = await select_option(
            console,
            "Select job to resume",
            [
                (f"{s.job['job_name']} ({s.completed_files}/{s.total_files} done)", s.job["job_id"])
                for s in summaries
            ],
            plain_text=self.config.interface.plain_text_fallback,
        )
        if chosen:
            await self.recovery_manager.reconcile_job(chosen)
            await self.execute_job(console, chosen)

    async def _restore_menu(self, console: Console) -> None:
        plain = self.config.interface.plain_text_fallback
        jobs = await self.transfer_repo.list_jobs(limit=25)
        if not jobs:
            console.print("[yellow]No backup jobs found in local database.[/yellow]")
            return
        job_id = await select_option(
            console,
            "Select backup job to restore",
            [(f"{j['job_name']} ({j['job_id']})", j["job_id"]) for j in jobs],
            plain_text=plain,
        )
        if not job_id:
            return
        target = await prompt_text(console, "Restore destination directory", default="./restored", plain_text=plain)
        tg_client = await self.get_telegram_client()
        mgr = RestoreManager(TelegramDownloader(tg_client), self.manifest_manager)
        report = await mgr.restore_from_job(
            job_id,
            Path(target),
            temp_dir=Path(self.config.storage.temp_directory) / "restore",
        )
        console.print(
            f"[green]Restored:[/green] {report.restored_count} | "
            f"Skipped: {report.skipped_count} | Failed: {report.failed_count}"
        )

    async def _cleanup_menu(self, console: Console) -> None:
        plain = self.config.interface.plain_text_fallback
        jobs = await self.transfer_repo.list_jobs(limit=25)
        if not jobs:
            console.print("[yellow]No backup jobs available for cleanup.[/yellow]")
            return
        job_id = await select_option(
            console,
            "Select job to evaluate for Google Drive cleanup",
            [(f"{j['job_name']} ({j['job_id']})", j["job_id"]) for j in jobs],
            plain_text=plain,
        )
        if not job_id:
            return
        mode_val = await select_option(
            console,
            "Cleanup mode",
            [
                ("Copy only (safe default)", CleanupMode.COPY_ONLY.value),
                ("Move verified files to Google Drive Trash", CleanupMode.MOVE_TO_TRASH.value),
                ("Permanently delete verified files", CleanupMode.PERMANENT_DELETE.value),
            ],
            plain_text=plain,
        )
        if not mode_val or mode_val == CleanupMode.COPY_ONLY.value:
            return
        mode = CleanupMode(mode_val)
        tg_client = await self.get_telegram_client()
        cleanup = GoogleDriveCleanup(
            self.get_drive_client(),
            self.transfer_repo,
            message_exists_checker=tg_client.message_exists,
        )
        cands = await cleanup.evaluate_job(
            job_id,
            require_full_verification=self.config.verification.cleanup_requires_full_verification,
        )
        eligible = [c for c in cands if c.eligible]
        skipped = [c for c in cands if not c.eligible]
        potential = sum(int(c.file_row.get("file_size", 0) or 0) for c in eligible)
        console.print(
            Panel(
                f"Verified files        : {len(cands)}\n"
                f"Eligible files        : {len(eligible)}\n"
                f"Potential space freed : {format_bytes(potential)}\n"
                f"Skipped files         : {len(skipped)}\n\n"
                "Telegram is not a guaranteed archival storage service. "
                "Keep another backup of important files.",
                title="Cleanup Summary",
                border_style="red" if mode == CleanupMode.PERMANENT_DELETE else "yellow",
            )
        )
        if not eligible:
            return
        confirmation = ""
        if mode == CleanupMode.PERMANENT_DELETE:
            phrase = f"DELETE {len(eligible)} FILES"
            confirmation = await prompt_text(console, f"Type {phrase} to continue", plain_text=plain)
        elif not await confirm(console, f"Move {len(eligible)} verified file(s) to Google Drive trash?", default=False, plain_text=plain):
            return
        report = await cleanup.execute_cleanup(
            job_id,
            mode,
            confirmation_text=confirmation,
            require_full_verification=self.config.verification.cleanup_requires_full_verification,
        )
        console.print(
            f"[green]Cleanup finished:[/green] {report.succeeded_count} succeeded, {report.failed_count} failed, "
            f"{report.skipped_count} skipped."
        )

    async def _accounts_menu(self, console: Console) -> None:
        plain = self.config.interface.plain_text_fallback
        choice = await select_option(
            console,
            "Account Management",
            [
                ("List saved accounts", "list"),
                ("Add Google Drive account", "add_google"),
                ("Add Telegram account", "add_telegram"),
                ("Select default Telegram destination", "dest"),
                ("Remove an account", "remove"),
                ("Back", "back"),
            ],
            plain_text=plain,
        )
        if choice == "list":
            for provider in ("google", "telegram"):
                accts = await self.accounts_repo.list_by_provider(provider)
                console.print(f"\n[bold]{provider.title()} Accounts[/bold]")
                for a in accts:
                    marker = " (active)" if a["is_active"] else ""
                    console.print(f"  - {a['id']}: {a['display_name']} {a['email_or_username']}{marker}")
        elif choice == "add_google":
            if not self.google_auth.has_client_secrets():
                console.print(Panel(GOOGLE_OAUTH_SETUP_GUIDE, title="Google OAuth Guide"))
                p = await prompt_text(console, "Path to OAuth credentials JSON", plain_text=plain)
                if p:
                    self.google_auth.import_client_secrets(Path(p))
            await self.google_auth.login_interactive()
        elif choice == "add_telegram":
            console.print(Panel(TELEGRAM_API_SETUP_GUIDE, title="Telegram API Guide"))
            api_id = int(await prompt_text(console, "API ID", plain_text=plain))
            api_hash = await prompt_password(console, "API Hash", plain_text=plain)
            phone = await prompt_text(console, "Phone (+countrycode)", plain_text=plain)

            async def _code() -> str:
                return await prompt_password(console, "Verification code", plain_text=plain)

            async def _pw() -> str:
                return await prompt_password(console, "2FA password", plain_text=plain)

            await self.telegram_auth.login_with_phone(
                api_id=api_id, api_hash=api_hash, phone=phone, code_callback=_code, password_callback=_pw
            )
        elif choice == "dest":
            dm = await self.get_destination_manager()
            avail = await dm.list_available()
            chosen = await select_option(
                console,
                "Choose default destination",
                [(f"{d.title} ({d.destination_type})", str(i)) for i, d in enumerate(avail)],
                plain_text=plain,
            )
            if chosen is not None:
                await dm.save_destination(avail[int(chosen)], set_default=True)
        elif choice == "remove":
            all_accts = (await self.accounts.list_google_accounts()) + (await self.accounts.list_telegram_accounts())
            if not all_accts:
                return
            aid = await select_option(
                console,
                "Remove which account?",
                [(f"{a['provider']}: {a['display_name']} ({a['id']})", a["id"]) for a in all_accts],
                plain_text=plain,
            )
            if aid and await confirm(console, f"Remove account {aid}?", default=False, plain_text=plain):
                await self.accounts.remove_account(aid)

    async def _settings_menu(self, console: Console) -> None:
        plain = self.config.interface.plain_text_fallback
        choice = await select_option(
            console,
            "Transfer Settings",
            [
                ("Switch profile (Eco / Balanced / Turbo)", "profile"),
                ("Reset config to defaults", "reset"),
                ("Back", "back"),
            ],
            plain_text=plain,
        )
        if choice == "profile":
            prof = await select_option(
                console,
                "Choose profile",
                [
                    ("Eco", TransferProfileName.ECO.value),
                    ("Balanced", TransferProfileName.BALANCED.value),
                    ("Turbo", TransferProfileName.TURBO.value),
                ],
                plain_text=plain,
            )
            if prof:
                self.config.transfer.apply_profile(TransferProfileName(prof))
                save_config(self.config, self.config_path)
                console.print(f"[green]Updated profile to {prof}.[/green]")
        elif choice == "reset":
            if await confirm(console, "Back up current config and restore defaults?", default=False, plain_text=plain):
                self.config, bak = backup_and_reset_config(self.config_path)
                console.print(f"[green]Restored default config.[/green] Backup: {bak}")

    async def _diagnostics_menu(self, console: Console) -> None:
        async def _g_check() -> tuple[bool, str]:
            try:
                q = await self.get_drive_client().get_about()
                return True, f"{q.user_email} ({format_bytes(q.usage_bytes)} used)"
            except Exception as exc:
                return False, str(exc)

        async def _t_check() -> tuple[bool, str]:
            try:
                tg = await self.get_telegram_client()
                return True, f"Connected (premium={tg.is_premium})"
            except Exception as exc:
                return False, str(exc)

        report = await run_diagnostics(
            self.config,
            self.db,
            google_checker=_g_check if await self.accounts.get_active_google() else None,
            telegram_checker=_t_check if await self.accounts.get_active_telegram() else None,
        )
        render_diagnostics_report(console, report)

    def _show_logs(self, console: Console, errors_only: bool = False, lines: int = 40) -> None:
        fname = "errors.log" if errors_only else "application.log"
        path = get_log_dir() / fname
        if not path.exists():
            console.print(f"[dim]Log file not created yet: {path}[/dim]")
            return
        content = path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:]
        console.print(Panel("\n".join(content) or "(empty)", title=fname))

    async def export_diagnostics_bundle(self, output_path: Path) -> Path:
        return export_sanitized_diagnostics(output_path)

    async def verify_job_full(self, console: Console, job_id: str) -> tuple[int, int]:
        tg_client = await self.get_telegram_client()
        verifier = IntegrityVerifier(TelegramDownloader(tg_client))
        files = await self.transfer_repo.list_files(job_id=job_id)
        passed = 0
        failed = 0
        for f in files:
            msgs = await self.transfer_repo.get_messages_for_file(f["file_id"])
            if not msgs:
                continue
            try:
                res = await verifier.verify_full(
                    peer_id=int(msgs[0]["peer_id"]),
                    message_ids=[int(m["message_id"]) for m in msgs],
                    expected_sha256=str(f.get("local_checksum") or ""),
                    temp_dir=Path(self.config.storage.temp_directory) / "verify",
                    filename=str(f["original_filename"]),
                )
                await self.transfer_repo.update_file(
                    f["file_id"],
                    verification_status=res.level.value.upper(),
                )
                passed += 1
            except Exception as exc:
                failed += 1
                display_error(console, exc, affected=str(f["original_filename"]), debug=self.debug)
        return passed, failed

    async def export_manifest(self, job_id: str, output_path: Path | None = None) -> Path:
        return await self.manifest_manager.save_for_job(job_id, output_path)

    async def import_manifest(self, manifest_path: Path, target_dir: Path) -> Any:
        manifest = BackupManifest.load(manifest_path)
        tg_client = await self.get_telegram_client()
        mgr = RestoreManager(TelegramDownloader(tg_client), self.manifest_manager)
        return await mgr.restore_from_manifest(
            manifest,
            target_dir,
            temp_dir=Path(self.config.storage.temp_directory) / "restore",
        )
