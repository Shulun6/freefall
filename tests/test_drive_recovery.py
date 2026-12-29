"""Opt-in pre-dispatch refusal recovery for Drive mode (FREEFALL_DRIVE_RECOVERY=1)."""

import asyncio

import pytest

from freefall.server.dispatch import DRIVE_MAX_RECOVERIES, DRIVE_RECOVERY_HINTS, recoverable
from freefall.telemetry import Telemetry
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

    # Safety denials, non-whitelisted refusals, post failures, and unknown errors must still fail closed.
    for code in (
        "deny",
        "off_target_app",
        "background_focus: focusing would steal the foreground",
        "target_changed",
        "open_failed",
        "open_timeout",
        "copy_failed",
        "something_unknown",
        "",
        None,
    ):
        assert recoverable(code, "drive") is None
    # Guide mode never recovers even when drive recovery is enabled.
    assert recoverable("no_target_app", "guide") is None
    assert recoverable("off_target_window", "guide") is None


@pytest.mark.parametrize(
    "error",
    [
        "no_target_app",
        "open_not_found: Foo",
        "element_disabled: Save",
        "off_target_element: #3",
        "off_target_window: blocked by another app's window",
    ],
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


def test_drive_mode_allows_up_to_five_consecutive_recoveries_then_stops(monkeypatch):
    assert DRIVE_MAX_RECOVERIES == 5
    monkeypatch.setenv("FREEFALL_DRIVE_RECOVERY", "1")
    as_brain_host(monkeypatch, "macos")

    # 5 consecutive off_target_window refusals all recover and turn 6 finishes.
    seen_ok = []
    planner(
        monkeypatch,
        [[f"scroll {20 + i * 15} 40 0 -120"] for i in range(DRIVE_MAX_RECOVERIES)] + [['done "ok"']],
        seen_ok,
    )

    async def run_ok():
        async with client("drive", platform="macos", drive_consent=True) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            s.cfg.max_turns = 20
            await send(ws, "input.text.append", text="find section 5 in the document")
            for _ in range(DRIVE_MAX_RECOVERIES):
                c = (await until(ws, "computer.commands"))["cmds"][0]
                await refuse(ws, c, "off_target_window: outside window")
            done_cmd = (await until(ws, "computer.commands"))["cmds"][0]
            assert done_cmd["line"] == 'done "ok"'
            await ack(ws, done_cmd)
            done = await until(ws, "task.updated", state="done")
            assert done["state"] == "done"

    asyncio.run(run_ok())
    assert len(seen_ok) == DRIVE_MAX_RECOVERIES + 1

    # A 6th consecutive refusal exceeds DRIVE_MAX_RECOVERIES and stops the task.
    seen_stop = []
    planner(
        monkeypatch,
        [[f"scroll {20 + i * 15} 40 0 -120"] for i in range(DRIVE_MAX_RECOVERIES + 2)],
        seen_stop,
    )

    async def run_stop():
        async with client("drive", platform="macos", drive_consent=True) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            s.cfg.max_turns = 20
            await send(ws, "input.text.append", text="find section 5 in the document")
            for _ in range(DRIVE_MAX_RECOVERIES + 1):
                c = (await until(ws, "computer.commands"))["cmds"][0]
                await refuse(ws, c, "off_target_window: outside window")
            await until(ws, "task.updated", state="stopped")

    asyncio.run(run_stop())
    assert len(seen_stop) == DRIVE_MAX_RECOVERIES + 1


def _read_timing_events(runs_dir):
    import json

    out = []
    for p in sorted(runs_dir.glob("*.jsonl")):
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            ev = json.loads(line)
            if ev.get("type") == "timing":
                out.append(ev)
    return out


def test_drive_mode_still_stops_on_non_whitelisted_refusal(monkeypatch, tmp_path):
    monkeypatch.setenv("FREEFALL_DRIVE_RECOVERY", "1")
    as_brain_host(monkeypatch, "macos")
    seen = []
    planner(monkeypatch, [["press cmd+l"], ['done "should not run"']], seen)

    async def run():
        async with client("drive", platform="macos", drive_consent=True) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            s.cfg.runs_dir = tmp_path
            s.telemetry = Telemetry(tmp_path, s.clock, session_id=s.id)
            await send(ws, "input.text.append", text="click the button")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            await send(
                ws,
                "computer.command.results",
                results=[
                    {
                        "cmd_id": c["cmd_id"],
                        "at": 1,
                        "ok": False,
                        "error": "off_target_app: Private mode inserts only into Doubao",
                        "observed": {"via": "none", "pre_dispatch_refusal": True},
                    }
                ],
            )
            await until(ws, "task.updated", state="stopped")

    asyncio.run(run())
    assert len(seen) == 1
    timings = _read_timing_events(tmp_path)
    assert timings and timings[0]["extra"]["via"] == "none"
    assert timings[0]["extra"]["input_emitted"] is False
    assert timings[0]["extra"]["pre_dispatch_refusal"] is True


def test_wire_sink_structured_input_emitted_contract(monkeypatch, tmp_path):
    """Only client replies explicitly proving via=='none' AND pre_dispatch_refusal==True
    record input_emitted=False. Side-effect failures (open_timeout, copy_failed, bare via=='none'
    without pre_dispatch_refusal, via=='hid-events', or missing via) MUST fail closed."""
    as_brain_host(monkeypatch, "macos")
    seen = []
    planner(monkeypatch, [["press cmd+l"]], seen)

    async def run_with_obs(observed, error, sub):
        run_dir = tmp_path / sub
        run_dir.mkdir(parents=True, exist_ok=True)
        async with client("drive", platform="macos", drive_consent=True) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            s.cfg.runs_dir = run_dir
            s.telemetry = Telemetry(run_dir, s.clock, session_id=s.id)
            await send(ws, "input.text.append", text="press shortcut")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            result_item = {"cmd_id": c["cmd_id"], "at": 1, "ok": False, "error": error}
            if observed is not None:
                result_item["observed"] = observed
            await send(ws, "computer.command.results", results=[result_item])
            await until(ws, "task.updated", state="stopped")
        return _read_timing_events(run_dir)[0]["extra"]

    pre_dispatch = asyncio.run(
        run_with_obs({"via": "none", "pre_dispatch_refusal": True}, "off_target_window: blocked", "pdr")
    )
    assert pre_dispatch["via"] == "none"
    assert pre_dispatch["input_emitted"] is False
    assert pre_dispatch["pre_dispatch_refusal"] is True

    # Bare via="none" without pre_dispatch_refusal (e.g. legacy open_timeout / copy_failed) fails closed!
    bare_none = asyncio.run(run_with_obs({"via": "none"}, "open_timeout", "bare_none"))
    assert bare_none["via"] == "none"
    assert "input_emitted" not in bare_none
    assert bare_none["pre_dispatch_refusal"] is False

    # Workspace timeout & clipboard failure fail closed!
    open_to = asyncio.run(run_with_obs({"via": "workspace"}, "open_timeout", "open_to"))
    assert open_to["via"] == "workspace"
    assert "input_emitted" not in open_to
    assert open_to["pre_dispatch_refusal"] is False

    copy_fail = asyncio.run(run_with_obs({"via": "clipboard"}, "copy_failed", "copy_fail"))
    assert copy_fail["via"] == "clipboard"
    assert "input_emitted" not in copy_fail
    assert copy_fail["pre_dispatch_refusal"] is False

    hid_fail = asyncio.run(run_with_obs({"via": "hid-events"}, "post_failed", "hid"))
    assert hid_fail["via"] == "hid-events"
    assert "input_emitted" not in hid_fail
    assert hid_fail["pre_dispatch_refusal"] is False

    no_via = asyncio.run(run_with_obs(None, "no acknowledgement", "novia"))
    assert "via" not in no_via
    assert "input_emitted" not in no_via
    assert no_via["pre_dispatch_refusal"] is False
