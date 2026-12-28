# FH-CSS Acoustic Modem Suite

SPARK-verified frequency-hopping chirp spread spectrum (FH-CSS) audible
acoustic modem (`fhcss_modem`) with a Python/Textual chat client
(`droidchat`).

## Layout

- `src/` — Ada 2022 + SPARK DSP, framing, Reed–Solomon FEC, CRC, decoder, PulseAudio CLI
- `scripts/gen_tables.py` — generates C chirp/window tables and accessors
- `tests/test_loopback.py` — acoustic loopback test with noise and echo
- `tui/droidchat.py` — Textual chat client using `fhcss_modem --listen --json`
- `docs/spark_proof_summary.txt` — GNATprove verification summary
- `dist/fhcss-suite/` — packaged release binaries and run instructions

## Build and verify

```sh
alr build --release
alr exec -- gnatprove -P fhcss_modem.gpr --level=4 -j 8
uv run --project tui --with pytest pytest tests/test_loopback.py -q
```

Frequency plan: 3 channels of 1 kHz each from 625 Hz to 3625 Hz
(625–1625, 1625–2625, 2625–3625 Hz). The preamble, sync, and header use
channel 0; only the payload hops between the three lower bands.

Modulation: 16-ary chirp symbols, 32 ms each (1536 samples at 48 kHz), which
gives 125 bit/s raw bit rate. Slower symbols add energy per chirp for better
reception over speakers and microphones.

Preamble: 32 up-chirps (1024 ms) followed by 2 down-chirps for sync. The lock
detector accepts at least 24 of the 32 preamble chirps before checking the
sync word.

Header: 4 nibbles (payload length and CRC8), sent three times on channel 0
(12 symbols, 384 ms). The receiver majority-votes each nibble before the
CRC8 check, so one bad copy per nibble is tolerated.

Payload protection: shortened Reed–Solomon over GF(256), 32 parity bytes
(corrects up to 16 byte errors), followed by CRC16 detection. No Hamming
code is used.

Proof status: see `docs/spark_proof_summary.txt`. The level-2 DSP-only run
previously hit the default 5 s per-check prover limit on 3 checks.

## CLI

```sh
bin/fhcss_modem --tx-text "Hello" --out-wav hello.wav --json
bin/fhcss_modem --tx-text "Hello" --play --json --seed 0xACE1
bin/fhcss_modem --rx-wav hello.wav --json
bin/fhcss_modem --listen --json
```

Options: `--tx-text TEXT`, `--tx-file PATH`, `--out-wav PATH`, `--play`,
`--rx-wav PATH`, `--listen`, `--seed 0xNNNN`, `--json`.
Audio is 48 kHz, 16-bit mono PCM via PulseAudio (`pa_simple`). Playback
sends 2 s of silence before the frame, so a sleeping Bluetooth speaker can
wake up before the preamble starts.

## TUI

```sh
uv run --project tui python tui/droidchat.py
```

The client starts `fhcss_modem --listen --json` as a subprocess. It shows a
live receiver info line (state, active channel, SNR, lock/error counters),
and a 3-row input meter for the 625–1625, 1625–2625, and 2625–3625 Hz bands
in dBFS RMS. Enter sends a message (half-duplex
squelch stops the listener during transmit), `Ctrl+S` changes the hopping
seed, and `Ctrl+Q` / `Ctrl+C` exits cleanly. Set `FHCSS_MODEM_BIN` to point
at another modem binary.

`--listen --json` emits a `levels` event about five times per second with
`state`, `channel`, `snr`, `rms`, `peak`, and the three `levels` in dBFS.
