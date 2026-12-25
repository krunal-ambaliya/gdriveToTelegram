"""Interactive Questionary menus with plain-text fallback."""

from __future__ import annotations

import asyncio
import getpass
from collections.abc import Sequence

import questionary
from rich.console import Console


def _can_use_questionary(console: Console, plain_text: bool = False) -> bool:
    return not plain_text and console.is_terminal


async def select_option(
    console: Console,
    message: str,
    choices: Sequence[tuple[str, str]],
    *,
    plain_text: bool = False,
) -> str | None:
    """Prompt user to pick one option from (label, value) pairs."""
    if _can_use_questionary(console, plain_text):
        q_choices = [questionary.Choice(title=label, value=value) for label, value in choices]
        return await questionary.select(message, choices=q_choices).ask_async()

    console.print(f"\n[bold]{message}[/bold]")
    for idx, (label, _value) in enumerate(choices, start=1):
        console.print(f"  [{idx}] {label}")
    while True:
        raw = (await asyncio.to_thread(input, "Select number (blank to cancel): ")).strip()
        if not raw:
            return None
        if raw.isdigit():
            num = int(raw)
            if 1 <= num <= len(choices):
                return choices[num - 1][1]
        console.print("[yellow]Invalid selection. Please enter a listed number.[/yellow]")


async def select_many(
    console: Console,
    message: str,
    choices: Sequence[tuple[str, str]],
    *,
    plain_text: bool = False,
) -> list[str]:
    if _can_use_questionary(console, plain_text):
        q_choices = [questionary.Choice(title=label, value=value) for label, value in choices]
        result = await questionary.checkbox(message, choices=q_choices).ask_async()
        return list(result) if result else []

    console.print(f"\n[bold]{message}[/bold]")
    for idx, (label, _value) in enumerate(choices, start=1):
        console.print(f"  [{idx}] {label}")
    raw = (await asyncio.to_thread(input, "Enter comma-separated numbers (or 'all'): ")).strip().lower()
    if raw == "all":
        return [value for _label, value in choices]
    selected: list[str] = []
    for part in raw.split(","):
        part = part.strip()
        if part.isdigit():
            num = int(part)
            if 1 <= num <= len(choices):
                selected.append(choices[num - 1][1])
    return selected


async def prompt_text(console: Console, message: str, *, default: str = "", plain_text: bool = False) -> str:
    if _can_use_questionary(console, plain_text):
        ans = await questionary.text(message, default=default).ask_async()
        return str(ans).strip() if ans is not None else ""
    prompt = f"{message} [{default}]: " if default else f"{message}: "
    raw = (await asyncio.to_thread(input, prompt)).strip()
    return raw or default


async def prompt_password(console: Console, message: str, *, plain_text: bool = False) -> str:
    if _can_use_questionary(console, plain_text):
        ans = await questionary.password(message).ask_async()
        return str(ans) if ans is not None else ""
    return await asyncio.to_thread(getpass.getpass, f"{message}: ")


async def confirm(console: Console, message: str, *, default: bool = False, plain_text: bool = False) -> bool:
    if _can_use_questionary(console, plain_text):
        ans = await questionary.confirm(message, default=default).ask_async()
        return bool(ans) if ans is not None else default
    suffix = " [Y/n]: " if default else " [y/N]: "
    raw = (await asyncio.to_thread(input, f"{message}{suffix}")).strip().lower()
    if not raw:
        return default
    return raw in {"y", "yes"}


def main_menu_choices() -> list[tuple[str, str]]:
    return [
        ("[1] Browse Google Drive", "browse"),
        ("[2] Transfer Files and Folders", "transfer_select"),
        ("[3] Transfer Entire Google Drive", "transfer_all"),
        ("[4] Transfer from Google Drive Link", "transfer_link"),
        ("[5] Transfer Queue", "queue"),
        ("[6] Transfer History", "history"),
        ("[7] Resume Interrupted Transfers", "resume"),
        ("[8] Restore Files from Telegram", "restore"),
        ("[9] Google Drive Cleanup", "cleanup"),
        ("[10] Account Management", "accounts"),
        ("[11] Transfer Settings", "settings"),
        ("[12] Speed Test and Diagnostics", "diagnostics"),
        ("[13] View Logs", "logs"),
        ("[0] Exit", "exit"),
    ]
