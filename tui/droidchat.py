#!/usr/bin/env python3
"""DroidChat: Textual chat client for the FH-CSS acoustic modem.

Runs `fhcss_modem --listen --json` as a subprocess, shows received and
transmitted messages in a scrolling log, and plays outgoing messages through
PulseAudio.  The listener is stopped while transmitting (half-duplex squelch).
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
        self._stopping = False
        self._modem_bin: Optional[str] = None
        self._log_handle: Optional[RichLog] = None

    # ------------------------------------------------------------------ UI
    def compose(self) -> ComposeResult:
        yield Static(APP_TITLE + " — FH-CSS acoustic modem", id="title")
        with Horizontal(id="bar"):
            yield Static("", id="seed-label")
            yield Static("", id="status-label")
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
            color = "red" if error else ("#f2c46d" if "TX" in text else "#8ee68e")
            lbl.update(f"[{color}]{escape(text)}[/]")
        except Exception:
            pass

    # ----------------------------------------------------------- listener
    async def _start_listener(self) -> None:
        if self._stopping or self._modem_bin is None or self._tx_busy:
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
        if self._tx_busy:
            return  # squelched during TX
        kind = event.get("type")
        if kind == "rx":
            payload = event.get("payload", "")
            snr = event.get("snr")
            corrected = event.get("fec_corrected", 0)
            size = event.get("bytes", len(payload))
            detail = f"SNR {snr:.1f} dB, {size} B, {corrected} FEC" if isinstance(snr, (int, float)) else f"{size} B"
            self._log("RX", f"{payload}  ({detail})")
            self._set_status("listening")
        elif kind == "status":
            msg = str(event.get("msg", ""))
            if msg == "listening":
                self._set_status("listening")
            elif msg == "PREAMBLE LOCKED":
                self._log("STATS", "preamble locked — receiving")
                self._set_status("receiving")
            elif msg == "header CRC error":
                self._log("STATS", "header CRC error (wrong seed or noise?)")
                self._set_status("listening")
            elif msg == "payload CRC error":
                self._log("STATS", "payload CRC error (frame dropped)")
                self._set_status("listening")
            elif msg == "rx complete":
                self._set_status("listening")
            else:
                self._log("STATS", msg)

    # --------------------------------------------------------------- sending
    async def on_input_submitted(self, event: Input.Submitted) -> None:
        text = event.value
        event.input.value = ""
        await self._send_text(text)

    async def _send_text(self, text: str) -> None:
        if self._tx_busy or self._stopping:
            return
        if not text:
            return
        if len(text.encode("utf-8")) > MAX_MESSAGE:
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

        # Half-duplex squelch: release the microphone before keying the speaker.
        await self._stop_listener()
        self._log("TX", text)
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
            if proc.returncode != 0:
                detail = err.decode("utf-8", errors="replace").strip() or out.decode(
                    "utf-8", errors="replace"
                ).strip()
                self._log("ERR", f"TX failed (exit {proc.returncode}): {detail}")
            else:
                for line in out.decode("utf-8", errors="replace").splitlines():
                    try:
                        ev = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if ev.get("type") == "status" and ev.get("msg") == "playback complete":
                        pass
                self._log("STATS", "TX playback complete")
        except OSError as exc:
            self._log("ERR", f"cannot start modem: {exc}")
        finally:
            self._tx_busy = False
            if not self._stopping:
                await self._start_listener()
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
