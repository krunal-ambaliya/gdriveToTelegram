"""Main CLI dashboard and status/diagnostics rendering."""

from __future__ import annotations

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from drive2telegram.core.constants import VERSION
from drive2telegram.utils.diagnostics import DiagnosticReport
from drive2telegram.utils.formatting import format_bytes, format_speed


def render_main_dashboard(
    console: Console,
    *,
    google_status: str,
    google_account: str,
    google_storage: str,
    telegram_status: str,
    telegram_account: str,
    destination: str,
    transfer_state: str,
    queue_count: int,
    temp_storage_bytes: int,
) -> None:
    info = Table.grid(padding=(0, 2))
    info.add_column(style="bold cyan", width=16)
    info.add_column()
    info.add_row("Google Drive", f"{google_status}  ({google_account})" if google_account else google_status)
    info.add_row("Storage", google_storage)
    info.add_row("Telegram", f"{telegram_status}  ({telegram_account})" if telegram_account else telegram_status)
    info.add_row("Destination", destination or "Not selected")
    info.add_row("Transfer", f"{transfer_state}  |  Queue: {queue_count} files  |  Temp: {format_bytes(temp_storage_bytes)}")

    console.print(
        Panel(
            info,
            title=f"[bold white]DRIVE2TELEGRAM v{VERSION}[/bold white]",
            subtitle="High-Speed Google Drive to Telegram Transfer Engine",
            border_style="bright_blue",
        )
    )


def render_diagnostics_report(console: Console, report: DiagnosticReport) -> None:
    table = Table(title="System Diagnostics", show_header=True, header_style="bold cyan")
    table.add_column("Check", width=24)
    table.add_column("Status", width=8)
    table.add_column("Details")

    for check in report.checks:
        color = "green" if check.status == "PASS" else ("yellow" if check.status == "WARN" else "red")
        table.add_row(check.name, f"[{color}]{check.status}[/{color}]", check.detail)

    console.print(table)
    if report.measured_download_bps is not None:
        console.print(f"Measured download   : {format_speed(report.measured_download_bps)}")
    if report.measured_upload_bps is not None:
        console.print(f"Measured upload     : {format_speed(report.measured_upload_bps)}")
    console.print(f"Recommended profile : [bold]{report.recommended_profile.value.title()}[/bold]")
