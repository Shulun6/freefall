"""Opt-in pre-dispatch refusal recovery for Drive mode (FREEFALL_DRIVE_RECOVERY=1)."""

import asyncio

import pytest

from freefall.server.dispatch import DRIVE_RECOVERY_HINTS, recoverable
from test_background_recovery import (
    ack,
    as_brain_host,
    client,
    planner,
    refuse,
    send,
    until,
)


def test_drive_recovery_opt_in_table(monkeypatch):
    monkeypatch.delenv("FREEFALL_DRIVE_RECOVERY", raising=False)
    for code in DRIVE_RECOVERY_HINTS:
        assert recoverable(code, "drive") is None

    monkeypatch.setenv("FREEFALL_DRIVE_RECOVERY", "1")
    for code, hint in DRIVE_RECOVERY_HINTS.items():
        assert recoverable(code, "drive") == hint
        assert recoverable(f"{code}: extra details", "drive") == hint

    # Safety denials, occlusion, post failures, and unknown errors must still fail closed.
    for code in (
        "deny",
        "off_target_window: blocked by another app's window",
        "off_target_app",
        "background_focus: focusing would steal the foreground",
        "target_changed",
        "open_failed",
        "something_unknown",
        "",
        None,
    ):
        assert recoverable(code, "drive") is None
    # Guide mode never recovers even when drive recovery is enabled.
    assert recoverable("no_target_app", "guide") is None


@pytest.mark.parametrize(
    "error",
    ["no_target_app", "open_not_found: Foo", "element_disabled: Save", "off_target_element: #3"],
)
def test_drive_mode_recovers_pre_dispatch_refusal_when_opted_in(monkeypatch, error):
    monkeypatch.setenv("FREEFALL_DRIVE_RECOVERY", "1")
    as_brain_host(monkeypatch, "macos")
    seen = []
    planner(monkeypatch, [["press cmd+l"], ['done "recovered"']], seen)

    async def run():
        async with client("drive", platform="macos", drive_consent=True) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            await send(ws, "input.text.append", text="click the button")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            await refuse(ws, c, error)
            done_cmd = (await until(ws, "computer.commands"))["cmds"][0]
            assert done_cmd["line"] == 'done "recovered"'
            await ack(ws, done_cmd)
            done = await until(ws, "task.updated", state="done")
            assert done["state"] == "done"

    asyncio.run(run())
    assert len(seen) == 2


def test_drive_mode_still_stops_on_non_whitelisted_refusal(monkeypatch):
    monkeypatch.setenv("FREEFALL_DRIVE_RECOVERY", "1")
    as_brain_host(monkeypatch, "macos")
    seen = []
    planner(monkeypatch, [["press cmd+l"], ['done "should not run"']], seen)

    async def run():
        async with client("drive", platform="macos", drive_consent=True) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            await send(ws, "input.text.append", text="click the button")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            await refuse(ws, c, "off_target_window: blocked by another app's window")
            await until(ws, "task.updated", state="stopped")

    asyncio.run(run())
    assert len(seen) == 1
