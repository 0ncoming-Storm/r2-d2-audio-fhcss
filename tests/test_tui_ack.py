"""TUI ACK/retry tests with a fake modem process (no audio, no air).

Run with:
    uv run --project tui --with pytest pytest tests/test_tui_ack.py -q
"""

from __future__ import annotations

import asyncio
import json
import os
import stat
import sys
import time
from pathlib import Path

from textual.widgets import Input

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "tui"))

import droidchat  # noqa: E402

MOCK_MODEM = r'''#!/usr/bin/env python3
import json
import os
import sys
import time
from pathlib import Path

state = Path(os.environ["MOCK_MODEM_STATE"])
scenario = os.environ.get("MOCK_MODEM_SCENARIO", "ack")


def crc16(data):
    crc = 0xFFFF
    for byte in data:
        crc ^= (byte << 8) & 0xFFFF
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) & 0xFFFF) ^ 0x1021
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


def emit(event):
    print(json.dumps(event), flush=True)


args = sys.argv[1:]
if "--tx-text" in args:
    text = args[args.index("--tx-text") + 1]
    state.mkdir(parents=True, exist_ok=True)
    with (state / "tx.log").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"text": text}) + "\n")
    emit({"type": "status", "msg": "transmitting"})
    emit({"type": "status", "msg": "playback complete"})
    sys.exit(0)

if "--listen" in args:
    state.mkdir(parents=True, exist_ok=True)
    emit({"type": "status", "msg": "listening"})
    if scenario == "ack":
        log = state / "tx.log"
        acked_path = state / "acked"
        if log.exists():
            lines = [line for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
            acked = int(acked_path.read_text()) if acked_path.exists() else 0
            if len(lines) > acked:
                body = json.loads(lines[acked])["text"].encode()
                ack = f"ACK {crc16(body):04x}"
                acked_path.write_text(str(len(lines)))
                time.sleep(0.05)
                emit({
                    "type": "rx",
                    "payload": ack,
                    "snr": 5.0,
                    "fec_corrected": 0,
                    "bytes": len(ack),
                    "payload_hex": ack.encode().hex(),
                })
    elif scenario == "receive":
        marker = state / "rx.sent"
        if not marker.exists():
            marker.write_text("1")
            time.sleep(0.05)
            payload = "Hi"
            emit({
                "type": "rx",
                "payload": payload,
                "snr": 5.0,
                "fec_corrected": 0,
                "bytes": len(payload),
                "payload_hex": payload.encode().hex(),
            })
    while True:
        time.sleep(0.1)
sys.exit(0)
'''


def make_app(tmp_path: Path, scenario: str, monkeypatch) -> tuple[droidchat.DroidChatApp, list[tuple[str, str]], Path]:
    mock = tmp_path / "mock_modem.py"
    mock.write_text(MOCK_MODEM, encoding="utf-8")
    mock.chmod(mock.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    state = tmp_path / "mock_state"
    monkeypatch.setenv("FHCSS_MODEM_BIN", str(mock))
    monkeypatch.setenv("MOCK_MODEM_STATE", str(state))
    monkeypatch.setenv("MOCK_MODEM_SCENARIO", scenario)

    app = droidchat.DroidChatApp()
    logs: list[tuple[str, str]] = []
    original_log = app._log

    def capture(tag: str, text: str) -> None:
        logs.append((tag, text))
        original_log(tag, text)

    app._log = capture  # type: ignore[method-assign]
    return app, logs, state


def tx_entries(state: Path) -> list[dict]:
    log = state / "tx.log"
    if not log.exists():
        return []
    return [
        json.loads(line)
        for line in log.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


async def wait_until(predicate, timeout: float = 4.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.05)
    return predicate()


def test_crc16_known_vector() -> None:
    assert droidchat.crc16(b"123456789") == 0x29B1
    assert droidchat.ack_text_for(b"Hi").startswith("ACK ")


def test_tui_waits_for_ack(tmp_path: Path, monkeypatch) -> None:
    app, logs, state = make_app(tmp_path, "ack", monkeypatch)

    async def run() -> None:
        async with app.run_test() as pilot:
            await pilot.pause(0.1)
            app.query_one("#msg", Input).value = "Hi"
            await pilot.press("enter")
            assert await wait_until(lambda: not app._tx_busy)
            assert await wait_until(
                lambda: any("ACK received" in text for _, text in logs)
            )

    asyncio.run(run())
    entries = tx_entries(state)
    assert len(entries) == 1
    assert entries[0]["text"] == "Hi"
    assert any(
        tag == "STATS" and "ACK received" in text for tag, text in logs
    )
    assert not any("retry" in text for _, text in logs)


def test_tui_retries_without_ack(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(droidchat, "ACK_TIMEOUT_S", 0.15)
    app, logs, state = make_app(tmp_path, "noack", monkeypatch)

    async def run() -> None:
        async with app.run_test() as pilot:
            await pilot.pause(0.1)
            app.query_one("#msg", Input).value = "Hi"
            await pilot.press("enter")
            assert await wait_until(lambda: not app._tx_busy, timeout=6.0)
            assert await wait_until(
                lambda: any("no ACK after" in text for _, text in logs)
            )

    asyncio.run(run())
    entries = tx_entries(state)
    assert len(entries) == 3
    assert [entry["text"] for entry in entries] == ["Hi", "Hi", "Hi"]
    assert any("TX retry 2/3" in text for _, text in logs)
    assert any("TX retry 3/3" in text for _, text in logs)


def test_tui_acks_received_message(tmp_path: Path, monkeypatch) -> None:
    app, logs, state = make_app(tmp_path, "receive", monkeypatch)

    async def run() -> None:
        async with app.run_test() as pilot:
            await pilot.pause(0.1)
            assert await wait_until(lambda: len(tx_entries(state)) >= 1)
            assert await wait_until(lambda: not app._tx_busy)
            assert await wait_until(
                lambda: any("ACK sent" in text for _, text in logs)
            )

    asyncio.run(run())
    entries = tx_entries(state)
    assert len(entries) == 1
    assert entries[0]["text"] == droidchat.ack_text_for(b"Hi")
    assert any(tag == "RX" and "Hi" in text for tag, text in logs)
