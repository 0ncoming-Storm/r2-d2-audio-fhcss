"""End-to-end loopback tests for the FH-CSS acoustic modem CLI.

Run with:  pytest tests/test_loopback.py -q
The tests use only the standard library and the built fhcss_modem binary.
"""

from __future__ import annotations

import array
import json
import math
import os
import random
import shutil
import subprocess
import sys
import wave
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
PAYLOAD = "SPARK Acoustic Test"
PREAMBLE_SYMBOLS = 32
SFD_SYMBOLS = 2
HEADER_SYMBOLS = 4
HEADER_REPETITIONS = 3
HEADER_WIRE_SYMBOLS = HEADER_SYMBOLS * HEADER_REPETITIONS
PAYLOAD_SYMBOL_START = PREAMBLE_SYMBOLS + SFD_SYMBOLS + HEADER_WIRE_SYMBOLS
SYMBOL_SAMPLES = 1536


def modem_bin() -> str:
    env = os.environ.get("FHCSS_MODEM_BIN")
    if env:
        return env
    candidate = REPO_ROOT / "bin" / "fhcss_modem"
    if candidate.is_file():
        return str(candidate)
    found = shutil.which("fhcss_modem")
    if found:
        return found
    pytest.skip("fhcss_modem binary not built")


def run_modem(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [modem_bin(), *args],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def parse_events(stdout: str) -> list[dict]:
    events = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        events.append(json.loads(line))
    return events


def mix_noise_and_echo(
    src: Path,
    dst: Path,
    *,
    noise_sigma: float = 0.08,
    echo_gain: float = 0.35,
    delay_ms: float = 30.0,
    seed: int = 1234,
) -> None:
    """Add white noise and a delayed echo, then write a 48 kHz mono WAV."""
    with wave.open(str(src), "rb") as w:
        assert w.getnchannels() == 1
        assert w.getsampwidth() == 2
        assert w.getframerate() == 48000
        frames = w.readframes(w.getnframes())
    samples = array.array("h")
    samples.frombytes(frames)
    if sys.byteorder == "big":
        samples.byteswap()

    rng = random.Random(seed)
    delay = int(48000 * delay_ms / 1000.0)
    sigma = noise_sigma * 32767.0
    n = len(samples)
    mixed = [0.0] * n
    for i, value in enumerate(samples):
        y = value + rng.gauss(0.0, sigma)
        if delay > 0 and i >= delay:
            y += echo_gain * samples[i - delay]
        mixed[i] = y

    peak = 32767.0
    out = array.array(
        "h",
        (int(max(-peak, min(peak, round(v)))) for v in mixed),
    )
    if sys.byteorder == "big":
        out.byteswap()
    with wave.open(str(dst), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes(out.tobytes())


def zero_symbols(src: Path, dst: Path, sym_start: int, sym_count: int) -> None:
    """Zero a range of 1536-sample symbols in a 48 kHz mono WAV."""
    with wave.open(str(src), "rb") as w:
        frames = w.readframes(w.getnframes())
    samples = array.array("h")
    samples.frombytes(frames)
    if sys.byteorder == "big":
        samples.byteswap()
    start = sym_start * SYMBOL_SAMPLES
    end = min(len(samples), (sym_start + sym_count) * SYMBOL_SAMPLES)
    for i in range(start, end):
        samples[i] = 0
    if sys.byteorder == "big":
        samples.byteswap()
    with wave.open(str(dst), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes(samples.tobytes())


def test_loopback_noise_and_echo(tmp_path: Path) -> None:
    tx_wav = tmp_path / "tx.wav"
    rx_wav = tmp_path / "rx.wav"

    tx = run_modem("--tx-text", PAYLOAD, "--out-wav", str(tx_wav), "--json")
    assert tx.returncode == 0, tx.stderr
    assert tx_wav.is_file()
    tx_events = parse_events(tx.stdout)
    assert {"type": "status", "msg": "wav written"} in tx_events

    with wave.open(str(tx_wav), "rb") as w:
        assert w.getnchannels() == 1
        assert w.getsampwidth() == 2
        assert w.getframerate() == 48000

    mix_noise_and_echo(tx_wav, rx_wav)

    rx = run_modem("--rx-wav", str(rx_wav), "--json")
    assert rx.returncode == 0, rx.stderr
    events = parse_events(rx.stdout)
    rx_events = [ev for ev in events if ev.get("type") == "rx"]
    assert rx_events, f"no rx event; events={events}"
    assert rx_events[0]["payload"] == PAYLOAD
    assert rx_events[0]["bytes"] == len(PAYLOAD)
    assert rx_events[0]["payload_hex"] == PAYLOAD.encode().hex()
    assert isinstance(rx_events[0].get("snr"), (int, float))
    assert rx_events[0]["snr"] > 0.0
    assert rx_events[0].get("fec_corrected", 0) >= 0
    assert any(
        ev.get("type") == "status" and ev.get("msg") == "PREAMBLE LOCKED"
        for ev in events
    )


def test_rs_corrects_symbol_errors(tmp_path: Path) -> None:
    tx_wav = tmp_path / "rs_tx.wav"
    rx_wav = tmp_path / "rs_rx.wav"
    text = "Reed Solomon Test"
    tx = run_modem("--tx-text", text, "--out-wav", str(tx_wav), "--json")
    assert tx.returncode == 0, tx.stderr

    # Frame symbols: 32 preamble + 2 SFD + 12 header, then 2 symbols/byte.
    zero_symbols(tx_wav, rx_wav, PAYLOAD_SYMBOL_START + 2 * 5, 2)
    rx = run_modem("--rx-wav", str(rx_wav), "--json")
    assert rx.returncode == 0, rx.stderr
    events = parse_events(rx.stdout)
    rx_events = [ev for ev in events if ev.get("type") == "rx"]
    assert rx_events, f"no rx event; events={events}"
    assert rx_events[0]["payload"] == text
    assert 1 <= rx_events[0]["fec_corrected"] <= 16


def test_rs_rejects_too_many_errors(tmp_path: Path) -> None:
    tx_wav = tmp_path / "rs_bad_tx.wav"
    rx_wav = tmp_path / "rs_bad_rx.wav"
    tx = run_modem("--tx-text", PAYLOAD, "--out-wav", str(tx_wav), "--json")
    assert tx.returncode == 0, tx.stderr

    # Zero 68 payload symbols: 34 erased bytes, beyond the RS limit of 32.
    zero_symbols(tx_wav, rx_wav, PAYLOAD_SYMBOL_START, 68)
    rx = run_modem("--rx-wav", str(rx_wav), "--json")
    assert rx.returncode == 0, rx.stderr
    events = parse_events(rx.stdout)
    assert not any(ev.get("type") == "rx" for ev in events)
    assert any(
        ev.get("type") == "status" and ev.get("msg") == "payload CRC error"
        for ev in events
    )


def test_erasures_correct_more_than_16_bytes(tmp_path: Path) -> None:
    tx_wav = tmp_path / "erasure_tx.wav"
    rx_wav = tmp_path / "erasure_rx.wav"
    tx = run_modem("--tx-text", PAYLOAD, "--out-wav", str(tx_wav), "--json")
    assert tx.returncode == 0, tx.stderr

    # Zero 62 payload symbols: 31 silent bytes, more than the 16 byte errors
    # a single codeword can fix without erasure marks. Low-confidence symbols
    # are marked as erasures and RS can correct up to 32 of them.
    zero_symbols(tx_wav, rx_wav, PAYLOAD_SYMBOL_START, 62)
    rx = run_modem("--rx-wav", str(rx_wav), "--json")
    assert rx.returncode == 0, rx.stderr
    events = parse_events(rx.stdout)
    rx_events = [ev for ev in events if ev.get("type") == "rx"]
    assert rx_events, f"no rx event; events={events}"
    assert rx_events[0]["payload"] == PAYLOAD
    assert 17 <= rx_events[0]["fec_corrected"] <= 32


def test_header_survives_missing_copy(tmp_path: Path) -> None:
    tx_wav = tmp_path / "hdr_tx.wav"
    rx_wav = tmp_path / "hdr_rx.wav"
    tx = run_modem("--tx-text", PAYLOAD, "--out-wav", str(tx_wav), "--json")
    assert tx.returncode == 0, tx.stderr

    # The header is sent three times on channel 0. Zero the first copy of all
    # four header nibbles; majority vote must recover the header.
    zero_symbols(tx_wav, rx_wav, PREAMBLE_SYMBOLS + SFD_SYMBOLS, HEADER_SYMBOLS)
    rx = run_modem("--rx-wav", str(rx_wav), "--json")
    assert rx.returncode == 0, rx.stderr
    events = parse_events(rx.stdout)
    assert any(
        ev.get("type") == "rx" and ev.get("payload") == PAYLOAD
        for ev in events
    )


def test_ack_frame_loopback(tmp_path: Path) -> None:
    tx_wav = tmp_path / "ack_tx.wav"
    rx_wav = tmp_path / "ack_rx.wav"
    ack = "ACK 29b1"
    tx = run_modem("--tx-text", ack, "--out-wav", str(tx_wav), "--json")
    assert tx.returncode == 0, tx.stderr
    rx = run_modem("--rx-wav", str(tx_wav), "--json")
    assert rx.returncode == 0, rx.stderr
    events = parse_events(rx.stdout)
    assert any(
        ev.get("type") == "rx" and ev.get("payload") == ack for ev in events
    )


def test_custom_seed_roundtrip(tmp_path: Path) -> None:
    tx_wav = tmp_path / "seed.wav"
    text = "Seed check 42!"
    tx = run_modem(
        "--tx-text", text, "--seed", "0x1234", "--out-wav", str(tx_wav), "--json"
    )
    assert tx.returncode == 0, tx.stderr

    rx = run_modem("--rx-wav", str(tx_wav), "--seed", "0x1234", "--json")
    assert rx.returncode == 0, rx.stderr
    assert any(
        ev.get("type") == "rx" and ev.get("payload") == text
        for ev in parse_events(rx.stdout)
    )

    # The default seed must not decode a frame sent with another seed.
    wrong = run_modem("--rx-wav", str(tx_wav), "--json")
    assert wrong.returncode == 0, wrong.stderr
    assert not any(ev.get("type") == "rx" for ev in parse_events(wrong.stdout))


@pytest.mark.parametrize(
    "profile, symbol_samples",
    [("standard", 1536), ("fast", 1024), ("robust", 3072)],
)
def test_profiles_roundtrip(
    tmp_path: Path, profile: str, symbol_samples: int
) -> None:
    tx_wav = tmp_path / f"{profile}.wav"
    text = f"Profile {profile} OK"
    tx = run_modem(
        "--profile",
        profile,
        "--tx-text",
        text,
        "--out-wav",
        str(tx_wav),
        "--json",
    )
    assert tx.returncode == 0, tx.stderr
    expected_symbols = (
        PREAMBLE_SYMBOLS
        + SFD_SYMBOLS
        + HEADER_WIRE_SYMBOLS
        + 2 * (len(text) + 2 + 32)
    )
    with wave.open(str(tx_wav), "rb") as w:
        assert w.getframerate() == 48000
        assert w.getnframes() == expected_symbols * symbol_samples

    rx = run_modem(
        "--profile", profile, "--rx-wav", str(tx_wav), "--json"
    )
    assert rx.returncode == 0, rx.stderr
    events = parse_events(rx.stdout)
    assert any(
        ev.get("type") == "rx" and ev.get("payload") == text for ev in events
    )

    # The slow alias selects the robust profile.
    if profile == "robust":
        alias = run_modem(
            "--profile", "slow", "--rx-wav", str(tx_wav), "--json"
        )
        assert alias.returncode == 0, alias.stderr
        assert any(
            ev.get("type") == "rx" and ev.get("payload") == text
            for ev in parse_events(alias.stdout)
        )


def test_raw_file_loopback(tmp_path: Path) -> None:
    raw_file = tmp_path / "chunk.bin"
    data = bytes([0, 1, 2, 127, 128, 255, 65, 66, 0, 99] * 6)
    raw_file.write_bytes(data)
    tx_wav = tmp_path / "raw.wav"
    tx = run_modem(
        "--profile", "fast", "--tx-file", str(raw_file),
        "--out-wav", str(tx_wav), "--json",
    )
    assert tx.returncode == 0, tx.stderr
    rx = run_modem(
        "--profile", "fast", "--rx-wav", str(tx_wav), "--json"
    )
    assert rx.returncode == 0, rx.stderr
    events = parse_events(rx.stdout)
    rx_events = [ev for ev in events if ev.get("type") == "rx"]
    assert rx_events, f"no rx event; events={events}"
    assert rx_events[0]["payload_hex"] == data.hex()
    assert rx_events[0]["bytes"] == len(data)


def test_audio_option_validation_and_help(tmp_path: Path) -> None:
    wav = tmp_path / "out.wav"
    ok = run_modem(
        "--tx-text", "Hi", "--out-wav", str(wav),
        "--gain", "0.5", "--pre-roll", "0", "--play-device", "speaker-x",
        "--record-device", "mic-y", "--level-warnings", "--json",
    )
    assert ok.returncode == 0, ok.stderr
    bad_gain = run_modem("--tx-text", "Hi", "--out-wav", str(wav), "--gain", "2.1")
    assert bad_gain.returncode != 0
    assert "gain" in bad_gain.stderr
    bad_pre = run_modem("--tx-text", "Hi", "--out-wav", str(wav), "--pre-roll", "6000")
    assert bad_pre.returncode != 0
    assert "pre-roll" in bad_pre.stderr
    help_run = run_modem("--help")
    assert help_run.returncode == 0
    for flag in ("--play-device", "--record-device", "--gain", "--pre-roll", "--level-warnings"):
        assert flag in help_run.stdout


def test_profile_mismatch_and_invalid_profile(tmp_path: Path) -> None:
    tx_wav = tmp_path / "standard.wav"
    tx = run_modem(
        "--profile", "standard", "--tx-text", PAYLOAD,
        "--out-wav", str(tx_wav), "--json",
    )
    assert tx.returncode == 0, tx.stderr

    wrong = run_modem(
        "--profile", "fast", "--rx-wav", str(tx_wav), "--json"
    )
    assert wrong.returncode == 0, wrong.stderr
    assert not any(ev.get("type") == "rx" for ev in parse_events(wrong.stdout))

    bad = run_modem(
        "--profile", "nope", "--tx-text", "Hi", "--out-wav", str(tx_wav)
    )
    assert bad.returncode != 0
    assert "unknown profile" in bad.stderr
