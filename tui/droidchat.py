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

import asyncio
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Optional

from rich.markup import escape
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Input, RichLog, Static

APP_TITLE = "DroidChat"
DEFAULT_SEED = "0xACE1"
MAX_MESSAGE = 128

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
MAX_TX_ATTEMPTS = 3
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


def band_label(index: int) -> str:
    lo = BAND_BASE_HZ + BAND_WIDTH_HZ * index
    hi = lo + BAND_WIDTH_HZ
    return f"{lo:4d}-{hi:4d} Hz"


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
    """

    BINDINGS = [
        Binding("ctrl+s", "change_seed", "Seed"),
        Binding("ctrl+q", "quit_app", "Quit"),
        Binding("ctrl+c", "quit_app", "Quit"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.seed = normalize_seed(os.environ.get("FHCSS_SEED", DEFAULT_SEED))
        self._listener: Optional[asyncio.subprocess.Process] = None
        self._listener_tasks: list[asyncio.Task[None]] = []
        self._tx_busy = False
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

    # ------------------------------------------------------------------ UI
    def compose(self) -> ComposeResult:
        yield Static(APP_TITLE + " — FH-CSS acoustic modem", id="title")
        with Horizontal(id="bar"):
            yield Static("", id="seed-label")
            yield Static("", id="status-label")
        yield Static("", id="info")
        with Vertical(id="spectrum"):
            yield Static(
                "INPUT BANDS — 625 to 3625 Hz, dBFS RMS, 32 DFT bins per band",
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
            "Enter send · Ctrl+S seed · Ctrl+Q / Ctrl+C quit", id="hints"
        )

    async def on_mount(self) -> None:
        self._log_handle = self.query_one("#log", RichLog)
        self._refresh_header("starting")
        self._render_info()
        self._render_levels()
        self._log("STATS", f"seed {self.seed}")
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
        if self._log_handle is None:
            return
        styles = {
            "TX": "bold cyan",
            "RX": "bold green",
            "STATS": "yellow",
            "ERR": "bold red",
        }
        style = styles.get(tag, "white")
        stamp = time.strftime("%H:%M:%S")
        self._log_handle.write(
            f"[dim]{stamp}[/] [{style}][{tag}][/{style}] {escape(text)}"
        )

    def _refresh_header(self, status: Optional[str] = None) -> None:
        try:
            self.query_one("#seed-label", Static).update(f"seed {self.seed}")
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
            ch_txt = f"{ch} ({band_label(ch)})"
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
            f"[bold]rx[/] {self._rx_count}"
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
                f"{marker} [cyan]Ch {index} {band_label(index)}[/]  "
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
        self._render_info()
        self._render_levels()
        if not self._tx_busy:
            if self._rx_state == "header":
                self._set_status("receiving header")
            elif self._rx_state == "payload":
                self._set_status("receiving payload")
            elif self._rx_state == "searching":
                self._set_status("listening")

    # ----------------------------------------------------------- listener
    async def _start_listener(self, allow_busy: bool = False) -> None:
        if self._stopping or self._modem_bin is None or (self._tx_busy and not allow_busy):
            return
        if self._listener is not None and self._listener.returncode is None:
            return
        assert self._modem_bin is not None
        try:
            proc = await asyncio.create_subprocess_exec(
                self._modem_bin,
                "--listen",
                "--json",
                "--seed",
                self.seed,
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
            self._rx_count += 1
            if isinstance(snr, (int, float)) and not isinstance(snr, bool):
                self._last_rx_snr = float(snr)
                snr_txt = f"{self._last_rx_snr:.1f} dB"
            else:
                snr_txt = "--"
                self._last_rx_snr = None
            self._last_rx_fec = int(corrected) if isinstance(corrected, int) else 0
            detail = f"SNR {snr_txt}, {size} B, RS corrected {self._last_rx_fec}"
            self._log("RX", f"{payload}  ({detail})")
            if hexstr:
                self._log("STATS", f"rx hex {hexstr}")
            self._rx_state = "searching"
            self._active_channel = None
            self._live_snr = None
            self._render_info()
            self._render_levels()
            self._set_status("listening")
            raw = bytes.fromhex(hexstr) if hexstr else payload.encode("utf-8")
            self._begin_ack(raw)
        elif kind == "status":
            msg = str(event.get("msg", ""))
            if msg == "listening":
                self._rx_state = "searching"
                self._active_channel = None
                self._live_snr = None
                self._render_info()
                self._render_levels()
                self._set_status("listening")
            elif msg == "PREAMBLE LOCKED":
                self._locks += 1
                self._rx_state = "locked"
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
                self._log(
                    "STATS",
                    f"header CRC error ({self._header_errors}) — check seed, "
                    "volume, and band levels",
                )
                self._render_info()
                self._render_levels()
                self._set_status("listening")
            elif msg == "payload CRC error":
                self._payload_errors += 1
                self._rx_state = "searching"
                self._active_channel = None
                self._live_snr = None
                self._log(
                    "STATS",
                    f"payload CRC error ({self._payload_errors}) — frame dropped "
                    "after RS/CRC check",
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
        if self._stopping or self._tx_busy or self._modem_bin is None:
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
                self._modem_bin,
                "--tx-text",
                ack_text,
                "--play",
                "--json",
                "--seed",
                self.seed,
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
                    msg_input.disabled = self._modem_bin is None
                    msg_input.focus()

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        text = event.value
        event.input.value = ""
        await self._send_text(text)

    async def _send_text(self, text: str) -> None:
        if self._tx_busy or self._stopping:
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
        duration = symbols * SYMBOL_MS / 1000.0
        self._log("TX", text)
        self._log(
            "STATS",
            f"TX {len(payload_bytes)} B, {symbols} symbols, {duration:.2f} s, "
            f"seed {self.seed}",
        )
        expected_ack = ack_text_for(payload_bytes)
        acknowledged = False
        try:
            for attempt in range(1, MAX_TX_ATTEMPTS + 1):
                if self._stopping:
                    break
                if attempt > 1:
                    self._log(
                        "STATS",
                        f"TX retry {attempt}/{MAX_TX_ATTEMPTS} (no ACK)",
                    )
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
                    proc = await asyncio.create_subprocess_exec(
                        self._modem_bin,
                        "--tx-text",
                        text,
                        "--play",
                        "--json",
                        "--seed",
                        self.seed,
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
                    await asyncio.wait_for(ack_event.wait(), timeout=ACK_TIMEOUT_S)
                    acknowledged = True
                except asyncio.TimeoutError:
                    self._log("STATS", f"no ACK within {ACK_TIMEOUT_S:.1f} s")
                finally:
                    self._ack_event = None
                    self._ack_expected = None
                if acknowledged:
                    self._log(
                        "STATS",
                        f"ACK received ({expected_ack}) on attempt "
                        f"{attempt}/{MAX_TX_ATTEMPTS}",
                    )
                    break
            if not acknowledged and not self._stopping:
                self._log("ERR", f"no ACK after {MAX_TX_ATTEMPTS} attempts")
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
                    msg_input.disabled = self._modem_bin is None
                    msg_input.focus()

    # -------------------------------------------------------------- actions
    def action_change_seed(self) -> None:
        if self._tx_busy or self._stopping:
            return
        self.push_screen(SeedScreen(self.seed), self._apply_seed)

    def _apply_seed(self, seed: Optional[str]) -> None:
        if seed is None or seed == self.seed:
            return
        self.seed = seed
        self._log("STATS", f"seed changed to {seed}")
        self._refresh_header()

        async def restart() -> None:
            await self._stop_listener()
            await self._start_listener()

        self.run_worker(restart(), exclusive=True)

    async def action_quit_app(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        await self._stop_listener()
        self.exit()

    async def on_unmount(self) -> None:
        self._stopping = True
        await self._stop_listener()


def main() -> None:
    DroidChatApp().run()


if __name__ == "__main__":
    main()
