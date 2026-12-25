"""Rich live transfer progress dashboard rendering."""

from __future__ import annotations

from rich.console import Console, Group
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from drive2telegram.engine.pipeline import PipelineMetrics
from drive2telegram.utils.formatting import (
    format_bytes,
    format_duration,
    format_speed,
    render_progress_bar,
)


def build_transfer_dashboard(metrics: PipelineMetrics) -> Panel:
    """Render a compact, informative snapshot of active transfer progress."""
    frac = metrics.overall_fraction()
    pct = int(round(frac * 100))
    bar = render_progress_bar(frac, width=28)

    summary = Table.grid(padding=(0, 2))
    summary.add_column(style="bold cyan", width=20)
    summary.add_column()
    summary.add_row("Overall Progress", f"[{bar}] {pct}%")
    summary.add_row(
        "Files",
        f"Total: {metrics.total_files} | Done: {metrics.completed_files} | "
        f"DL: {metrics.downloading_count} | UL: {metrics.uploading_count} | "
        f"Pending: {metrics.pending_count} | Failed: {metrics.failed_files}",
    )
    summary.add_row(
        "Data",
        f"{format_bytes(metrics.transferred_bytes)} / {format_bytes(metrics.total_bytes)}",
    )
    summary.add_row(
        "Speed",
        f"DL {format_speed(metrics.download_speed())}  |  UL {format_speed(metrics.upload_speed())}  |  "
        f"ETA {format_duration(metrics.eta_seconds())}",
    )
    summary.add_row(
        "Workers / Retries",
        f"DL: {metrics.download_workers} | UL: {metrics.upload_workers} | Retries: {metrics.retry_count}",
    )
    summary.add_row(
        "Resources",
        f"Temp: {format_bytes(metrics.temp_used_bytes)} / {format_bytes(metrics.temp_limit_bytes)}  |  "
        f"RAM: {format_bytes(metrics.ram_used_bytes)}  |  CPU: {metrics.cpu_percent:.0f}%",
    )

    if metrics.telegram_cooldown_remaining > 0:
        summary.add_row(
            "Telegram Cooldown",
            Text(f"{int(metrics.telegram_cooldown_remaining)}s remaining (uploads paused)", style="yellow"),
        )
    if metrics.google_cooldown_remaining > 0:
        summary.add_row(
            "Google Cooldown",
            Text(f"{int(metrics.google_cooldown_remaining)}s remaining (downloads paused)", style="yellow"),
        )

    files_table = Table(show_header=True, header_style="bold magenta", expand=True)
    files_table.add_column("File", ratio=4, no_wrap=True)
    files_table.add_column("Stage", width=12)
    files_table.add_column("Progress", width=10, justify="right")
    files_table.add_column("Speed", width=14, justify="right")

    for status in list(metrics.active_files.values())[:10]:
        files_table.add_row(
            status.filename[:45],
            status.stage,
            f"{int(round(status.fraction * 100))}%",
            format_speed(status.speed_bps),
        )
    if not metrics.active_files:
        files_table.add_row("-", "Waiting", "-", "-")

    footer = Text("[Ctrl+C] Save progress & pause safely", style="dim")
    return Panel(
        Group(summary, Text(""), files_table, Text(""), footer),
        title="[bold green]ACTIVE TRANSFERS[/bold green]",
        border_style="green",
    )


class LiveDashboardController:
    """Wraps Rich Live display with throttled refresh rate."""

    def __init__(self, console: Console, refresh_rate: float = 4.0, enabled: bool = True) -> None:
        self.console = console
        self.refresh_rate = max(0.5, min(20.0, refresh_rate))
        self.enabled = enabled and console.is_terminal
        self._live: Live | None = None

    def start(self, initial: PipelineMetrics) -> None:
        if not self.enabled:
            return
        self._live = Live(
            build_transfer_dashboard(initial),
            console=self.console,
            refresh_per_second=self.refresh_rate,
            transient=False,
        )
        self._live.start()

    def update(self, metrics: PipelineMetrics) -> None:
        if self._live is not None:
            self._live.update(build_transfer_dashboard(metrics))

    def stop(self) -> None:
        if self._live is not None:
            self._live.stop()
            self._live = None
