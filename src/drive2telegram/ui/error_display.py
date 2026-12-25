"""Structured, user-friendly CLI error display without raw tracebacks."""

from __future__ import annotations

from rich.console import Console
from rich.panel import Panel
from rich.text import Text

from drive2telegram.core.exceptions import D2TError, classify_exception


def format_error_text(error: D2TError) -> str:
    d = error.details
    lines = [
        f"Problem:\n{d.problem}",
    ]
    if d.reason:
        lines.append(f"Reason:\n{d.reason}")
    if d.affected:
        lines.append(f"Affected:\n{d.affected}")
    if d.progress:
        lines.append(f"Transfer progress:\n{d.progress}")
    lines.append(f"Type:\n{'Temporary (retryable)' if d.temporary else 'Permanent'}")
    if d.action_taken:
        lines.append(f"Action taken:\n{d.action_taken}")
    if d.recovery:
        lines.append(f"Recovery:\n{d.recovery}")
    if d.data_safe:
        lines.append("Your original Google Drive file has not been modified.")
    return "\n\n".join(lines)


def display_error(console: Console, exc: BaseException, *, affected: str = "", debug: bool = False) -> D2TError:
    err = classify_exception(exc, affected=affected)
    body = Text(format_error_text(err))
    console.print(
        Panel(
            body,
            title=f"[bold red]ERROR: {err.code}[/bold red] ({err.details.category})",
            border_style="red",
            expand=False,
        )
    )
    if debug:
        console.print_exception(show_locals=False)
    return err


def display_rate_limit_notice(console: Console, service: str, remaining_seconds: float) -> None:
    secs = max(0, int(round(remaining_seconds)))
    body = (
        f"Required wait : {secs} seconds\n"
        f"Action        : {service.title()} requests temporarily paused\n"
        "Status        : Transfer will resume automatically."
    )
    console.print(Panel(body, title=f"[yellow]{service.title()} rate limit detected[/yellow]", border_style="yellow"))
