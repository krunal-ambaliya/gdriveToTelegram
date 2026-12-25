"""First-time interactive setup wizard matching PRD Section 4."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from rich.console import Console
from rich.panel import Panel

from drive2telegram.auth.google_auth import GOOGLE_OAUTH_SETUP_GUIDE
from drive2telegram.auth.telegram_auth import TELEGRAM_API_SETUP_GUIDE, render_qr_ascii
from drive2telegram.core.config import save_config
from drive2telegram.core.constants import TransferProfileName
from drive2telegram.ui.dashboard import render_diagnostics_report
from drive2telegram.ui.error_display import display_error
from drive2telegram.ui.menus import confirm, prompt_password, prompt_text, select_option
from drive2telegram.utils.diagnostics import detect_system_info, recommend_profile, run_diagnostics
from drive2telegram.utils.formatting import format_bytes

if TYPE_CHECKING:
    from drive2telegram.app import Drive2TelegramApp


async def run_setup_wizard(app: Drive2TelegramApp, console: Console) -> None:
    """Guide the user step-by-step with safe retry/skip/back support."""
    console.print(
        Panel(
            "Welcome! Initial setup is required.\n\n"
            "[1/5] Configure Google Drive\n"
            "[2/5] Configure Telegram\n"
            "[3/5] Select destination\n"
            "[4/5] Configure transfer engine\n"
            "[5/5] Run connection diagnostics",
            title="[bold cyan]DRIVE2TELEGRAM — First-Time Setup[/bold cyan]",
            border_style="cyan",
        )
    )

    sys_info = detect_system_info(Path(app.config.storage.temp_directory))
    console.print(
        f"Detected: {sys_info.os_name} | Python {sys_info.python_version} | "
        f"{sys_info.cpu_cores} cores | RAM {format_bytes(sys_info.ram_total_bytes)} | "
        f"Disk free {format_bytes(sys_info.disk_free_bytes)}\n"
    )
    app.config.ensure_directories()

    plain = app.config.interface.plain_text_fallback

    # Step 1: Google Drive
    while True:
        console.print("[bold][1/5] Configure Google Drive[/bold]")
        action = await select_option(
            console,
            "Google Drive setup",
            [
                ("Login with Google (OAuth browser)", "login"),
                ("Import OAuth client credentials JSON", "import"),
                ("Show Google Cloud setup guide", "guide"),
                ("Skip for now", "skip"),
            ],
            plain_text=plain,
        )
        if action in (None, "skip"):
            break
        if action == "guide":
            console.print(Panel(GOOGLE_OAUTH_SETUP_GUIDE, title="Google OAuth Guide"))
            continue
        try:
            if action == "import":
                path_str = await prompt_text(console, "Path to OAuth credentials JSON", plain_text=plain)
                if path_str:
                    app.google_auth.import_client_secrets(Path(path_str))
                    console.print("[green]OAuth client credentials imported.[/green]")
                continue
            if action == "login":
                if not app.google_auth.has_client_secrets():
                    console.print(Panel(GOOGLE_OAUTH_SETUP_GUIDE, title="Google OAuth Guide"))
                    path_str = await prompt_text(console, "Path to OAuth credentials JSON", plain_text=plain)
                    if not path_str:
                        continue
                    app.google_auth.import_client_secrets(Path(path_str))
                cleanup_scope = await confirm(
                    console,
                    "Grant full Drive scope now (only needed for future cleanup)?",
                    default=False,
                    plain_text=plain,
                )
                headless = await confirm(
                    console,
                    "Headless mode (print URL instead of opening browser)?",
                    default=False,
                    plain_text=plain,
                )
                account = await app.google_auth.login_interactive(
                    include_cleanup_scope=cleanup_scope,
                    open_browser=not headless,
                )
                console.print(f"[green]Google Drive connected: {account['display_name']}[/green]")
                break
        except Exception as exc:
            display_error(console, exc)

    # Step 2: Telegram
    while True:
        console.print("\n[bold][2/5] Configure Telegram[/bold]")
        action = await select_option(
            console,
            "Telegram Authentication",
            [
                ("Login using phone number", "phone"),
                ("Login using QR code", "qr"),
                ("Import existing Telethon session", "import"),
                ("Show my.telegram.org guide", "guide"),
                ("Skip for now", "skip"),
            ],
            plain_text=plain,
        )
        if action in (None, "skip"):
            break
        if action == "guide":
            console.print(Panel(TELEGRAM_API_SETUP_GUIDE, title="Telegram API Guide"))
            continue
        try:
            api_id_raw = await prompt_text(console, "Telegram API ID", plain_text=plain)
            api_hash = await prompt_password(console, "Telegram API Hash", plain_text=plain)
            if not api_id_raw.isdigit() or not api_hash.strip():
                console.print("[yellow]Valid numeric API ID and API Hash are required.[/yellow]")
                continue
            api_id = int(api_id_raw)

            async def _pw_cb() -> str:
                return await prompt_password(console, "Two-factor password (2FA)", plain_text=plain)

            if action == "phone":
                phone = await prompt_text(console, "Phone number (with country code, e.g. +1...)", plain_text=plain)

                async def _code_cb() -> str:
                    return await prompt_password(console, "Telegram verification code", plain_text=plain)

                acct = await app.telegram_auth.login_with_phone(
                    api_id=api_id,
                    api_hash=api_hash,
                    phone=phone,
                    code_callback=_code_cb,
                    password_callback=_pw_cb,
                )
                console.print(f"[green]Telegram connected: {acct['display_name']}[/green]")
                break
            if action == "qr":
                def _show_qr(url: str) -> None:
                    console.print("Scan this QR code in Telegram > Settings > Devices:")
                    console.print(render_qr_ascii(url))
                    console.print(f"Link: {url}")

                acct = await app.telegram_auth.login_with_qr(
                    api_id=api_id,
                    api_hash=api_hash,
                    display_qr_callback=_show_qr,
                    password_callback=_pw_cb,
                )
                console.print(f"[green]Telegram connected: {acct['display_name']}[/green]")
                break
            if action == "import":
                src = await prompt_text(console, "Path to .session file or StringSession", plain_text=plain)
                if src:
                    acct = await app.telegram_auth.import_session(
                        api_id=api_id,
                        api_hash=api_hash,
                        session_source=src,
                    )
                    console.print(f"[green]Telegram session imported: {acct['display_name']}[/green]")
                    break
        except Exception as exc:
            display_error(console, exc)

    # Step 3: Select destination
    tg_active = await app.accounts.get_active_telegram()
    if tg_active:
        console.print("\n[bold][3/5] Select destination[/bold]")
        try:
            dest_mgr = await app.get_destination_manager()
            create_new = await confirm(
                console,
                "Create a new private backup channel (recommended)?",
                default=True,
                plain_text=plain,
            )
            if create_new:
                title = await prompt_text(console, "Channel title", default="Drive2Telegram Backup", plain_text=plain)
                saved = await dest_mgr.create_private_backup_channel(title=title, set_default=True)
                console.print(f"[green]Created destination: {saved['title']}[/green]")
            else:
                avail = await dest_mgr.list_available()
                if avail:
                    chosen = await select_option(
                        console,
                        "Select backup destination",
                        [(f"{d.title} ({d.destination_type})", str(i)) for i, d in enumerate(avail)],
                        plain_text=plain,
                    )
                    if chosen is not None:
                        saved = await dest_mgr.save_destination(avail[int(chosen)], set_default=True)
                        console.print(f"[green]Selected destination: {saved['title']}[/green]")
        except Exception as exc:
            display_error(console, exc)

    # Step 4: Transfer engine profile
    console.print("\n[bold][4/5] Configure transfer engine[/bold]")
    rec = recommend_profile(sys_info)
    prof = await select_option(
        console,
        f"Select transfer profile (Recommended: {rec.value.title()})",
        [
            ("Eco (1 DL / 1 UL — low RAM/CPU)", TransferProfileName.ECO.value),
            ("Balanced (3 DL / 2 UL — default)", TransferProfileName.BALANCED.value),
            ("Turbo (6 DL / 3 UL — high bandwidth)", TransferProfileName.TURBO.value),
        ],
        plain_text=plain,
    )
    if prof:
        app.config.transfer.apply_profile(TransferProfileName(prof))
    app.config.application.setup_completed = True
    save_config(app.config, app.config_path)

    # Step 5: Diagnostics
    console.print("\n[bold][5/5] Run connection diagnostics[/bold]")
    report = await run_diagnostics(app.config, app.db)
    render_diagnostics_report(console, report)
    console.print("\n[bold green]Setup complete![/bold green]\n")
