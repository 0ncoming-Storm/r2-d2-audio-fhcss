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
Audio is 48 kHz, 16-bit mono PCM via PulseAudio (`pa_simple`).

## TUI

```sh
uv run --project tui python tui/droidchat.py
```

The client starts `fhcss_modem --listen --json` as a subprocess. Enter sends
a message (half-duplex squelch stops the listener during transmit), `Ctrl+S`
changes the hopping seed, and `Ctrl+Q` / `Ctrl+C` exits cleanly. Set
`FHCSS_MODEM_BIN` to point at another modem binary.
