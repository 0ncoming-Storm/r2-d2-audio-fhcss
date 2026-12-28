# R2-D2 (audio FHCSS)

[![CI](https://github.com/0ncoming-Storm/r2-d2-audio-fhcss/actions/workflows/ci.yml/badge.svg)](https://github.com/0ncoming-Storm/r2-d2-audio-fhcss/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/0ncoming-Storm/r2-d2-audio-fhcss)](https://github.com/0ncoming-Storm/r2-d2-audio-fhcss/releases)
![SPARK proved](https://img.shields.io/badge/SPARK-794%20checks%20proved-brightgreen)
![License](https://img.shields.io/badge/license-MIT-blue)
![Ada 2022](https://img.shields.io/badge/Ada-2022-6b4fbb)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776ab)

**R2-D2 (audio FHCSS)** is an audible **frequency-hopping chirp spread spectrum
(FH-CSS)** modem written in Ada 2022 / SPARK, with a Python/Textual chat client
called **DroidChat**. It sends text and small files through sound: a speaker on
one computer and a microphone on another. No radio and no network link are
needed.

The modem has a SPARK-verified DSP, table data, framing, CRC, GF(256)
arithmetic, and Reed–Solomon core. The chat client adds live band meters, half-duplex squelch,
and an ACK/retry layer for unreliable acoustic links.

## Features

- **Audible FH-CSS waveform** — 16-ary chirp symbols in three 1 kHz bands from
  625 Hz to 3625 Hz.
- **SPARK-verified modem core** — 794 proof checks pass at GNATprove level 4.
- **Ada table data** — generated window and chirp tables are Ada constant
  arrays with constrained element types; SPARK proves every entry is in range.
  No C source files remain in the repository.
- **Reed–Solomon errors and erasures** — 32 parity bytes fix up to 16 unknown
  byte errors or up to 32 erased bytes. Low-confidence symbols become erasures.
- **Header repetition** — each header nibble is sent three times on channel 0
  and majority-voted before the CRC8 check.
- **ACK/retry chat protocol** — a receiver answers each message with an
  `ACK xxxx` frame (CRC16 of the payload). The sender waits and retries.
- **Bluetooth wake-up pre-roll** — playback sends 2 s of silence before each
  frame so a sleeping Bluetooth speaker can wake up first.
- **TUI with diagnostics** — live receiver state, active channel, SNR, band
  meters, lock/error counters, and a scrolling message log.
- **File loops and tests** — WAV transmit/receive paths plus loopback and mock
  TUI tests need no audio hardware.

## Quick start

### Requirements

- Linux desktop with PulseAudio (`libpulse`, `libpulse-simple` development files)
- [Alire](https://alire.ada.dev/) with a GNAT/SPARK toolchain
- GNATprove for the proof (optional for normal builds)
- Python 3.11+ and [`uv`](https://docs.astral.sh/uv/) for the TUI and tests

### Build

```sh
alr build --release
```

The modem binary is written to `bin/fhcss_modem`. Alire generates the local
`config/` files on build.

### First loopback (no audio hardware)

Create a WAV, add noise or silence a block if you want, then decode it:

```sh
bin/fhcss_modem --tx-text "Hello over sound" --out-wav hello.wav --json
bin/fhcss_modem --rx-wav hello.wav --json
```

### Run the chat client

Start the same command on both computers:

```sh
uv run --project tui python tui/droidchat.py
```

Both sides must use the same hopping seed. The default is `0xACE1`; press
`Ctrl+S` to change it. Enter sends a message. `Ctrl+Q` or `Ctrl+C` exits.

To build a single-file binary for the chat client:

```sh
cd tui
uv run --project . --with pyinstaller pyinstaller --onefile --name droidchat \
  --collect-all textual --collect-all rich \
  --distpath dist --workpath build --specpath build droidchat.py
```

Place `fhcss_modem` next to `droidchat`, or set `FHCSS_MODEM_BIN` to its path.

### Download a release

Linux x86_64 builds are attached to
[GitHub Releases](https://github.com/0ncoming-Storm/r2-d2-audio-fhcss/releases).
Each release contains `fhcss_modem`, `droidchat`, an archive with both binaries
and the documentation, and `SHA256SUMS`. To verify a download:

```sh
sha256sum -c SHA256SUMS
```

## CI and releases

- `.github/workflows/ci.yml` runs on pushes to `master`, pull requests, and
  manual dispatch. It builds the modem, checks the generated tables and SPARK
  proof receipt, runs the loopback and TUI tests, and checks the CLI. It does
  not run GNATprove.
- `.github/workflows/release.yml` runs when a `v*` tag is pushed. It builds
  `fhcss_modem`, freezes `droidchat`, checks the tables and proof receipt, runs
  the tests, packages the Linux x86_64 files, writes `SHA256SUMS`, and
  publishes a GitHub Release.
- To publish a new release: `git tag v0.2.0 && git push origin v0.2.0`.

## Protocol at a glance

| Item | Value |
|---|---|
| Audio | 48 kHz, 16-bit mono PCM |
| Modulation | 16-ary cyclic CSS chirp symbols |
| Symbol length | 32 ms (1536 samples), 5% Tukey taper |
| Raw bit rate | 125 bit/s |
| Channels | 3 × 1 kHz: 625–1625, 1625–2625, 2625–3625 Hz |
| Channel use | Preamble, SFD, and header on channel 0; payload hops |
| Hopping | 16-bit Galois LFSR, poly `0xB400`, default seed `0xACE1`; never repeats the previous channel |
| Preamble | 32 up-chirps (1024 ms) + 2 down-chirps for sync; lock needs at least 24 of 32 up-chirps |
| Header | 4 nibbles (payload length + CRC8), repeated 3× on channel 0 (12 symbols), majority vote before CRC8 |
| Payload | Up to 128 bytes |
| Reed–Solomon | Shortened RS over GF(256), primitive poly `0x11D`, 32 parity bytes |
| Errors and erasures | `2 * errors + erasures <= 32`: up to 16 unknown byte errors or 32 erased bytes |
| Erasure rule | Payload symbol SNR metric `< 0.15`; a silent symbol has metric `0`; a byte is erased if either nibble is erased |
| Outer check | CRC16 (`0xFFFF` init, poly `0x1021`) |
| Playback pre-roll | 2 s silence before each frame |

### Frame flow

```text
TX: text/file -> length + CRC8 header -> payload -> RS parity -> nibbles
              -> chirp symbols -> channel hopping -> WAV / PulseAudio
RX: microphone/WAV -> preamble lock -> SFD -> header majority + CRC8
              -> payload hop -> demosaic symbols + erasure marks
              -> Reed–Solomon errors/erasures -> CRC16 -> message
```

## ACK and retry

ACK/retry is implemented in the TUI and uses normal modem frames, so the modem
wire format does not change.

- A receiver answers each valid non-ACK message with an `ACK xxxx` frame.
  `xxxx` is the CRC16 of the received payload in lowercase hex.
- After playback, the sender starts its listener and waits up to 9 s for the
  matching ACK.
- If no matching ACK arrives, the sender retransmits the same frame, for up to
  three attempts in total.
- The log shows `ACK sent`, `ACK received`, retry, and missing-ACK messages.
- Text that matches `ACK xxxx` is reserved as a control frame.

## CLI reference

```sh
bin/fhcss_modem --tx-text "Hello" --out-wav hello.wav --json
bin/fhcss_modem --tx-file payload.bin --out-wav payload.wav
bin/fhcss_modem --tx-text "Hello" --play --json --seed 0xACE1
bin/fhcss_modem --rx-wav hello.wav --json
bin/fhcss_modem --listen --json
```

| Flag | Meaning |
|---|---|
| `--tx-text TEXT` | Modulate UTF-8 text (max 128 bytes) |
| `--tx-file PATH` | Modulate raw file bytes (max 128 bytes) |
| `--out-wav PATH` | Write a 48 kHz mono 16-bit WAV |
| `--play` | Play through PulseAudio |
| `--rx-wav PATH` | Decode a WAV file |
| `--listen` | Listen on the microphone continuously |
| `--seed 0xNNNN` | Hopping LFSR seed (default `0xACE1`) |
| `--json` | Emit JSON events on stdout |
| `--help` | Show usage |

JSON receive events include `payload`, `payload_hex`, `bytes`, `snr`, and
`fec_corrected` (zero to 32; erased bytes count as corrected positions).
`--listen --json` also emits a `levels` event about five times per second with
`state`, `channel`, `snr`, `rms`, `peak`, and the three band levels in dBFS.

## Verification

### Loopback and TUI tests

```sh
uv run --project tui --with pytest pytest \
  tests/test_loopback.py tests/test_tui_ack.py -q
```

- `tests/test_loopback.py` checks clean loopback, noise and echo, RS correction,
  erasure correction beyond 16 bytes, rejection beyond 32 erased bytes, header
  copy loss, custom seeds, and ACK frame loopback.
- `tests/test_tui_ack.py` uses a fake modem process to check CRC16, waiting for
  an ACK, retrying three times without an ACK, and automatic ACK replies.

Current result: **11 tests passed**. CI runs the same test command on each push
and pull request.

### Table data check

```sh
python3 scripts/gen_tables.py --check
```

The generator validates table lengths, finite values, value ranges, window
taper and symmetry, and compares its output with the checked-in files. It
writes Ada constant arrays with constrained element types in
`src/fhcss_tables.adb`, split into six 256-entry blocks per table so SPARK can
prove every entry is in range. CI runs this check on each push and pull
request.

### SPARK proof

Run the full proof locally after changing proof sources:

```sh
alr -n install gnatprove
export PATH="$HOME/.alire/bin:$PATH"
alr exec -- gnatprove -P fhcss_modem.gpr --level=4 -j 8 | tee /tmp/proof.log
python3 scripts/proof_receipt.py --record /tmp/proof.log
```

The GF(256) arithmetic used by Reed–Solomon is in `src/fhcss_gf.ads` and
`src/fhcss_gf.adb`, with SPARK contracts. Current result: **all 794 checks
proved** at level 4. See
[`docs/spark_proof_summary.txt`](docs/spark_proof_summary.txt) for the summary
and log tail.

CI does not run GNATprove. Instead, it runs `python3 scripts/proof_receipt.py
--check`. The receipt in `docs/proof_receipt.json` records the successful
result and SHA-256 fingerprints of every `src/` Ada file and
`fhcss_modem.gpr`. The check fails if a proof file changed without a new
receipt, or if the proof summary does not contain the same result. This saves
CI minutes but relies on the receipt being recorded honestly; it is not a
cryptographic proof that GNATprove ran.

The current build was verified with WAV loopbacks and mock TUI tests; it has
not been re-tested over air since the erasure and ACK changes.

## Chat client details

The TUI starts `fhcss_modem --listen --json` as a subprocess and stops the
listener while the speaker is active (half-duplex squelch). It displays:

- receiver state, active channel, live SNR, lock and error counters;
- three input-band meters for 625–1625, 1625–2625, and 2625–3625 Hz in dBFS RMS;
- a message log with TX/RX details and ACK/retry status.

### Tips for acoustic links

- Check that the other computer's signal appears in all three band meters and
  is well above the noise floor.
- Built-in laptop speakers can distort or smear the chirps. In earlier tests,
  an external Bluetooth speaker worked better with the 2 s pre-roll.
- Keep the microphone gain reasonable to avoid clipping.
- Both ends must use the same seed.
- Use `--rx-wav` loopbacks to check a recorded signal when a live link fails.

## Repository layout

```text
.github/workflows/      CI and tag-release workflows
src/                    Ada 2022 / SPARK modem sources
scripts/gen_tables.py   Generates chirp/window tables (supports --check)
scripts/proof_receipt.py  Records and checks the SPARK proof receipt
tests/test_loopback.py  WAV loopback tests
tests/test_tui_ack.py   TUI ACK/retry tests with a fake modem
tui/droidchat.py        Textual chat client
docs/spark_proof_summary.txt  GNATprove summary
docs/proof_receipt.json Proof result and source fingerprints
alire.toml              Alire crate metadata
fhcss_modem.gpr         GNAT project file
```

There are no C source files in the repository. The modem still links the
system math library and PulseAudio. Build output directories (`bin/`, `obj/`,
`gnatprove/`, `dist/`, TUI build folders) are ignored by git.

## License

MIT — see [`LICENSE`](LICENSE).
