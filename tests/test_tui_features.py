"""TUI feature tests with a fake modem process (no audio, no air).

Run with:
    uv run --project tui --with pytest pytest tests/test_tui_features.py -q
"""

from __future__ import annotations

import asyncio
import json
import stat
import sys
import time
import zlib
from pathlib import Path

from textual.widgets import Input

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "tui"))

import droidchat  # noqa: E402

MOCK_MODEM = r'''#!/usr/bin/env python3
import json
import os
import struct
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


def read_entries():
    log = state / "tx.log"
    if not log.exists():
        return []
    result = []
    for line in log.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                result.append(json.loads(line))
            except Exception:
                pass
    return result


def log_tx(entry):
    state.mkdir(parents=True, exist_ok=True)
    with (state / "tx.log").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


args = sys.argv[1:]
if "--tx-text" in args:
    text = args[args.index("--tx-text") + 1]
    log_tx({
        "kind": "text",
        "text": text,
        "hex": text.encode("utf-8").hex(),
        "args": args,
    })
    emit({"type": "status", "msg": "transmitting"})
    emit({"type": "status", "msg": "playback complete"})
    sys.exit(0)

if "--tx-file" in args:
    path = Path(args[args.index("--tx-file") + 1])
    data = path.read_bytes()
    log_tx({
        "kind": "file",
        "hex": data.hex(),
        "bytes": len(data),
        "args": args,
    })
    emit({"type": "status", "msg": "transmitting"})
    emit({"type": "status", "msg": "playback complete"})
    sys.exit(0)

if "--listen" in args:
    state.mkdir(parents=True, exist_ok=True)
    emit({"type": "status", "msg": "listening"})
    if scenario in ("ack",):
        while True:
            time.sleep(0.02)
            entries = read_entries()
            acked_path = state / "acked"
            acked = int(acked_path.read_text()) if acked_path.exists() else 0
            while acked < len(entries):
                entry = entries[acked]
                acked += 1
                acked_path.write_text(str(acked))
                if entry.get("kind") == "text" and entry.get("text", "").startswith("ACK "):
                    continue
                payload = bytes.fromhex(entry["hex"])
                ack = f"ACK {crc16(payload):04x}"
                time.sleep(0.01)
                emit({
                    "type": "rx",
                    "payload": ack,
                    "snr": 5.0,
                    "fec_corrected": 0,
                    "bytes": len(ack),
                    "payload_hex": ack.encode().hex(),
                })
    elif scenario == "duplicate":
        while True:
            time.sleep(0.02)
            entries = read_entries()
            acks = sum(
                1 for e in entries
                if e.get("kind") == "text"
                and e.get("text", "").startswith("ACK ")
            )
            stage_path = state / "duplicate_stage"
            stage = int(stage_path.read_text()) if stage_path.exists() else 0
            if stage == 0 and acks == 0:
                stage_path.write_text("1")
                emit({
                    "type": "rx",
                    "payload": "Hi",
                    "snr": 5.0,
                    "fec_corrected": 0,
                    "bytes": 2,
                    "payload_hex": "4869",
                })
            elif stage == 1 and acks >= 1:
                stage_path.write_text("2")
                emit({
                    "type": "rx",
                    "payload": "Hi",
                    "snr": 5.0,
                    "fec_corrected": 0,
                    "bytes": 2,
                    "payload_hex": "4869",
                })
    elif scenario == "file":
        events_path = state / "file_events.jsonl"
        index_path = state / "file_index"
        while True:
            time.sleep(0.02)
            if not events_path.exists():
                continue
            events = [
                json.loads(line)
                for line in events_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            index = int(index_path.read_text()) if index_path.exists() else 0
            if index >= len(events):
                continue
            event = events[index]
            index_path.write_text(str(index + 1))
            time.sleep(0.02)
            emit(event)
    elif scenario == "strong":
        emitted_errors = False
        for _ in range(8):
            time.sleep(0.03)
            emit({
                "type": "levels",
                "state": "searching",
                "channel": None,
                "snr": None,
                "rms": -20.0,
                "peak": 0.5,
                "levels": [-20.0, -20.0, -20.0],
            })
            if not emitted_errors:
                emitted_errors = True
                emit({"type": "status", "msg": "header CRC error"})
                emit({"type": "status", "msg": "payload CRC error"})
        while True:
            time.sleep(0.1)
    elif scenario == "selftest":
        while True:
            time.sleep(0.01)
            entries = read_entries()
            echoed_path = state / "selftest_echoed"
            echoed = int(echoed_path.read_text()) if echoed_path.exists() else 0
            while echoed < len(entries):
                entry = entries[echoed]
                echoed += 1
                echoed_path.write_text(str(echoed))
                if entry.get("kind") != "text":
                    continue
                text = entry.get("text", "")
                time.sleep(0.01)
                emit({
                    "type": "rx",
                    "payload": text,
                    "snr": 4.0,
                    "fec_corrected": 0,
                    "bytes": len(text.encode("utf-8")),
                    "payload_hex": text.encode("utf-8").hex(),
                })
    else:
        while True:
            time.sleep(0.1)
sys.exit(0)
'''


def make_app(
    tmp_path: Path, scenario: str, monkeypatch, **app_kwargs
) -> tuple[droidchat.DroidChatApp, list[tuple[str, str]], Path]:
    mock = tmp_path / "mock_modem.py"
    mock.write_text(MOCK_MODEM, encoding="utf-8")
    mock.chmod(mock.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    state = tmp_path / "mock_state"
    monkeypatch.setenv("FHCSS_MODEM_BIN", str(mock))
    monkeypatch.setenv("MOCK_MODEM_STATE", str(state))
    monkeypatch.setenv("MOCK_MODEM_SCENARIO", scenario)

    app = droidchat.DroidChatApp(**app_kwargs)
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


async def wait_until(predicate, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.03)
    return predicate()


def test_cli_parser_options() -> None:
    parser = droidchat.build_parser()
    args = parser.parse_args([
        "--profile", "fast",
        "--seed", "0x1234",
        "--log-mode", "overwrite",
        "--retries", "1",
        "--ack-timeout", "2.5",
        "--gain", "0.8",
        "--pre-roll", "500",
        "--play-device", "speaker-x",
        "--record-device", "mic-y",
        "--download-dir", "/tmp/dl",
    ])
    assert args.profile == "fast"
    assert args.seed == "0x1234"
    assert args.log_mode == "overwrite"
    assert args.retries == 1
    assert args.ack_timeout == 2.5
    assert args.gain == 0.8
    assert args.pre_roll == 500
    assert args.play_device == "speaker-x"
    assert args.record_device == "mic-y"
    assert args.download_dir == "/tmp/dl"


def test_file_chunk_roundtrip_and_validation() -> None:
    packet = droidchat.build_file_chunk(
        0x12345678, 1, 3, 200, 0xDEADBEEF, "hello.bin", b"\x00\x01abc"
    )
    assert len(packet) <= droidchat.MAX_MESSAGE
    parsed = droidchat.parse_file_chunk(packet)
    assert parsed is not None
    assert parsed["transfer_id"] == 0x12345678
    assert parsed["index"] == 1
    assert parsed["chunk_count"] == 3
    assert parsed["total_size"] == 200
    assert parsed["crc32"] == 0xDEADBEEF
    assert parsed["name"] == "hello.bin"
    assert parsed["data"] == b"\x00\x01abc"

    assert droidchat.parse_file_chunk(b"FT1!short") is None
    assert droidchat.parse_file_chunk(b"XXXX" + packet[4:]) is None
    # Path-like names are rejected to prevent writes outside the download dir.
    crafted = droidchat.build_file_chunk(1, 0, 1, 1, 1, "a/b", b"x")
    assert droidchat.parse_file_chunk(crafted) is None


def test_tui_duplicate_rx_suppressed_and_acked(tmp_path: Path, monkeypatch) -> None:
    app, logs, state = make_app(tmp_path, "duplicate", monkeypatch)

    async def run() -> None:
        async with app.run_test() as pilot:
            await pilot.pause(0.1)
            assert await wait_until(
                lambda: app._duplicate_count == 1
                and len(
                    [
                        e for e in tx_entries(state)
                        if e.get("kind") == "text"
                        and e.get("text", "").startswith("ACK ")
                    ]
                )
                >= 2
            )
            assert await wait_until(lambda: not app._tx_busy)

    asyncio.run(run())
    rx_logs = [text for tag, text in logs if tag == "RX"]
    assert rx_logs == ["Hi  (SNR 5.0 dB, 2 B, RS corrected 0)"]
    assert any("duplicate RX suppressed" in text for _, text in logs)
    assert any("rx hex 4869" in text for _, text in logs)
    acks = [
        entry for entry in tx_entries(state)
        if entry.get("kind") == "text"
        and entry.get("text", "").startswith("ACK ")
    ]
    assert len(acks) >= 2
    assert all(entry["text"] == droidchat.ack_text_for(b"Hi") for entry in acks)
    assert app._rx_count == 1
    assert app._duplicate_count == 1


def test_tui_retry_count_and_random_delay(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(droidchat, "ACK_TIMEOUT_S", 0.05)
    monkeypatch.setattr(droidchat, "RETRY_DELAY_MIN_S", 0.01)
    monkeypatch.setattr(droidchat, "RETRY_DELAY_MAX_S", 0.02)
    app, logs, state = make_app(tmp_path, "noack", monkeypatch, retries=1)
    assert app.retries == 1
    assert app.max_attempts == 2

    async def run() -> None:
        async with app.run_test() as pilot:
            await pilot.pause(0.1)
            app.query_one("#msg", Input).value = "Hi"
            await pilot.press("enter")
            assert await wait_until(lambda: not app._tx_busy, timeout=5.0)
            assert await wait_until(
                lambda: any("no ACK after 2 attempts" in t for _, t in logs)
            )

    asyncio.run(run())
    entries = [e for e in tx_entries(state) if e.get("kind") == "text"]
    assert len(entries) == 2
    assert all(entry["text"] == "Hi" for entry in entries)
    assert any("TX retry 2/2" in text for _, text in logs)
    assert any("waiting " in text for _, text in logs)
    assert app._retry_count == 1


def test_tui_mismatch_hint_and_level_warning(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(droidchat, "MISMATCH_HINT_DELAY_S", 0.05)
    app, logs, state = make_app(
        tmp_path, "strong", monkeypatch, profile="fast", seed="0x1234"
    )

    async def run() -> None:
        async with app.run_test() as pilot:
            await pilot.pause(0.1)
            assert await wait_until(
                lambda: any("mismatch hint: strong audio" in t for _, t in logs)
                and any("header CRC error" in t and "mismatch hint" in t for _, t in logs)
                and any("payload CRC error" in t and "mismatch hint" in t for _, t in logs)
                and any("level warning" in t for _, t in logs)
            )

    asyncio.run(run())
    strong_hints = [t for _, t in logs if "mismatch hint: strong audio" in t]
    assert strong_hints and "fast" in strong_hints[0] and "0x1234" in strong_hints[0]
    assert any("level warning: input peak" in t for _, t in logs)


def test_tui_settings_dialog_updates_profile_and_audio(
    tmp_path: Path, monkeypatch
) -> None:
    app, logs, state = make_app(tmp_path, "ack", monkeypatch)
    download_dir = tmp_path / "downloads"

    async def run() -> None:
        async with app.run_test() as pilot:
            await pilot.pause(0.1)
            await pilot.press("ctrl+p")
            await pilot.pause(0.1)
            values = {
                "settings-profile": "fast",
                "settings-seed": "0x1234",
                "settings-retries": "1",
                "settings-ack-timeout": "2.5",
                "settings-gain": "0.8",
                "settings-pre-roll-ms": "500",
                "settings-play-device": "speaker-x",
                "settings-record-device": "mic-y",
                "settings-log-mode": "overwrite",
                "settings-download-dir": str(download_dir),
            }
            for widget_id, value in values.items():
                inp = app.screen.query_one(f"#{widget_id}", Input)
                inp.value = value
            app.screen.query_one("#settings-profile", Input).focus()
            await pilot.press("enter")
            assert await wait_until(lambda: app.profile == "fast")
            assert await wait_until(
                lambda: any("settings updated" in t for _, t in logs)
            )
            title = app.query_one("#title")
            assert "[fast]" in str(title.content)
            levels_title = app.query_one("#levels-title")
            assert "656.25 to 5156.25 Hz" in str(levels_title.content)
            await pilot.pause(0.1)
            app.query_one("#msg", Input).value = "Hi"
            await pilot.press("enter")
            assert await wait_until(lambda: not app._tx_busy)
            assert await wait_until(
                lambda: any("ACK received" in t for _, t in logs)
            )

    asyncio.run(run())
    assert app.seed == "0x1234"
    assert app.retries == 1 and app.max_attempts == 2
    assert app.ack_timeout_s == 2.5
    assert app.gain == 0.8
    assert app.pre_roll_ms == 500
    assert app.play_device == "speaker-x"
    assert app.record_device == "mic-y"
    assert app.log_mode == "overwrite"
    assert app.download_dir == download_dir
    entries = [e for e in tx_entries(state) if e.get("kind") == "text" and e.get("text") == "Hi"]
    assert entries
    args = entries[0]["args"]
    assert args[args.index("--profile") + 1] == "fast"
    assert args[args.index("--seed") + 1] == "0x1234"
    assert args[args.index("--gain") + 1] == "0.8"
    assert args[args.index("--pre-roll") + 1] == "500"
    assert args[args.index("--play-device") + 1] == "speaker-x"
    assert args[args.index("--record-device") + 1] == "mic-y"


def test_tui_file_send_chunks_and_ack(tmp_path: Path, monkeypatch) -> None:
    app, logs, state = make_app(tmp_path, "ack", monkeypatch)
    data = bytes((i * 7 + 3) % 256 for i in range(150))
    source = tmp_path / "sample.bin"
    source.write_bytes(data)

    async def run() -> None:
        async with app.run_test() as pilot:
            await pilot.pause(0.1)
            await pilot.press("ctrl+f")
            await pilot.pause(0.1)
            app.screen.query_one("#file-input", Input).value = str(source)
            await pilot.press("enter")
            assert await wait_until(
                lambda: any("file TX complete" in t for _, t in logs),
                timeout=8.0,
            )
            assert await wait_until(lambda: not app._transfer_busy)

    asyncio.run(run())
    file_entries = [e for e in tx_entries(state) if e.get("kind") == "file"]
    assert len(file_entries) == 3
    parsed = [droidchat.parse_file_chunk(bytes.fromhex(e["hex"])) for e in file_entries]
    assert all(chunk is not None for chunk in parsed)
    chunks = [chunk for chunk in parsed if chunk is not None]
    assert [c["index"] for c in chunks] == [0, 1, 2]
    assert all(c["chunk_count"] == 3 and c["name"] == "sample.bin" for c in chunks)
    assert all(c["transfer_id"] == chunks[0]["transfer_id"] for c in chunks)
    assert all(c["total_size"] == len(data) for c in chunks)
    assert all(c["crc32"] == (zlib.crc32(data) & 0xFFFFFFFF) for c in chunks)
    rebuilt = b"".join(c["data"] for c in chunks)
    assert rebuilt == data
    assert sum(1 for _, t in logs if "ACK received" in t) == 3
    assert sum(1 for _, t in logs if "file TX progress" in t) == 3
    assert any("tx hex " in t for _, t in logs)


def test_tui_file_receive_reassemble_and_save(tmp_path: Path, monkeypatch) -> None:
    download_dir = tmp_path / "downloads"
    data = bytes((i * 11 + 5) % 256 for i in range(135))
    name = "received.bin"
    crc = zlib.crc32(data) & 0xFFFFFFFF
    tid = 0x01020304
    count = 3
    packets = [
        droidchat.build_file_chunk(
            tid, idx, count, len(data), crc, name,
            data[idx * droidchat.FILE_CHUNK_SIZE : (idx + 1) * droidchat.FILE_CHUNK_SIZE],
        )
        for idx in range(count)
    ]
    state_dir = tmp_path / "mock_state"
    state_dir.mkdir(parents=True, exist_ok=True)
    events = [
        {
            "type": "rx",
            "payload": "",
            "payload_hex": packet.hex(),
            "bytes": len(packet),
            "snr": 6.0,
            "fec_corrected": 0,
        }
        for packet in packets
    ]
    (state_dir / "file_events.jsonl").write_text(
        "\n".join(json.dumps(event) for event in events) + "\n",
        encoding="utf-8",
    )
    app, logs, state = make_app(
        tmp_path, "file", monkeypatch, download_dir=str(download_dir)
    )

    async def run() -> None:
        async with app.run_test() as pilot:
            await pilot.pause(0.1)
            target = download_dir / name
            assert await wait_until(lambda: target.exists(), timeout=8.0)
            assert await wait_until(lambda: not app._tx_busy)

    asyncio.run(run())
    assert (download_dir / name).read_bytes() == data
    assert any("file saved:" in t for _, t in logs)
    acks = [
        e for e in tx_entries(state)
        if e.get("kind") == "text" and e.get("text", "").startswith("ACK ")
    ]
    assert len(acks) == count
    assert any("chunk 3/3" in t for _, t in logs)


def test_tui_save_last_rx_and_log_modes_hex(tmp_path: Path, monkeypatch) -> None:
    live_log = tmp_path / "live.log"
    live_log.write_text("OLD-CONTENT\n", encoding="utf-8")
    saved_rx = tmp_path / "last.bin"
    app, logs, state = make_app(
        tmp_path,
        "duplicate",
        monkeypatch,
        log_file=str(live_log),
        log_mode="overwrite",
    )

    async def run() -> None:
        async with app.run_test() as pilot:
            await pilot.pause(0.1)
            assert await wait_until(
                lambda: app._last_rx is not None
                and app._duplicate_count == 1
                and not app._tx_busy
            )
            await pilot.press("ctrl+r")
            await pilot.pause(0.1)
            inp = app.screen.query_one("#rx-save-input", Input)
            inp.value = str(saved_rx)
            await pilot.press("enter")
            assert await wait_until(lambda: saved_rx.exists())

    asyncio.run(run())
    assert saved_rx.read_bytes() == b"Hi"
    text = live_log.read_text(encoding="utf-8")
    assert "OLD-CONTENT" not in text
    assert "rx hex 4869" in text
    assert "tx hex " in text
    assert any("RX payload saved" in t for _, t in logs)


def test_tui_log_append_mode(tmp_path: Path, monkeypatch) -> None:
    live_log = tmp_path / "append.log"
    live_log.write_text("KEEP-ME\n", encoding="utf-8")
    app, logs, state = make_app(
        tmp_path, "ack", monkeypatch, log_file=str(live_log), log_mode="append"
    )

    async def run() -> None:
        async with app.run_test() as pilot:
            await pilot.pause(0.1)

    asyncio.run(run())
    text = live_log.read_text(encoding="utf-8")
    assert text.startswith("KEEP-ME\n")
    assert "logging to" in text and "(append)" in text


def test_tui_self_test_current_and_all_profiles(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(droidchat, "SELFTEST_SETTLE_S", 0.02)
    monkeypatch.setattr(droidchat, "SELFTEST_RX_GRACE_S", 0.5)
    app, logs, state = make_app(tmp_path, "selftest", monkeypatch, profile="fast")

    async def run() -> None:
        async with app.run_test() as pilot:
            await pilot.pause(0.1)
            await pilot.press("ctrl+t")
            await pilot.pause(0.1)
            app.screen.query_one("#selftest-scope", Input).value = "current"
            app.screen.query_one("#selftest-trials", Input).value = "2"
            app.screen.query_one("#selftest-scope", Input).focus()
            await pilot.press("enter")
            assert await wait_until(
                lambda: any("self-test complete:" in t for _, t in logs),
                timeout=6.0,
            )
            assert any("self-test [fast] result: 2/2 passed" in t for _, t in logs)
            assert not app._selftest_running
            await pilot.pause(0.1)
            await pilot.press("ctrl+t")
            await pilot.pause(0.1)
            app.screen.query_one("#selftest-scope", Input).value = "all"
            app.screen.query_one("#selftest-trials", Input).value = "1"
            app.screen.query_one("#selftest-scope", Input).focus()
            await pilot.press("enter")
            assert await wait_until(
                lambda: any(
                    "self-test complete: standard 1/1, fast 1/1, robust 1/1"
                    in t
                    for _, t in logs
                ),
                timeout=8.0,
            )

    asyncio.run(run())
    assert any("self-test complete: standard 1/1, fast 1/1, robust 1/1" in t for _, t in logs)
    assert any("self-test [robust] result: 1/1 passed" in t for _, t in logs)
