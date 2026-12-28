#!/usr/bin/env python3
"""DroidChat: Textual chat client for the FH-CSS acoustic modem.

Runs `fhcss_modem --listen --json` as a subprocess, shows received and
transmitted messages in a scrolling log, displays live receiver state and
per-band microphone levels, and plays outgoing messages through PulseAudio.
The listener is stopped while transmitting (half-duplex squelch).  Each
received message is answered with an ACK frame carrying its payload CRC16;
the sender waits for that ACK and retries up to three times if it is missing.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import re
import shutil
import struct
import sys
import tempfile
import time
import zlib
from pathlib import Path
from typing import Any, Optional

from rich.markup import escape
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Input, RichLog, Static

APP_TITLE = "DroidChat"
DEFAULT_SEED = "0xACE1"
DEFAULT_PROFILE = "standard"
MAX_MESSAGE = 128

PROFILES = {
    "standard": {
        "symbol_ms": 32.0,
        "base_hz": 625.0,
        "width_hz": 1000.0,
        "ack_timeout_s": 9.0,
        "raw_bitrate": 125.0,
    },
    "fast": {
        "symbol_ms": 1024.0 / 48.0,
        "base_hz": 656.25,
        "width_hz": 1500.0,
        "ack_timeout_s": 7.0,
        "raw_bitrate": 187.5,
    },
    "robust": {
        "symbol_ms": 64.0,
        "base_hz": 625.0,
        "width_hz": 500.0,
        "ack_timeout_s": 14.0,
        "raw_bitrate": 62.5,
    },
}

# Frame format constants from fhcss_types.ads / fhcss_framing.adb.
PREAMBLE_SYMBOLS = 32
SFD_SYMBOLS = 2
HEADER_SYMBOLS = 4
HEADER_REPETITIONS = 3
HEADER_WIRE_SYMBOLS = HEADER_SYMBOLS * HEADER_REPETITIONS
RS_PARITY = 32
SYMBOL_MS = 32
BAND_COUNT = 3
BAND_BASE_HZ = 625
BAND_WIDTH_HZ = 1000
METER_WIDTH = 24
METER_MIN_DB = -90.0
ACK_TIMEOUT_S = 9.0
DEFAULT_RETRIES = 2  # Retries after the first attempt (3 attempts total).
MAX_TX_ATTEMPTS = 3  # Kept for compatibility; the app uses retries + 1.
DEFAULT_GAIN = 1.0
DEFAULT_PRE_ROLL_MS = 2000
DEFAULT_LOG_MODE = "append"
DUP_WINDOW_S = 30.0
STRONG_RMS_DB = -42.0
STRONG_PEAK_DB = -32.0
STRONG_BAND_DB = -38.0
MISMATCH_HINT_DELAY_S = 2.5
RETRY_DELAY_MIN_S = 0.25
RETRY_DELAY_MAX_S = 0.75
SELFTEST_SETTLE_S = 1.0
SELFTEST_RX_GRACE_S = 2.5
FILE_MAGIC = b"FT1!"
FILE_CHUNK_SIZE = 64
FILE_NAME_MAX = 32
MAX_FILE_BYTES = 256 * 1024
FILE_HEADER_FMT = "!4sIHHIIB"
FILE_HEADER_SIZE = struct.calcsize(FILE_HEADER_FMT)
ACK_RE = re.compile(r"ACK [0-9a-f]{4}")

STATE_LABELS = {
    "searching": "searching",
    "locked": "locked, reading header",
    "header": "receiving header",
    "payload": "receiving payload",
    "tx": "TX (mic off)",
}


def find_modem_bin() -> str:
    """Locate the fhcss_modem binary for development and frozen builds."""
    env = os.environ.get("FHCSS_MODEM_BIN")
    if env:
        p = Path(env).expanduser()
        if p.is_file():
            return str(p)
        raise FileNotFoundError(f"FHCSS_MODEM_BIN does not point to a file: {env}")

    exe_dir = Path(sys.executable).resolve().parent
    candidates = [
        exe_dir / "fhcss_modem",
        exe_dir / "bin" / "fhcss_modem",
        exe_dir.parent / "bin" / "fhcss_modem",
    ]
    if getattr(sys, "frozen", False):
        # PyInstaller onefile: sys.executable is the exe path next to the modem.
        candidates = [exe_dir / "fhcss_modem", exe_dir.parent / "bin" / "fhcss_modem"]

    script_dir = Path(__file__).resolve().parent
    candidates += [
        script_dir.parent / "bin" / "fhcss_modem",
        script_dir.parent.parent / "bin" / "fhcss_modem",
    ]

    for cand in candidates:
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)

    found = shutil.which("fhcss_modem")
    if found:
        return found
    raise FileNotFoundError(
        "fhcss_modem binary not found. Set FHCSS_MODEM_BIN or put it next to "
        "droidchat or in ../bin/."
    )


def normalize_profile(text: str) -> str:
    """Validate a profile name; accept 'slow' as an alias for 'robust'."""
    name = text.strip().lower()
    if name == "slow":
        name = "robust"
    if name not in PROFILES:
        raise ValueError("profile must be standard, fast, or robust")
    return name


def normalize_seed(text: str) -> str:
    """Validate a seed (decimal or 0x hex) and return it as 0x%04X."""
    s = text.strip()
    if not s:
        raise ValueError("seed is empty")
    if s.lower().startswith("0x"):
        digits = s[2:]
        if not digits or not re.fullmatch(r"[0-9a-fA-F]{1,4}", digits):
            raise ValueError("hex seed must have 1 to 4 digits")
        value = int(digits, 16)
    else:
        if not re.fullmatch(r"[0-9]{1,5}", s):
            raise ValueError("seed must be decimal or 0x hex")
        value = int(s, 10)
    if value < 0 or value > 0xFFFF:
        raise ValueError("seed must be between 0 and 65535 (0x0000..0xFFFF)")
    return f"0x{value:04X}"


def crc16(data: bytes) -> int:
    """CRC16-CCITT matching fhcss_crc.adb (init 0xFFFF, poly 0x1021)."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) & 0xFFFF) ^ 0x1021
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


def ack_text_for(payload: bytes) -> str:
    return f"ACK {crc16(payload):04x}"


def is_ack_text(text: str) -> bool:
    return ACK_RE.fullmatch(text) is not None


def _fmt_hz(value: float) -> str:
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def band_label(index: int, profile: str = DEFAULT_PROFILE) -> str:
    spec = PROFILES[profile]
    lo = spec["base_hz"] + spec["width_hz"] * index
    hi = lo + spec["width_hz"]
    return f"{_fmt_hz(lo).rjust(4)}-{_fmt_hz(hi)} Hz"


def profile_band_range(profile: str) -> str:
    spec = PROFILES[profile]
    lo = spec["base_hz"]
    hi = lo + BAND_COUNT * spec["width_hz"]
    return f"{_fmt_hz(lo)} to {_fmt_hz(hi)} Hz"


def parse_int_value(text: str, name: str, low: int, high: int) -> int:
    s = text.strip()
    if not re.fullmatch(r"[+-]?[0-9]+", s):
        raise ValueError(f"{name} must be an integer")
    value = int(s, 10)
    if value < low or value > high:
        raise ValueError(f"{name} must be between {low} and {high}")
    return value


def parse_float_value(
    text: str, name: str, low: float, high: float
) -> float:
    s = text.strip()
    if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", s):
        raise ValueError(f"{name} must be a number")
    value = float(s)
    if value < low or value > high:
        raise ValueError(f"{name} must be between {low:g} and {high:g}")
    return value


def build_file_chunk(
    transfer_id: int,
    index: int,
    chunk_count: int,
    total_size: int,
    crc32_value: int,
    filename: str,
    data: bytes,
) -> bytes:
    """Build one file-transfer modem payload (header + name + <=64 B data)."""
    name = filename.encode("utf-8")
    header = struct.pack(
        FILE_HEADER_FMT,
        FILE_MAGIC,
        transfer_id & 0xFFFFFFFF,
        index,
        chunk_count,
        total_size,
        crc32_value & 0xFFFFFFFF,
        len(name),
    )
    packet = header + name + data
    if len(packet) > MAX_MESSAGE:
        raise ValueError("file chunk exceeds modem payload limit")
    return packet


def parse_file_chunk(payload: bytes) -> Optional[dict[str, Any]]:
    """Parse a file-transfer payload; return None when it is not valid."""
    if len(payload) < FILE_HEADER_SIZE or not payload.startswith(FILE_MAGIC):
        return None
    (
        magic,
        transfer_id,
        index,
        chunk_count,
        total_size,
        crc32_value,
        name_len,
    ) = struct.unpack(FILE_HEADER_FMT, payload[:FILE_HEADER_SIZE])
    if magic != FILE_MAGIC or chunk_count < 1 or index >= chunk_count:
        return None
    if name_len < 1 or name_len > FILE_NAME_MAX:
        return None
    if total_size > MAX_FILE_BYTES:
        return None
    if len(payload) < FILE_HEADER_SIZE + name_len:
        return None
    name_bytes = payload[FILE_HEADER_SIZE : FILE_HEADER_SIZE + name_len]
    try:
        name = name_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if not name or name in (".", "..") or Path(name).name != name:
        return None
    data = payload[FILE_HEADER_SIZE + name_len :]
    if len(data) > FILE_CHUNK_SIZE:
        return None
    return {
        "transfer_id": transfer_id,
        "index": index,
        "chunk_count": chunk_count,
        "total_size": total_size,
        "crc32": crc32_value,
        "name": name,
        "data": data,
    }


def unique_download_path(directory: Path, name: str) -> Path:
    target = directory / name
    if not target.exists():
        return target
    stem = target.stem
    suffix = target.suffix
    for index in range(1, 10000):
        candidate = directory / f"{stem}-{index}{suffix}"
        if not candidate.exists():
            return candidate
    return directory / f"{stem}-{int(time.time())}{suffix}"


def _number(event: dict, key: str) -> Optional[float]:
    value = event.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


class SeedScreen(ModalScreen[Optional[str]]):
    """Modal dialog to change the hopping seed."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, current_seed: str) -> None:
        super().__init__()
        self.current_seed = current_seed

    def compose(self) -> ComposeResult:
        with Container(id="seed-dialog"):
            with Vertical():
                yield Static("Change frequency-hopping seed", id="seed-title")
                yield Static(
                    "Decimal (0-65535) or 0x hex (0x0000-0xFFFF). "
                    "Both ends must use the same seed.",
                    id="seed-help",
                )
                yield Input(value=self.current_seed, id="seed-input")
                yield Static("", id="seed-error")

    def on_mount(self) -> None:
        inp = self.query_one("#seed-input", Input)
        inp.focus()
        inp.select_all()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        try:
            normalized = normalize_seed(event.value)
        except ValueError as exc:
            self.query_one("#seed-error", Static).update(f"[red]{escape(str(exc))}[/]")
            return
        self.dismiss(normalized)

    def action_cancel(self) -> None:
        self.dismiss(None)


class SaveLogScreen(ModalScreen[Optional[str]]):
    """Modal dialog to save the current chat log to a text file."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, default_path: str) -> None:
        super().__init__()
        self.default_path = default_path

    def compose(self) -> ComposeResult:
        with Container(id="save-dialog"):
            with Vertical():
                yield Static("Save chat log", id="save-title")
                yield Static(
                    "Write all TX, RX, and status lines to this file. "
                    "The path is expanded from your home directory.",
                    id="save-help",
                )
                yield Input(value=self.default_path, id="save-input")
                yield Static("", id="save-error")

    def on_mount(self) -> None:
        inp = self.query_one("#save-input", Input)
        inp.focus()
        inp.select_all()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        path = event.value.strip()
        if not path:
            self.query_one("#save-error", Static).update(
                "[red]file path is empty[/]"
            )
            return
        self.dismiss(path)

    def action_cancel(self) -> None:
        self.dismiss(None)


class FileSendScreen(ModalScreen[Optional[str]]):
    """Modal dialog to choose a file for chunked acoustic transfer."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def compose(self) -> ComposeResult:
        with Container(id="file-dialog"):
            with Vertical():
                yield Static("Send a file", id="file-title")
                yield Static(
                    f"Path to a file (max {MAX_FILE_BYTES // 1024} KiB, name max "
                    f"{FILE_NAME_MAX} UTF-8 bytes). It is sent in "
                    f"{FILE_CHUNK_SIZE}-byte chunks with an ACK for each chunk.",
                    id="file-help",
                )
                yield Input(placeholder="~/path/to/file", id="file-input")
                yield Static("", id="file-error")

    def on_mount(self) -> None:
        inp = self.query_one("#file-input", Input)
        inp.focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        raw = event.value.strip()
        if not raw:
            self.query_one("#file-error", Static).update(
                "[red]file path is empty[/]"
            )
            return
        path = Path(raw).expanduser()
        if not path.is_file():
            self.query_one("#file-error", Static).update(
                "[red]file not found[/]"
            )
            return
        name = path.name
        if len(name.encode("utf-8")) > FILE_NAME_MAX:
            self.query_one("#file-error", Static).update(
                f"[red]file name must be at most {FILE_NAME_MAX} UTF-8 bytes[/]"
            )
            return
        try:
            size = path.stat().st_size
        except OSError as exc:
            self.query_one("#file-error", Static).update(
                f"[red]cannot read file: {exc}[/]"
            )
            return
        if size > MAX_FILE_BYTES:
            self.query_one("#file-error", Static).update(
                f"[red]file is too large (max {MAX_FILE_BYTES // 1024} KiB)[/]"
            )
            return
        self.dismiss(str(path))

    def action_cancel(self) -> None:
        self.dismiss(None)


class SaveRxScreen(ModalScreen[Optional[str]]):
    """Modal dialog to save the last received payload as raw bytes."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, default_path: str) -> None:
        super().__init__()
        self.default_path = default_path

    def compose(self) -> ComposeResult:
        with Container(id="rx-save-dialog"):
            with Vertical():
                yield Static("Save last RX", id="rx-save-title")
                yield Static(
                    "Write the raw bytes of the last received message to this "
                    "file. The path is expanded from your home directory.",
                    id="rx-save-help",
                )
                yield Input(value=self.default_path, id="rx-save-input")
                yield Static("", id="rx-save-error")

    def on_mount(self) -> None:
        inp = self.query_one("#rx-save-input", Input)
        inp.focus()
        inp.select_all()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        path = event.value.strip()
        if not path:
            self.query_one("#rx-save-error", Static).update(
                "[red]file path is empty[/]"
            )
            return
        self.dismiss(path)

    def action_cancel(self) -> None:
        self.dismiss(None)


class SettingsScreen(ModalScreen[Optional[dict[str, Any]]]):
    """Modal dialog to change profile, link, audio, and log settings."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]
    FIELDS = [
        ("profile", "Profile (standard, fast, robust)"),
        ("seed", "Seed (decimal or 0x hex)"),
        ("retries", "Retries after first attempt (0-10)"),
        ("ack_timeout", "ACK timeout in seconds (0.1-60)"),
        ("gain", "Playback gain (0.1-2.0)"),
        ("pre_roll_ms", "Playback pre-roll in ms (0-5000)"),
        ("play_device", "Playback device (blank = system default)"),
        ("record_device", "Capture device (blank = system default)"),
        ("log_mode", "Live log mode (append or overwrite)"),
        ("download_dir", "Received-file download directory"),
    ]

    def __init__(self, config: dict[str, str]) -> None:
        super().__init__()
        self.config = config

    def compose(self) -> ComposeResult:
        with Container(id="settings-dialog"):
            with VerticalScroll():
                yield Static("Settings", id="settings-title")
                yield Static(
                    "Both ends must use the same profile and seed. Audio options "
                    "apply to the modem subprocesses. Press Enter to apply.",
                    id="settings-help",
                )
                for key, label in self.FIELDS:
                    yield Static(label, classes="settings-label")
                    yield Input(
                        value=self.config.get(key, ""),
                        id=f"settings-{key.replace('_', '-')}",
                        classes="settings-input",
                    )
                yield Static("", id="settings-error")

    def on_mount(self) -> None:
        inp = self.query_one("#settings-profile", Input)
        inp.focus()
        inp.select_all()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        def value(key: str) -> str:
            widget_id = f"#settings-{key.replace('_', '-')}"
            return self.query_one(widget_id, Input).value.strip()

        try:
            profile = normalize_profile(value("profile"))
            seed = normalize_seed(value("seed"))
            retries = parse_int_value(value("retries"), "retries", 0, 10)
            ack_timeout = parse_float_value(
                value("ack_timeout"), "ACK timeout", 0.1, 60.0
            )
            gain = parse_float_value(value("gain"), "gain", 0.1, 2.0)
            pre_roll_ms = parse_int_value(
                value("pre_roll_ms"), "pre-roll", 0, 5000
            )
            log_mode = value("log_mode").lower()
            if log_mode not in ("append", "overwrite"):
                raise ValueError("log mode must be append or overwrite")
            download_dir = value("download_dir")
            if not download_dir:
                raise ValueError("download directory is empty")
            result = {
                "profile": profile,
                "seed": seed,
                "retries": retries,
                "ack_timeout": ack_timeout,
                "gain": gain,
                "pre_roll_ms": pre_roll_ms,
                "play_device": value("play_device"),
                "record_device": value("record_device"),
                "log_mode": log_mode,
                "download_dir": download_dir,
            }
        except ValueError as exc:
            self.query_one("#settings-error", Static).update(
                f"[red]{escape(str(exc))}[/]"
            )
            return
        self.dismiss(result)

    def action_cancel(self) -> None:
        self.dismiss(None)


class SelfTestScreen(ModalScreen[Optional[dict[str, Any]]]):
    """Modal dialog to choose acoustic self-test scope and trial count."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def compose(self) -> ComposeResult:
        with Container(id="selftest-dialog"):
            with Vertical():
                yield Static("Acoustic self-test", id="selftest-title")
                yield Static(
                    "Plays test frames through the speaker and receives them "
                    "through the microphone. The main listener pauses during "
                    "the test.",
                    id="selftest-help",
                )
                yield Static("Scope (current or all)", classes="settings-label")
                yield Input(value="current", id="selftest-scope")
                yield Static("Trials per profile (1-20)", classes="settings-label")
                yield Input(value="3", id="selftest-trials")
                yield Static("", id="selftest-error")

    def on_mount(self) -> None:
        inp = self.query_one("#selftest-scope", Input)
        inp.focus()
        inp.select_all()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        scope_raw = self.query_one("#selftest-scope", Input).value.strip().lower()
        if scope_raw in ("current", "current profile"):
            scope = "current"
        elif scope_raw in ("all", "all profiles"):
            scope = "all"
        else:
            self.query_one("#selftest-error", Static).update(
                "[red]scope must be current or all[/]"
            )
            return
        try:
            trials = parse_int_value(
                self.query_one("#selftest-trials", Input).value,
                "trials",
                1,
                20,
            )
        except ValueError as exc:
            self.query_one("#selftest-error", Static).update(
                f"[red]{escape(str(exc))}[/]"
            )
            return
        self.dismiss({"scope": scope, "trials": trials})

    def action_cancel(self) -> None:
        self.dismiss(None)


class DroidChatApp(App[None]):
    CSS = """
    Screen { background: #101418; color: #d8e0e8; }
    #title { text-style: bold; color: #7fd1ff; padding: 0 1; height: 1; }
    #bar { height: 1; padding: 0 1; background: #182028; }
    #seed-label { width: auto; color: #f2c46d; }
    #status-label { width: 1fr; content-align: right middle; color: #8ee68e; }
    #info { height: 2; padding: 0 1; color: #9fb0c0; background: #12181e; }
    #spectrum {
        height: 9; border: round #2c3e50; padding: 0 1; margin: 0 1;
    }
    #levels-title { height: 1; color: #7fd1ff; text-style: bold; }
    .level-row { height: 1; }
    #log { height: 1fr; border: round #2c3e50; padding: 0 1; margin: 0 1; }
    #msg { margin: 0 1; }
    #hints { height: 1; padding: 0 1; color: #6b7c8f; }
    #seed-dialog {
        width: 60; height: 12; padding: 1 2;
        background: #182028; border: round #7fd1ff;
        align: center middle;
    }
    #seed-title { text-style: bold; color: #7fd1ff; height: 1; }
    #seed-help { height: 2; color: #9fb0c0; }
    #seed-error { height: 1; color: #ff6b6b; }
    #save-dialog {
        width: 70; height: 12; padding: 1 2;
        background: #182028; border: round #7fd1ff;
        align: center middle;
    }
    #save-title { text-style: bold; color: #7fd1ff; height: 1; }
    #save-help { height: 2; color: #9fb0c0; }
    #save-error { height: 1; color: #ff6b6b; }
    #file-dialog {
        width: 74; height: 12; padding: 1 2;
        background: #182028; border: round #7fd1ff;
        align: center middle;
    }
    #file-title { text-style: bold; color: #7fd1ff; height: 1; }
    #file-help { height: 3; color: #9fb0c0; }
    #file-error { height: 1; color: #ff6b6b; }
    #rx-save-dialog {
        width: 70; height: 12; padding: 1 2;
        background: #182028; border: round #7fd1ff;
        align: center middle;
    }
    #rx-save-title { text-style: bold; color: #7fd1ff; height: 1; }
    #rx-save-help { height: 2; color: #9fb0c0; }
    #rx-save-error { height: 1; color: #ff6b6b; }
    #settings-dialog {
        width: 82; height: 90%; padding: 1 2;
        background: #182028; border: round #7fd1ff;
        align: center middle;
    }
    #settings-dialog VerticalScroll { height: 1fr; }
    #settings-title { text-style: bold; color: #7fd1ff; height: 1; }
    #settings-help { height: 2; color: #9fb0c0; }
    #settings-error { height: 1; color: #ff6b6b; }
    .settings-label { height: 1; color: #9fb0c0; }
    #selftest-dialog {
        width: 70; height: 17; padding: 1 2;
        background: #182028; border: round #7fd1ff;
        align: center middle;
    }
    #selftest-title { text-style: bold; color: #7fd1ff; height: 1; }
    #selftest-help { height: 3; color: #9fb0c0; }
    #selftest-error { height: 1; color: #ff6b6b; }
    """

    BINDINGS = [
        Binding("ctrl+s", "change_seed", "Seed"),
        Binding("ctrl+o", "save_log", "Save log", priority=True),
        Binding("ctrl+p", "settings", "Settings", priority=True),
        Binding("ctrl+f", "send_file", "Send file"),
        Binding("ctrl+t", "self_test", "Self-test"),
        Binding("ctrl+r", "save_last_rx", "Save RX"),
        Binding("ctrl+q", "quit_app", "Quit"),
        Binding("ctrl+c", "quit_app", "Quit"),
    ]

    def __init__(
        self,
        *,
        profile: Optional[str] = None,
        seed: Optional[str] = None,
        log_file: Optional[str] = None,
        retries: int = DEFAULT_RETRIES,
        ack_timeout: Optional[float] = None,
        gain: float = DEFAULT_GAIN,
        pre_roll_ms: int = DEFAULT_PRE_ROLL_MS,
        play_device: str = "",
        record_device: str = "",
        log_mode: str = DEFAULT_LOG_MODE,
        download_dir: Optional[str] = None,
    ) -> None:
        super().__init__()
        raw_profile = (
            profile
            if profile is not None
            else os.environ.get("FHCSS_PROFILE", DEFAULT_PROFILE)
        )
        self.profile = normalize_profile(raw_profile)
        raw_seed = (
            seed if seed is not None else os.environ.get("FHCSS_SEED", DEFAULT_SEED)
        )
        self.seed = normalize_seed(raw_seed)
        self._profile_spec = PROFILES[self.profile]
        self.retries = max(0, int(retries))
        self.max_attempts = self.retries + 1
        if ack_timeout is not None:
            self.ack_timeout_s = float(ack_timeout)
        elif self.profile == "standard":
            # Keep the module constant patchable in tests.
            self.ack_timeout_s = ACK_TIMEOUT_S
        else:
            self.ack_timeout_s = float(self._profile_spec["ack_timeout_s"])
        self.gain = float(gain)
        self.pre_roll_ms = int(pre_roll_ms)
        self.play_device = play_device.strip()
        self.record_device = record_device.strip()
        self.log_mode = log_mode.strip().lower()
        if self.log_mode not in ("append", "overwrite"):
            self.log_mode = DEFAULT_LOG_MODE
        self.download_dir = (
            Path(download_dir).expanduser()
            if download_dir
            else Path.home() / "Downloads"
        )
        self._log_lines: list[str] = []
        self._log_file_path: Optional[Path] = (
            Path(log_file).expanduser() if log_file else None
        )
        self._log_file_handle = None
        self._listener: Optional[asyncio.subprocess.Process] = None
        self._listener_tasks: list[asyncio.Task[None]] = []
        self._tx_busy = False
        self._transfer_busy = False
        self._selftest_running = False
        self._ack_event: Optional[asyncio.Event] = None
        self._ack_expected: Optional[str] = None
        self._ack_task: Optional[asyncio.Task[None]] = None
        self._stopping = False
        self._modem_bin: Optional[str] = None
        self._log_handle: Optional[RichLog] = None

        # Live diagnostics shown above the log.
        self._levels: list[float] = [METER_MIN_DB - 50.0] * BAND_COUNT
        self._rms_db: Optional[float] = None
        self._peak_db: Optional[float] = None
        self._rx_state = "starting"
        self._active_channel: Optional[int] = None
        self._live_snr: Optional[float] = None
        self._locks = 0
        self._header_errors = 0
        self._payload_errors = 0
        self._rx_count = 0
        self._last_rx_snr: Optional[float] = None
        self._last_rx_fec = 0
        self._retry_count = 0
        self._duplicate_count = 0
        self._seen_rx: dict[bytes, float] = {}
        self._last_rx: Optional[dict[str, Any]] = None
        self._file_transfers: dict[int, dict[str, Any]] = {}
        self._strong_since: Optional[float] = None
        self._strong_hint_logged = False
        self._level_warn_kind: Optional[str] = None

    # ------------------------------------------------------------------ UI
    def compose(self) -> ComposeResult:
        yield Static(
            f"{APP_TITLE} — FH-CSS acoustic modem [{self.profile}]", id="title"
        )
        with Horizontal(id="bar"):
            yield Static("", id="seed-label")
            yield Static("", id="status-label")
        yield Static("", id="info")
        with Vertical(id="spectrum"):
            yield Static(
                f"INPUT BANDS — {profile_band_range(self.profile)}, "
                "dBFS RMS, 32 DFT bins per band",
                id="levels-title",
            )
            for index in range(BAND_COUNT):
                yield Static("", id=f"level-{index}", classes="level-row")
        yield RichLog(id="log", markup=True, wrap=True, highlight=False)
        yield Input(
            placeholder=f"Message (max {MAX_MESSAGE} bytes) — Enter to send",
            id="msg",
        )
        yield Static(
            "Enter send · Ctrl+P settings · Ctrl+F file · Ctrl+T self-test · "
            "Ctrl+S seed · Ctrl+R save RX · Ctrl+O save log · Ctrl+Q quit",
            id="hints",
        )

    async def on_mount(self) -> None:
        self._log_handle = self.query_one("#log", RichLog)
        self._refresh_header("starting")
        self._render_info()
        self._render_levels()
        self._open_log_file()
        self._log("STATS", f"seed {self.seed} · profile {self.profile}")
        try:
            self._modem_bin = find_modem_bin()
            self._log("STATS", f"modem binary: {self._modem_bin}")
        except FileNotFoundError as exc:
            self._log("ERR", str(exc))
            self._set_status("no modem binary", error=True)
            self.query_one("#msg", Input).disabled = True
            return
        await self._start_listener()
        self.query_one("#msg", Input).focus()

    # ------------------------------------------------------------ helpers
    def _log(self, tag: str, text: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        full_stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        self._log_lines.append(f"{full_stamp} [{tag}] {text}")
        if self._log_file_handle is not None:
            try:
                self._log_file_handle.write(f"{full_stamp} [{tag}] {text}\n")
                self._log_file_handle.flush()
            except OSError:
                self._log_file_handle = None
        if self._log_handle is None:
            return
        styles = {
            "TX": "bold cyan",
            "RX": "bold green",
            "STATS": "yellow",
            "ERR": "bold red",
            "FILE": "bold magenta",
        }
        style = styles.get(tag, "white")
        self._log_handle.write(
            f"[dim]{stamp}[/] [{style}][{tag}][/{style}] {escape(text)}"
        )

    def _open_log_file(self) -> None:
        if self._log_file_path is None:
            return
        self._close_log_file()
        mode = "w" if self.log_mode == "overwrite" else "a"
        try:
            handle = self._log_file_path.open(mode, encoding="utf-8")
            if self.log_mode == "overwrite" and self._log_lines:
                handle.write("\n".join(self._log_lines) + "\n")
                handle.flush()
            self._log_file_handle = handle
        except OSError as exc:
            self._log_file_handle = None
            self._log("ERR", f"cannot open log file: {exc}")
            return
        self._log(
            "STATS",
            f"logging to {self._log_file_path} ({self.log_mode})",
        )

    def _refresh_header(self, status: Optional[str] = None) -> None:
        try:
            self.query_one("#title", Static).update(
                f"{APP_TITLE} — FH-CSS acoustic modem [{self.profile}]"
            )
            self.query_one("#seed-label", Static).update(
                f"{self.profile} · seed {self.seed}"
            )
            if status is not None:
                self._set_status(status)
        except Exception:
            pass

    def _set_status(self, text: str, error: bool = False) -> None:
        try:
            lbl = self.query_one("#status-label", Static)
            if error:
                color = "red"
            elif "TX" in text or "ACK" in text:
                color = "#f2c46d"
            elif "header" in text or "payload" in text or "receiving" in text:
                color = "#7fd1ff"
            else:
                color = "#8ee68e"
            lbl.update(f"[{color}]{escape(text)}[/]")
        except Exception:
            pass

    def _render_info(self) -> None:
        try:
            lbl = self.query_one("#info", Static)
        except Exception:
            return
        state = STATE_LABELS.get(self._rx_state, self._rx_state)
        if self._active_channel is None:
            ch_txt = "--"
        else:
            ch = self._active_channel
            ch_txt = f"{ch} ({band_label(ch, self.profile)})"
        if self._live_snr is None:
            snr_txt = "--"
        else:
            snr_txt = f"{self._live_snr:.1f} dB"
        rms_txt = "--" if self._rms_db is None else f"{self._rms_db:.1f} dBFS"
        peak_txt = "--" if self._peak_db is None else f"{self._peak_db:.1f} dBFS"
        last_snr = "--" if self._last_rx_snr is None else f"{self._last_rx_snr:.1f} dB"
        line1 = (
            f"[bold]state[/] {escape(state)}  [bold]ch[/] {escape(ch_txt)}  "
            f"[bold]SNR[/] {escape(snr_txt)}  [bold]locks[/] {self._locks}  "
            f"[bold]hdr err[/] {self._header_errors}  "
            f"[bold]crc err[/] {self._payload_errors}  "
            f"[bold]rx[/] {self._rx_count}  "
            f"[bold]dup[/] {self._duplicate_count}  "
            f"[bold]retries[/] {self._retry_count}"
        )
        line2 = (
            f"[bold]input[/] RMS {escape(rms_txt)}  peak {escape(peak_txt)}  "
            f"[bold]last RX[/] SNR {escape(last_snr)}  "
            f"FEC {self._last_rx_fec}"
        )
        lbl.update(line1 + "\n" + line2)

    def _render_levels(self) -> None:
        active = (
            self._active_channel
            if self._rx_state in ("header", "payload", "locked")
            else None
        )
        for index in range(BAND_COUNT):
            try:
                row = self.query_one(f"#level-{index}", Static)
            except Exception:
                continue
            db = self._levels[index] if index < len(self._levels) else None
            if db is None:
                db = METER_MIN_DB - 50.0
            norm = (db - METER_MIN_DB) / (0.0 - METER_MIN_DB)
            norm = max(0.0, min(1.0, norm))
            filled = int(round(norm * METER_WIDTH))
            bar = "█" * filled + "░" * (METER_WIDTH - filled)
            if db >= -12.0:
                color = "#ff6b6b"
            elif db >= -30.0:
                color = "#f2c46d"
            elif db >= -55.0:
                color = "#8ee68e"
            else:
                color = "#4a6070"
            marker = "[bold yellow]RX[/]" if active == index else "  "
            row.update(
                f"{marker} [cyan]Ch {index} "
                f"{band_label(index, self.profile)}[/]  "
                f"[{color}]{db:6.1f} dB[/]  [{color}]{bar}[/]"
            )

    def _apply_levels(self, event: dict) -> None:
        levels = event.get("levels")
        if isinstance(levels, list):
            vals: list[float] = []
            for item in levels[:BAND_COUNT]:
                if isinstance(item, (int, float)) and not isinstance(item, bool):
                    vals.append(float(item))
                else:
                    vals.append(METER_MIN_DB - 50.0)
            while len(vals) < BAND_COUNT:
                vals.append(METER_MIN_DB - 50.0)
            self._levels = vals
        self._rms_db = _number(event, "rms")
        self._peak_db = _number(event, "peak")
        raw_state = event.get("state")
        if isinstance(raw_state, str) and raw_state:
            self._rx_state = raw_state
        ch = event.get("channel")
        if isinstance(ch, int) and not isinstance(ch, bool) and 0 <= ch < BAND_COUNT:
            self._active_channel = ch
        else:
            self._active_channel = None
        self._live_snr = _number(event, "snr")
        if not self._tx_busy:
            self._check_signal_hints()
        self._render_info()
        self._render_levels()
        if not self._tx_busy:
            if self._rx_state == "header":
                self._set_status("receiving header")
            elif self._rx_state == "payload":
                self._set_status("receiving payload")
            elif self._rx_state == "searching":
                self._set_status("listening")

    def _is_strong_signal(self) -> bool:
        if self._rms_db is not None and self._rms_db >= STRONG_RMS_DB:
            return True
        if self._peak_db is not None and self._peak_db >= STRONG_PEAK_DB:
            return True
        return any(db >= STRONG_BAND_DB for db in self._levels)

    def _level_warning(self, kind: str, message: str) -> None:
        if self._level_warn_kind == kind:
            return
        self._level_warn_kind = kind
        self._log("STATS", f"level warning: {message}")

    def _check_signal_hints(self) -> None:
        now = time.monotonic()
        if self._peak_db is not None and self._peak_db >= -1.0:
            self._level_warning(
                "clip",
                f"input peak {self._peak_db:.1f} dBFS near clipping — "
                "lower microphone gain",
            )
        elif self._level_warn_kind == "clip":
            self._level_warn_kind = None
        if (
            self._rx_state in ("header", "payload", "locked")
            and self._rms_db is not None
            and self._rms_db <= -45.0
        ):
            self._level_warning(
                "low",
                f"weak input during reception (RMS {self._rms_db:.1f} dBFS) — "
                "raise microphone gain or volume",
            )
        elif self._level_warn_kind == "low":
            self._level_warn_kind = None
        if self._rx_state == "searching" and self._is_strong_signal():
            if self._strong_since is None:
                self._strong_since = now
            elif (
                not self._strong_hint_logged
                and now - self._strong_since >= MISMATCH_HINT_DELAY_S
            ):
                self._strong_hint_logged = True
                self._log(
                    "STATS",
                    "mismatch hint: strong audio but no preamble lock — check "
                    f"both ends use the same profile ({self.profile}) and seed "
                    f"({self.seed}), and check volume/levels",
                )
        else:
            if self._rx_state != "searching" or not self._is_strong_signal():
                self._strong_since = None
                self._strong_hint_logged = False

    # ----------------------------------------------------------- listener
    def _modem_command(
        self, *args: str, profile: Optional[str] = None
    ) -> list[str]:
        assert self._modem_bin is not None
        cmd = [
            self._modem_bin,
            *args,
            "--profile",
            profile or self.profile,
            "--json",
            "--seed",
            self.seed,
        ]
        if self.play_device:
            cmd += ["--play-device", self.play_device]
        if self.record_device:
            cmd += ["--record-device", self.record_device]
        if self.gain != DEFAULT_GAIN:
            cmd += ["--gain", f"{self.gain:g}"]
        if self.pre_roll_ms != DEFAULT_PRE_ROLL_MS:
            cmd += ["--pre-roll", str(self.pre_roll_ms)]
        return cmd

    async def _start_listener(self, allow_busy: bool = False) -> None:
        if self._stopping or self._modem_bin is None or (self._tx_busy and not allow_busy):
            return
        if self._listener is not None and self._listener.returncode is None:
            return
        assert self._modem_bin is not None
        try:
            proc = await asyncio.create_subprocess_exec(
                *self._modem_command("--listen"),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=1 << 20,
            )
        except OSError as exc:
            self._log("ERR", f"cannot start listener: {exc}")
            self._set_status("listener failed", error=True)
            return
        self._listener = proc
        self._listener_tasks = [
            asyncio.create_task(self._read_stdout(proc)),
            asyncio.create_task(self._read_stderr(proc)),
        ]
        self._rx_state = "searching"
        self._active_channel = None
        self._live_snr = None
        self._render_info()
        self._render_levels()
        self._set_status("listening")

    async def _stop_listener(self) -> None:
        proc = self._listener
        self._listener = None
        tasks = self._listener_tasks
        self._listener_tasks = []
        if proc is not None and proc.returncode is None:
            try:
                proc.terminate()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=1.5)
            except asyncio.TimeoutError:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                try:
                    await asyncio.wait_for(proc.wait(), timeout=1.0)
                except asyncio.TimeoutError:
                    pass
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _read_stdout(self, proc: asyncio.subprocess.Process) -> None:
        assert proc.stdout is not None
        try:
            while True:
                raw = await proc.stdout.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    self._log("STATS", line)
                    continue
                self._handle_event(event)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # keep the app alive on unexpected input
            self._log("ERR", f"listener read error: {exc}")

    async def _read_stderr(self, proc: asyncio.subprocess.Process) -> None:
        assert proc.stderr is not None
        try:
            while True:
                raw = await proc.stderr.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace").strip()
                if line:
                    self.call_later(self._log, "STATS", line)
        except asyncio.CancelledError:
            raise

    def _handle_file_chunk(self, raw: bytes) -> None:
        chunk = parse_file_chunk(raw)
        if chunk is None:
            self._log("ERR", "malformed file chunk ignored")
            return
        tid = chunk["transfer_id"]
        name = chunk["name"]
        index = chunk["index"]
        count = chunk["chunk_count"]
        state = self._file_transfers.get(tid)
        if state is None:
            state = {
                "name": name,
                "total_size": chunk["total_size"],
                "crc32": chunk["crc32"],
                "chunk_count": count,
                "chunks": {},
                "started": time.monotonic(),
            }
            self._file_transfers[tid] = state
        elif (
            state["name"] != name
            or state["total_size"] != chunk["total_size"]
            or state["crc32"] != chunk["crc32"]
            or state["chunk_count"] != count
        ):
            self._log(
                "ERR",
                f"file chunk metadata mismatch for transfer {tid:08x}; ignored",
            )
            return
        if index in state["chunks"]:
            self._duplicate_count += 1
            self._log(
                "STATS",
                f"duplicate file chunk {index + 1}/{count} ignored ({name})",
            )
            return
        data = chunk["data"]
        state["chunks"][index] = data
        received = sum(len(part) for part in state["chunks"].values())
        self._log(
            "STATS",
            f"file RX {name}: chunk {index + 1}/{count}, {len(data)} B "
            f"(total {received}/{state['total_size']} B), hex {raw.hex()}",
        )
        if len(state["chunks"]) != count:
            return
        del self._file_transfers[tid]
        try:
            complete = b"".join(state["chunks"][i] for i in range(count))
        except KeyError:
            self._log("ERR", f"file RX failed: missing chunk for {name}")
            return
        if len(complete) != state["total_size"]:
            self._log(
                "ERR",
                f"file RX failed: size mismatch for {name} "
                f"({len(complete)} != {state['total_size']})",
            )
            return
        actual_crc = zlib.crc32(complete) & 0xFFFFFFFF
        if actual_crc != state["crc32"]:
            self._log(
                "ERR",
                f"file RX failed: CRC32 mismatch for {name} "
                f"({actual_crc:08x} != {state['crc32']:08x})",
            )
            return
        try:
            self.download_dir.mkdir(parents=True, exist_ok=True)
            target = unique_download_path(self.download_dir, name)
            target.write_bytes(complete)
        except OSError as exc:
            self._log("ERR", f"cannot save received file: {exc}")
            return
        self._log(
            "FILE",
            f"file saved: {target} ({len(complete)} B, CRC32 {actual_crc:08x})",
        )

    def _handle_event(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "levels":
            if not self._tx_busy:
                self._apply_levels(event)
            return
        if kind == "rx":
            payload = event.get("payload", "")
            if is_ack_text(payload):
                if self._ack_expected is not None and payload == self._ack_expected:
                    if self._ack_event is not None:
                        self._ack_event.set()
                elif not self._tx_busy:
                    self._log("STATS", f"ignored unexpected ACK: {payload}")
                return
        if self._tx_busy:
            return  # squelched during TX or ACK
        if kind == "rx":
            payload = event.get("payload", "")
            snr = event.get("snr")
            corrected = event.get("fec_corrected", 0)
            size = event.get("bytes", len(payload))
            hexstr = event.get("payload_hex", "")
            if isinstance(hexstr, str) and hexstr:
                try:
                    raw = bytes.fromhex(hexstr)
                except ValueError:
                    raw = payload.encode("utf-8")
            else:
                raw = payload.encode("utf-8")
            now = time.monotonic()
            cutoff = now - DUP_WINDOW_S
            for key in [k for k, ts in self._seen_rx.items() if ts < cutoff]:
                del self._seen_rx[key]
            if raw in self._seen_rx and now - self._seen_rx[raw] <= DUP_WINDOW_S:
                self._duplicate_count += 1
                self._log(
                    "STATS",
                    f"duplicate RX suppressed (ACK resent) — {len(raw)} B, "
                    f"hex {raw.hex()}",
                )
                self._render_info()
                self._set_status("listening")
                self._begin_ack(raw)
                return
            self._seen_rx[raw] = now
            self._rx_count += 1
            if isinstance(snr, (int, float)) and not isinstance(snr, bool):
                self._last_rx_snr = float(snr)
                snr_txt = f"{self._last_rx_snr:.1f} dB"
            else:
                snr_txt = "--"
                self._last_rx_snr = None
            self._last_rx_fec = int(corrected) if isinstance(corrected, int) else 0
            self._rx_state = "searching"
            self._active_channel = None
            self._live_snr = None
            self._strong_since = None
            self._strong_hint_logged = False
            if raw.startswith(FILE_MAGIC):
                self._handle_file_chunk(raw)
            else:
                detail = (
                    f"SNR {snr_txt}, {size} B, RS corrected "
                    f"{self._last_rx_fec}"
                )
                self._log("RX", f"{payload}  ({detail})")
                self._log("STATS", f"rx hex {raw.hex()}")
                if not is_ack_text(payload):
                    self._last_rx = {
                        "payload": raw,
                        "text": payload,
                        "snr": snr,
                        "fec": self._last_rx_fec,
                        "bytes": len(raw),
                    }
            self._render_info()
            self._render_levels()
            self._set_status("listening")
            self._begin_ack(raw)
        elif kind == "status":
            msg = str(event.get("msg", ""))
            if msg == "listening":
                self._rx_state = "searching"
                self._active_channel = None
                self._live_snr = None
                self._strong_since = None
                self._strong_hint_logged = False
                self._render_info()
                self._render_levels()
                self._set_status("listening")
            elif msg == "PREAMBLE LOCKED":
                self._locks += 1
                self._rx_state = "locked"
                self._strong_since = None
                self._strong_hint_logged = False
                self._log(
                    "STATS",
                    f"preamble locked (lock {self._locks}) — receiving header",
                )
                self._render_info()
                self._set_status("receiving header")
            elif msg == "header CRC error":
                self._header_errors += 1
                self._rx_state = "searching"
                self._active_channel = None
                self._live_snr = None
                self._strong_since = None
                self._strong_hint_logged = False
                self._log(
                    "STATS",
                    f"header CRC error ({self._header_errors}) — mismatch hint: "
                    f"check both ends use the same profile ({self.profile}) and "
                    f"seed ({self.seed}); also check volume and band levels",
                )
                self._render_info()
                self._render_levels()
                self._set_status("listening")
            elif msg == "payload CRC error":
                self._payload_errors += 1
                self._rx_state = "searching"
                self._active_channel = None
                self._live_snr = None
                self._strong_since = None
                self._strong_hint_logged = False
                self._log(
                    "STATS",
                    f"payload CRC error ({self._payload_errors}) — frame dropped "
                    f"after RS/CRC check; mismatch hint: check both ends use "
                    f"the same profile ({self.profile}) and seed ({self.seed}), "
                    "microphone gain, and background noise",
                )
                self._render_info()
                self._render_levels()
                self._set_status("listening")
            elif msg == "rx complete":
                self._rx_state = "searching"
                self._render_info()
                self._set_status("listening")
            else:
                self._log("STATS", msg)

    # --------------------------------------------------------------- sending
    def _begin_ack(self, payload: bytes) -> None:
        if (
            self._stopping
            or self._tx_busy
            or self._selftest_running
            or self._modem_bin is None
        ):
            return
        self._tx_busy = True
        try:
            self.query_one("#msg", Input).disabled = True
        except Exception:
            pass
        self._set_status("sending ACK")
        self._ack_task = asyncio.get_running_loop().create_task(
            self._send_ack(payload)
        )

    async def _send_ack(self, payload: bytes) -> None:
        msg_input: Optional[Input] = None
        try:
            msg_input = self.query_one("#msg", Input)
        except Exception:
            pass
        ack_text = ack_text_for(payload)
        self._log(
            "STATS",
            f"tx hex {ack_text.encode('utf-8').hex()} (ACK {ack_text})",
        )
        await self._stop_listener()
        self._rx_state = "tx"
        self._active_channel = None
        self._live_snr = None
        self._rms_db = None
        self._peak_db = None
        self._levels = [METER_MIN_DB - 50.0] * BAND_COUNT
        self._render_info()
        self._render_levels()
        started = time.monotonic()
        try:
            assert self._modem_bin is not None
            proc = await asyncio.create_subprocess_exec(
                *self._modem_command("--tx-text", ack_text, "--play"),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            out, err = await proc.communicate()
            if proc.returncode != 0:
                detail = err.decode("utf-8", errors="replace").strip() or out.decode(
                    "utf-8", errors="replace"
                ).strip()
                self._log("ERR", f"ACK TX failed (exit {proc.returncode}): {detail}")
            else:
                elapsed = time.monotonic() - started
                self._log("STATS", f"ACK sent ({ack_text}, {elapsed:.2f} s)")
        except OSError as exc:
            self._log("ERR", f"cannot start modem for ACK: {exc}")
        finally:
            self._ack_task = None
            self._tx_busy = False
            if not self._stopping:
                await self._start_listener()
                if msg_input is not None:
                    msg_input.disabled = (
                        self._modem_bin is None
                        or self._transfer_busy
                        or self._selftest_running
                    )
                    if not msg_input.disabled:
                        msg_input.focus()

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id != "msg":
            return
        text = event.value
        event.input.value = ""
        await self._send_text(text)

    async def _send_frame(
        self,
        payload_bytes: bytes,
        *,
        tx_kind: str,
        text: Optional[str],
        file_path: Optional[Path],
        log_display: str,
    ) -> bool:
        if self._tx_busy or self._stopping:
            return False
        if self._modem_bin is None:
            self._log("ERR", "no modem binary available")
            return False

        msg_input = self.query_one("#msg", Input)
        self._tx_busy = True
        msg_input.disabled = True
        self._refresh_header()
        self._set_status("TX — squelched")

        symbols = (
            PREAMBLE_SYMBOLS
            + SFD_SYMBOLS
            + HEADER_WIRE_SYMBOLS
            + 2 * (len(payload_bytes) + 2 + RS_PARITY)
        )
        symbol_ms = self._profile_spec["symbol_ms"]
        duration = symbols * symbol_ms / 1000.0
        self._log("TX", log_display)
        self._log("STATS", f"tx hex {payload_bytes.hex()}")
        self._log(
            "STATS",
            f"TX {len(payload_bytes)} B, {symbols} symbols, {duration:.2f} s, "
            f"seed {self.seed}, profile {self.profile}",
        )
        expected_ack = ack_text_for(payload_bytes)
        acknowledged = False
        try:
            for attempt in range(1, self.max_attempts + 1):
                if self._stopping:
                    break
                if attempt > 1:
                    self._retry_count += 1
                    delay = random.uniform(
                        RETRY_DELAY_MIN_S, RETRY_DELAY_MAX_S
                    )
                    self._log(
                        "STATS",
                        f"TX retry {attempt}/{self.max_attempts} (no ACK), "
                        f"waiting {delay:.2f} s",
                    )
                    self._render_info()
                    await asyncio.sleep(delay)
                    if self._stopping:
                        break
                # Half-duplex squelch: release the microphone before keying.
                await self._stop_listener()
                self._rx_state = "tx"
                self._active_channel = None
                self._live_snr = None
                self._rms_db = None
                self._peak_db = None
                self._levels = [METER_MIN_DB - 50.0] * BAND_COUNT
                self._render_info()
                self._render_levels()
                self._set_status("TX — squelched")
                tx_started = time.monotonic()
                try:
                    if tx_kind == "text":
                        tx_args = ["--tx-text", text or "", "--play"]
                    else:
                        assert file_path is not None
                        tx_args = ["--tx-file", str(file_path), "--play"]
                    proc = await asyncio.create_subprocess_exec(
                        *self._modem_command(*tx_args),
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                    )
                    out, err = await proc.communicate()
                except OSError as exc:
                    self._log("ERR", f"cannot start modem: {exc}")
                    break
                if proc.returncode != 0:
                    detail = err.decode(
                        "utf-8", errors="replace"
                    ).strip() or out.decode("utf-8", errors="replace").strip()
                    self._log(
                        "ERR", f"TX failed (exit {proc.returncode}): {detail}"
                    )
                    break
                elapsed = time.monotonic() - tx_started
                self._log("STATS", f"TX playback complete ({elapsed:.2f} s)")
                if self._stopping:
                    break

                # Listen for the ACK while keeping the input locked.
                ack_event = asyncio.Event()
                self._ack_event = ack_event
                self._ack_expected = expected_ack
                await self._start_listener(allow_busy=True)
                self._set_status("waiting for ACK")
                try:
                    await asyncio.wait_for(
                        ack_event.wait(), timeout=self.ack_timeout_s
                    )
                    acknowledged = True
                except asyncio.TimeoutError:
                    self._log(
                        "STATS",
                        f"no ACK within {self.ack_timeout_s:.1f} s",
                    )
                finally:
                    self._ack_event = None
                    self._ack_expected = None
                if acknowledged:
                    self._log(
                        "STATS",
                        f"ACK received ({expected_ack}) on attempt "
                        f"{attempt}/{self.max_attempts}",
                    )
                    break
            if not acknowledged and not self._stopping:
                self._log("ERR", f"no ACK after {self.max_attempts} attempts")
            if acknowledged and not self._stopping:
                self._rx_state = "searching"
                self._active_channel = None
                self._live_snr = None
                self._render_info()
                self._set_status("listening")
        finally:
            self._ack_event = None
            self._ack_expected = None
            self._tx_busy = False
            if not self._stopping:
                if self._listener is None or self._listener.returncode is not None:
                    await self._start_listener()
                elif self._listener is not None:
                    self._set_status("listening")
                if msg_input is not None:
                    msg_input.disabled = (
                        self._modem_bin is None
                        or self._transfer_busy
                        or self._selftest_running
                    )
                    if not msg_input.disabled:
                        msg_input.focus()
        return acknowledged

    async def _send_text(self, text: str) -> None:
        if (
            self._tx_busy
            or self._transfer_busy
            or self._selftest_running
            or self._stopping
        ):
            return
        if not text:
            return
        payload_bytes = text.encode("utf-8")
        if len(payload_bytes) > MAX_MESSAGE:
            self._log("ERR", f"message too long (max {MAX_MESSAGE} bytes)")
            return
        if self._modem_bin is None:
            self._log("ERR", "no modem binary available")
            return
        await self._send_frame(
            payload_bytes,
            tx_kind="text",
            text=text,
            file_path=None,
            log_display=text,
        )

    async def _send_file(self, path_text: str) -> None:
        if (
            self._tx_busy
            or self._transfer_busy
            or self._selftest_running
            or self._stopping
        ):
            return
        path = Path(path_text).expanduser()
        try:
            data = path.read_bytes()
        except OSError as exc:
            self._log("ERR", f"cannot read file: {exc}")
            return
        name = path.name
        if not name or len(name.encode("utf-8")) > FILE_NAME_MAX:
            self._log(
                "ERR",
                f"file name must be 1 to {FILE_NAME_MAX} UTF-8 bytes",
            )
            return
        if len(data) > MAX_FILE_BYTES:
            self._log(
                "ERR", f"file too large (max {MAX_FILE_BYTES // 1024} KiB)"
            )
            return
        crc = zlib.crc32(data) & 0xFFFFFFFF
        chunk_count = max(
            1, (len(data) + FILE_CHUNK_SIZE - 1) // FILE_CHUNK_SIZE
        )
        transfer_id = int.from_bytes(os.urandom(4), "big") or 1
        self._transfer_busy = True
        msg_input: Optional[Input] = None
        try:
            msg_input = self.query_one("#msg", Input)
            msg_input.disabled = True
        except Exception:
            pass
        self._log(
            "STATS",
            f"file TX start: {name} ({len(data)} B, {chunk_count} chunks, "
            f"CRC32 {crc:08x}, id {transfer_id:08x})",
        )
        all_ok = True
        try:
            for index in range(chunk_count):
                if self._stopping:
                    all_ok = False
                    break
                part = data[
                    index * FILE_CHUNK_SIZE : (index + 1) * FILE_CHUNK_SIZE
                ]
                packet = build_file_chunk(
                    transfer_id,
                    index,
                    chunk_count,
                    len(data),
                    crc,
                    name,
                    part,
                )
                tmp_path: Optional[Path] = None
                try:
                    with tempfile.NamedTemporaryFile(
                        prefix="droidchat-chunk-",
                        suffix=".bin",
                        delete=False,
                    ) as tmp:
                        tmp.write(packet)
                        tmp_path = Path(tmp.name)
                    ok = await self._send_frame(
                        packet,
                        tx_kind="file",
                        text=None,
                        file_path=tmp_path,
                        log_display=(
                            f"file {name} chunk {index + 1}/{chunk_count}"
                        ),
                    )
                finally:
                    if tmp_path is not None:
                        try:
                            tmp_path.unlink(missing_ok=True)
                        except OSError:
                            pass
                if not ok:
                    all_ok = False
                    self._log(
                        "ERR",
                        f"file TX aborted at chunk {index + 1}/{chunk_count}: "
                        "no ACK",
                    )
                    break
                self._log(
                    "STATS",
                    f"file TX progress {name}: {index + 1}/{chunk_count} "
                    "chunks acknowledged",
                )
            if all_ok and not self._stopping:
                self._log(
                    "STATS",
                    f"file TX complete: {name} ({len(data)} B, "
                    f"{chunk_count} chunks)",
                )
        finally:
            self._transfer_busy = False
            if not self._stopping:
                if msg_input is not None:
                    msg_input.disabled = self._modem_bin is None
                    msg_input.focus()
            elif msg_input is not None:
                msg_input.disabled = True

    # -------------------------------------------------------------- actions
    async def _restart_listener(self) -> None:
        await self._stop_listener()
        if not self._stopping:
            await self._start_listener()

    def _busy(self) -> bool:
        return (
            self._tx_busy
            or self._transfer_busy
            or self._selftest_running
            or self._stopping
        )

    def action_change_seed(self) -> None:
        if self._busy():
            return
        self.push_screen(SeedScreen(self.seed), self._apply_seed)

    def action_settings(self) -> None:
        if self._busy():
            return
        config = {
            "profile": self.profile,
            "seed": self.seed,
            "retries": str(self.retries),
            "ack_timeout": f"{self.ack_timeout_s:g}",
            "gain": f"{self.gain:g}",
            "pre_roll_ms": str(self.pre_roll_ms),
            "play_device": self.play_device,
            "record_device": self.record_device,
            "log_mode": self.log_mode,
            "download_dir": str(self.download_dir),
        }
        self.push_screen(SettingsScreen(config), self._apply_settings)

    def action_send_file(self) -> None:
        if self._busy():
            return
        self.push_screen(FileSendScreen(), self._apply_send_file)

    def _apply_send_file(self, path: Optional[str]) -> None:
        if not path or self._stopping:
            return
        self.run_worker(self._send_file(path), exclusive=False)

    def action_save_last_rx(self) -> None:
        if self._stopping:
            return
        if self._last_rx is None:
            self._log("ERR", "no received payload to save")
            return
        default = f"droidchat-rx-{time.strftime('%Y%m%d-%H%M%S')}.bin"
        self.push_screen(SaveRxScreen(default), self._apply_save_rx)

    def _apply_save_rx(self, path: Optional[str]) -> None:
        if not path or self._stopping:
            return
        if self._last_rx is None:
            self._log("ERR", "no received payload to save")
            return
        target = Path(path).expanduser()
        payload = self._last_rx["payload"]
        try:
            target.write_bytes(payload)
        except OSError as exc:
            self._log("ERR", f"cannot save RX payload: {exc}")
            return
        self._log(
            "STATS", f"RX payload saved to {target} ({len(payload)} B)"
        )

    def action_self_test(self) -> None:
        if self._busy():
            return
        self.push_screen(SelfTestScreen(), self._apply_self_test)

    def _apply_self_test(self, result: Optional[dict[str, Any]]) -> None:
        if not result or self._stopping:
            return
        self.run_worker(
            self._run_selftest(result["scope"], result["trials"]),
            exclusive=False,
        )

    async def _run_selftest_trial(
        self, profile: str, trial: int, total: int
    ) -> tuple[bool, str]:
        assert self._modem_bin is not None
        text = f"selftest {profile} {trial}"
        listener = await asyncio.create_subprocess_exec(
            *self._modem_command("--listen", profile=profile),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            limit=1 << 20,
        )
        rx_event = asyncio.Event()
        result: dict[str, Any] = {"snr": None, "fec": 0}

        async def read_listener() -> None:
            assert listener.stdout is not None
            try:
                while True:
                    raw = await listener.stdout.readline()
                    if not raw:
                        break
                    line = raw.decode("utf-8", errors="replace").strip()
                    if not line.startswith("{"):
                        continue
                    try:
                        event = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if (
                        event.get("type") == "rx"
                        and event.get("payload") == text
                    ):
                        result["snr"] = event.get("snr")
                        result["fec"] = event.get("fec_corrected", 0)
                        rx_event.set()
            except asyncio.CancelledError:
                raise
            except Exception:
                pass

        read_task = asyncio.create_task(read_listener())
        try:
            await asyncio.sleep(SELFTEST_SETTLE_S)
            tx = await asyncio.create_subprocess_exec(
                *self._modem_command(
                    "--tx-text", text, "--play", profile=profile
                ),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            out, err = await tx.communicate()
            if tx.returncode != 0:
                detail = err.decode("utf-8", errors="replace").strip() or out.decode(
                    "utf-8", errors="replace"
                ).strip()
                return False, f"TX failed (exit {tx.returncode}): {detail}"
            try:
                await asyncio.wait_for(
                    rx_event.wait(), timeout=SELFTEST_RX_GRACE_S
                )
            except asyncio.TimeoutError:
                return False, "no RX within grace time"
            snr = result["snr"]
            if isinstance(snr, (int, float)) and not isinstance(snr, bool):
                snr_txt = f"{snr:.1f} dB"
            else:
                snr_txt = "--"
            return True, f"SNR {snr_txt}, RS corrected {result['fec']}"
        except OSError as exc:
            return False, f"modem start failed: {exc}"
        finally:
            if listener.returncode is None:
                try:
                    listener.terminate()
                except ProcessLookupError:
                    pass
                try:
                    await asyncio.wait_for(listener.wait(), timeout=1.5)
                except asyncio.TimeoutError:
                    try:
                        listener.kill()
                    except ProcessLookupError:
                        pass
                    try:
                        await asyncio.wait_for(listener.wait(), timeout=1.0)
                    except asyncio.TimeoutError:
                        pass
            read_task.cancel()
            await asyncio.gather(read_task, return_exceptions=True)

    async def _run_selftest(self, scope: str, trials: int) -> None:
        if self._selftest_running or self._tx_busy or self._stopping:
            return
        self._selftest_running = True
        self._tx_busy = True
        msg_input: Optional[Input] = None
        try:
            msg_input = self.query_one("#msg", Input)
            msg_input.disabled = True
        except Exception:
            pass
        self._set_status("self-test running")
        self._log(
            "STATS",
            f"acoustic self-test start: scope {scope}, {trials} trial(s) per "
            "profile",
        )
        await self._stop_listener()
        profiles = (
            [self.profile]
            if scope == "current"
            else ["standard", "fast", "robust"]
        )
        summary: list[str] = []
        try:
            for prof in profiles:
                passed = 0
                for trial in range(1, trials + 1):
                    if self._stopping:
                        break
                    self._set_status(
                        f"self-test {prof} {trial}/{trials}"
                    )
                    ok, detail = await self._run_selftest_trial(
                        prof, trial, trials
                    )
                    self._log(
                        "STATS",
                        f"self-test [{prof}] {trial}/{trials}: "
                        f"{'OK' if ok else 'FAIL'} — {detail}",
                    )
                    if ok:
                        passed += 1
                summary.append(f"{prof} {passed}/{trials}")
                self._log(
                    "STATS",
                    f"self-test [{prof}] result: {passed}/{trials} passed",
                )
            if not self._stopping:
                self._log(
                    "STATS", "self-test complete: " + ", ".join(summary)
                )
        finally:
            self._selftest_running = False
            self._tx_busy = False
            if not self._stopping:
                if msg_input is not None:
                    msg_input.disabled = self._modem_bin is None
                    if not msg_input.disabled:
                        msg_input.focus()
                await self._start_listener()
                self._set_status("listening")

    def action_save_log(self) -> None:
        if self._stopping:
            return
        if self._log_file_path is not None:
            default = str(self._log_file_path)
        else:
            default = f"droidchat-{time.strftime('%Y%m%d-%H%M%S')}.log"
        self.push_screen(SaveLogScreen(default), self._apply_save_log)

    def _close_log_file(self) -> None:
        handle = self._log_file_handle
        self._log_file_handle = None
        if handle is not None:
            try:
                handle.close()
            except OSError:
                pass

    def _apply_save_log(self, path: Optional[str]) -> None:
        if not path or self._stopping:
            return
        target = Path(path).expanduser()
        text = "\n".join(self._log_lines)
        if text:
            text += "\n"
        same_file = (
            self._log_file_path is not None
            and target.resolve() == self._log_file_path.resolve()
        )
        try:
            if same_file:
                self._close_log_file()
            target.write_text(text, encoding="utf-8")
            if same_file:
                self._log_file_handle = self._log_file_path.open(
                    "a", encoding="utf-8"
                )
        except OSError as exc:
            if same_file and self._log_file_handle is None:
                try:
                    self._log_file_handle = self._log_file_path.open(
                        "a", encoding="utf-8"
                    )
                except OSError:
                    pass
            self._log("ERR", f"cannot save log: {exc}")
            return
        self._log("STATS", f"log saved to {target}")

    def _apply_settings(self, result: Optional[dict[str, Any]]) -> None:
        if not result or self._stopping:
            return
        old = (
            self.profile,
            self.seed,
            self.play_device,
            self.record_device,
        )
        old_log_mode = self.log_mode
        self.profile = result["profile"]
        self._profile_spec = PROFILES[self.profile]
        self.seed = result["seed"]
        self.retries = int(result["retries"])
        self.max_attempts = self.retries + 1
        self.ack_timeout_s = float(result["ack_timeout"])
        self.gain = float(result["gain"])
        self.pre_roll_ms = int(result["pre_roll_ms"])
        self.play_device = str(result["play_device"]).strip()
        self.record_device = str(result["record_device"]).strip()
        self.log_mode = str(result["log_mode"]).lower()
        self.download_dir = Path(result["download_dir"]).expanduser()
        self._log(
            "STATS",
            f"settings updated: profile {self.profile}, seed {self.seed}, "
            f"retries {self.retries}, ACK timeout {self.ack_timeout_s:g} s, "
            f"gain {self.gain:g}, pre-roll {self.pre_roll_ms} ms, "
            f"play device {self.play_device or 'default'}, record device "
            f"{self.record_device or 'default'}, log mode {self.log_mode}, "
            f"download dir {self.download_dir}",
        )
        if old_log_mode != self.log_mode and self._log_file_path is not None:
            self._open_log_file()
        self._refresh_header()
        try:
            self.query_one("#levels-title", Static).update(
                f"INPUT BANDS — {profile_band_range(self.profile)}, "
                "dBFS RMS, 32 DFT bins per band"
            )
        except Exception:
            pass
        self._render_info()
        self._render_levels()
        new = (
            self.profile,
            self.seed,
            self.play_device,
            self.record_device,
        )
        if old != new:
            self.run_worker(self._restart_listener(), exclusive=True)

    def _apply_seed(self, seed: Optional[str]) -> None:
        if seed is None or seed == self.seed:
            return
        self.seed = seed
        self._log("STATS", f"seed changed to {seed}")
        self._refresh_header()
        self.run_worker(self._restart_listener(), exclusive=True)

    async def action_quit_app(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        await self._stop_listener()
        self.exit()

    async def on_unmount(self) -> None:
        self._stopping = True
        await self._stop_listener()
        self._close_log_file()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="DroidChat: Textual chat client for the FH-CSS acoustic modem"
    )
    parser.add_argument(
        "--profile",
        type=normalize_profile,
        default=os.environ.get("FHCSS_PROFILE", DEFAULT_PROFILE),
        help="modem profile: standard, fast, or robust (default standard)",
    )
    parser.add_argument(
        "--seed",
        default=os.environ.get("FHCSS_SEED", DEFAULT_SEED),
        help="hopping seed in decimal or 0x hex (default 0xACE1)",
    )
    parser.add_argument(
        "--log-file",
        default=None,
        help="write chat log lines to this file (mode set by --log-mode)",
    )
    parser.add_argument(
        "--log-mode",
        choices=("append", "overwrite"),
        default=DEFAULT_LOG_MODE,
        help="live log file mode (default append)",
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=DEFAULT_RETRIES,
        help="TX retries after the first attempt (default 2 -> 3 attempts)",
    )
    parser.add_argument(
        "--ack-timeout",
        type=float,
        default=None,
        help="ACK wait timeout in seconds (default depends on profile)",
    )
    parser.add_argument(
        "--gain",
        type=float,
        default=DEFAULT_GAIN,
        help="playback gain 0.1 to 2.0 (default 1.0)",
    )
    parser.add_argument(
        "--pre-roll",
        type=int,
        default=DEFAULT_PRE_ROLL_MS,
        help="playback silence before each frame in ms (default 2000)",
    )
    parser.add_argument(
        "--play-device",
        default="",
        help="PulseAudio playback device (default system)",
    )
    parser.add_argument(
        "--record-device",
        default="",
        help="PulseAudio capture device (default system)",
    )
    parser.add_argument(
        "--download-dir",
        default=None,
        help="directory for received files (default ~/Downloads)",
    )
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    try:
        seed = normalize_seed(args.seed)
        profile = normalize_profile(args.profile)
        if args.retries < 0 or args.retries > 10:
            raise ValueError("retries must be between 0 and 10")
        if args.ack_timeout is not None and not (0.1 <= args.ack_timeout <= 60.0):
            raise ValueError("ACK timeout must be between 0.1 and 60 seconds")
        if not (0.1 <= args.gain <= 2.0):
            raise ValueError("gain must be between 0.1 and 2.0")
        if not (0 <= args.pre_roll <= 5000):
            raise ValueError("pre-roll must be between 0 and 5000 ms")
    except ValueError as exc:
        parser.error(str(exc))
    DroidChatApp(
        profile=profile,
        seed=seed,
        log_file=args.log_file,
        log_mode=args.log_mode,
        retries=args.retries,
        ack_timeout=args.ack_timeout,
        gain=args.gain,
        pre_roll_ms=args.pre_roll,
        play_device=args.play_device,
        record_device=args.record_device,
        download_dir=args.download_dir,
    ).run()


if __name__ == "__main__":
    main()
