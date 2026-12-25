"""Regression tests for async questionary prompts inside a running event loop."""

from __future__ import annotations

from unittest.mock import patch

import questionary
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.console import Console

from drive2telegram.ui import menus


async def test_select_option_works_inside_running_event_loop() -> None:
    console = Console(force_terminal=True)
    orig_select = questionary.select

    with create_pipe_input() as pipe_input:
        pipe_input.send_text("\r")

        def _fake_select(*args, **kwargs):
            kwargs["input"] = pipe_input
            kwargs["output"] = DummyOutput()
            return orig_select(*args, **kwargs)

        with patch("drive2telegram.ui.menus.questionary.select", side_effect=_fake_select):
            choice = await menus.select_option(
                console,
                "Pick one",
                [("First", "one"), ("Second", "two")],
            )
    assert choice == "one"


async def test_plain_text_fallback_select_option(monkeypatch) -> None:
    console = Console(force_terminal=False)
    monkeypatch.setattr("builtins.input", lambda _prompt="": "2")
    choice = await menus.select_option(
        console,
        "Pick one",
        [("First", "one"), ("Second", "two")],
        plain_text=True,
    )
    assert choice == "two"
