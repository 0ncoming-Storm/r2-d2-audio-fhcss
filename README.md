# R2-D2 (audio FHCSS)

[![CI](https://github.com/0ncoming-Storm/r2-d2-audio-fhcss/actions/workflows/ci.yml/badge.svg)](https://github.com/0ncoming-Storm/r2-d2-audio-fhcss/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/0ncoming-Storm/r2-d2-audio-fhcss)](https://github.com/0ncoming-Storm/r2-d2-audio-fhcss/releases)
![SPARK proved](https://img.shields.io/badge/SPARK-2136%20checks%20proved-brightgreen)
![License](https://img.shields.io/badge/license-MIT-blue)
![Ada 2022](https://img.shields.io/badge/Ada-2022-6b4fbb)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776ab)

**R2-D2 (audio FHCSS)** is an audible **frequency-hopping chirp spread spectrum
(FH-CSS)** modem written in Ada 2022 / SPARK, with a Python/Textual chat client
called **DroidChat**. It sends text and files through sound: a speaker on one
computer and a microphone on another. No radio and no network link are needed.

The modem has a SPARK-verified DSP, table data, framing, CRC, GF(256)
arithmetic, and Reed–Solomon core. The chat client adds live band meters,
half-duplex squelch, mismatch hints, ACK/retry with duplicate suppression,
chunked file transfer, an acoustic self-test, and audio/log settings.

## Features

- **Three modulation profiles** — `standard` (32 ms, 3×1 kHz, 625–3625 Hz,
  125 bit/s), `fast` (21.33 ms, 3×1.5 kHz, 656.25–5156.25 Hz, 187.5 bit/s),
  and `robust` (64 ms, 3×500 Hz, 625–2125 Hz, 62.5 bit/s; alias `slow`). Both
  ends must use the same profile.
- **Audible FH-CSS waveform** — 16-ary chirp symbols with 5% Tukey taper.
- **SPARK-verified modem core** — 2136 proof checks pass at
  GNATprove level 4.
- **Ada table data** — generated window and chirp tables for all three profiles
  are Ada constant arrays with constrained element types; SPARK proves every
  entry is in range. No C source files remain in the repository.
- **Reed–Solomon errors and erasures** — 32 parity bytes fix up to 16 unknown
  byte errors or up to 32 erased bytes. Low-confidence symbols become erasures.
  The `fast` receiver uses a higher erasure threshold (0.30) for better
  acoustic margin.
- **Header repetition** — each header nibble is sent three times on channel 0
  and majority-voted before the CRC8 check.
- **ACK/retry chat protocol** — a receiver answers each non-ACK frame with an
  `ACK xxxx` frame (CRC16 of the payload). The sender waits and retries with a
  random delay. The retry count and ACK timeout are configurable.
- **Duplicate suppression** — a repeated received payload within 30 s is logged
  as a duplicate, is not shown or delivered again, and still gets an ACK so the
  sender can stop retrying.
- **Mismatch hints** — the TUI warns when strong audio arrives without a
  preamble lock, and on header/payload CRC errors, to check the profile, seed,
  volume, and microphone levels.
- **Chunked file transfer** — the TUI splits files into 64-byte chunks with a
  `FT1!` header, transfer ID, index/count, size, CRC32, and file name. Each
  chunk is ACKed, duplicate chunks are suppressed, and received files are
  reassembled, checked, and saved to the download directory.
- **Audio options** — choose PulseAudio playback and capture devices, playback
  gain, and pre-roll silence. The modem and TUI show level warnings.
- **Bluetooth wake-up pre-roll** — playback sends 2 s of silence by default
  before each frame so a sleeping Bluetooth speaker can wake up; change it with
  `--pre-roll`.
- **TUI with diagnostics, settings, and self-test** — live receiver state,
  active channel, SNR, profile-aware band meters, lock/error/duplicate/retry
  counters, a scrolling message log, hex payloads in saved logs, log
  append/overwrite modes, `Ctrl+O` save-log, `Ctrl+R` save-last-RX, `Ctrl+P`
  settings, and a `Ctrl+T` acoustic self-test.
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

The modem binary is written to `bin/fhcss_modem`. The same binary supports all
three profiles; select one with `--profile`. Alire generates the local
`config/` files on build.

### First loopback (no audio hardware)

Create a WAV, add noise or silence a block if you want, then decode it:

```sh
bin/fhcss_modem --tx-text "Hello over sound" --out-wav hello.wav --json
bin/fhcss_modem --rx-wav hello.wav --json
bin/fhcss_modem --profile fast --tx-text "Hello over sound" --out-wav fast.wav --json
bin/fhcss_modem --profile fast --rx-wav fast.wav --json
```

### Run the chat client

Start the same command on both computers:

```sh
uv run --project tui python tui/droidchat.py
uv run --project tui python tui/droidchat.py --profile fast --log-file chat.log
```

Both sides must use the same hopping seed and profile. The default profile is
`standard`; choose `fast` or `robust` with `--profile` on both computers.

| Key | Action |
|---|---|
| `Enter` | Send the message in the input line |
| `Ctrl+P` | Open settings (profile, seed, retries, timeout, gain, pre-roll, devices, log mode, download directory) |
| `Ctrl+F` | Attach a file to send in ACKed chunks |
| `Ctrl+T` | Run the acoustic self-test (current profile or all profiles, 1–20 trials each) |
| `Ctrl+S` | Change the hopping seed |
| `Ctrl+R` | Save the last received message as raw bytes |
| `Ctrl+O` | Save the full chat log to a file |
| `Ctrl+Q` / `Ctrl+C` | Quit |

The window title and top bar show the active profile and seed. The log shows
TX and RX hex payloads, retries, duplicate RX suppression, mismatch hints,
level warnings, file transfer progress, self-test results, and ACK status.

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

## Profiles

All profiles use 16-ary symbols, three hopping channels, and the same framing.
Both ends must select the same profile. `slow` is accepted as an alias for
`robust`.

| Profile | Symbol length | Bands | Raw bit rate | Notes |
|---|---|---|---|---|
| `standard` | 32 ms (1536 samples) | 3 × 1 kHz: 625–3625 Hz | 125 bit/s | Default |
| `fast` | 21.33 ms (1024 samples) | 3 × 1.5 kHz: 656.25–5156.25 Hz | 187.5 bit/s | 1.5× standard; acoustic-tested |
| `robust` (`slow`) | 64 ms (3072 samples) | 3 × 500 Hz: 625–2125 Hz | 62.5 bit/s | More noise and reverb margin |

### Acoustic profile notes

The three profiles were tested through this laptop's built-in speaker and
microphone (no over-air test):

- `standard`: default profile.
- `fast` 21.33 ms / 3 × 1.5 kHz / 656.25 Hz base, with fast erasure threshold
  0.30: 11 of 11 short-text trials decoded across two batches (8/8 and 3/3).
  One real TUI self-test `fast` trial also passed through the same speaker and
  microphone.
- Rejected faster `fast` candidates: 16 ms (3/6), 21.33 ms with 750 Hz base
  (4/5), and 26.67 ms / 3 × 1.2 kHz (1/5). The chosen profile was the fastest
  one that passed a full batch.
- `robust`: slower profile for weak or reverberant links.

Acoustic links vary with room noise and hardware. Use the `Ctrl+T` self-test
and the band meters on your own computers.

## Protocol at a glance

| Item | Value |
|---|---|
| Audio | 48 kHz, 16-bit mono PCM |
| Modulation | 16-ary cyclic CSS chirp symbols; 5% Tukey taper |
| Symbol length | 32 ms standard, 21.33 ms fast, 64 ms robust |
| Raw bit rate | 125 bit/s standard, 187.5 bit/s fast, 62.5 bit/s robust |
| Channels | 3 bands per profile: standard 625–3625 Hz, fast 656.25–5156.25 Hz, robust 625–2125 Hz |
| Channel use | Preamble, SFD, and header on channel 0; payload hops |
| Hopping | 16-bit Galois LFSR, poly `0xB400`, default seed `0xACE1`; never repeats the previous channel |
| Preamble | 32 up-chirps (1024 ms standard, 682.7 ms fast, 2048 ms robust) + 2 down-chirps for sync; lock needs at least 24 of 32 up-chirps |
| Header | 4 nibbles (payload length + CRC8), repeated 3× on channel 0 (12 symbols), majority vote before CRC8 |
| Payload | Up to 128 bytes |
| Reed–Solomon | Shortened RS over GF(256), primitive poly `0x11D`, 32 parity bytes |
| Errors and erasures | `2 * errors + erasures <= 32`: up to 16 unknown byte errors or 32 erased bytes |
| Erasure rule | Payload symbol SNR metric `< 0.15` (`< 0.30` for the `fast` profile); a silent symbol has metric `0`; a byte is erased if either nibble is erased |
| Outer check | CRC16 (`0xFFFF` init, poly `0x1021`) |
| Playback pre-roll | 2 s silence by default before each frame |

### Frame flow

```text
TX: text/file -> length + CRC8 header -> payload -> RS parity -> nibbles
              -> chirp symbols -> channel hopping -> WAV / PulseAudio
RX: microphone/WAV -> preamble lock -> SFD -> header majority + CRC8
              -> payload hop -> demosaic symbols + erasure marks
              -> Reed–Solomon errors/erasures -> CRC16 -> message
```

## ACK, retries, and duplicates

ACK/retry is implemented in the TUI and uses normal modem frames, so the modem
wire format does not change.

- A receiver answers each valid non-ACK payload with an `ACK xxxx` frame.
  `xxxx` is the CRC16 of the received payload in lowercase hex.
- After playback, the sender starts its listener and waits up to 9 s for the
  matching ACK on `standard`, 7 s on `fast`, and 14 s on `robust`. The ACK
  timeout can be set in settings or with `--ack-timeout`.
- If no matching ACK arrives, the sender waits a random 0.25–0.75 s delay and
  retransmits the same frame. The default is 2 retries after the first attempt
  (3 attempts total); set it with `--retries` or settings.
- A repeated non-ACK payload received within 30 s is a duplicate. The TUI logs
  `duplicate RX suppressed`, does not show or deliver it again, and sends the
  ACK again. The duplicate counter is visible in the diagnostics line.
- The log shows `ACK sent`, `ACK received`, retry delays, retry numbers, and
  missing-ACK messages.
- Text that matches `ACK xxxx` is reserved as a control frame.

## File transfer

The TUI sends files in normal modem frames, one ACKed chunk at a time.

- Maximum file size: 256 KiB. Maximum file name: 32 UTF-8 bytes.
- Each chunk carries a 64-byte data slice plus a compact header:
  `FT1!` magic, 4-byte transfer ID, 2-byte chunk index, 2-byte chunk count,
  4-byte total size, 4-byte CRC32 of the whole file, and 1-byte name length
  followed by the file name. The total payload is at most 117 bytes.
- The sender gets an ACK for each chunk, retries missing ACKs, and stops with
  an error if a chunk still fails after all attempts.
- The receiver stores chunks by transfer ID, ignores duplicate chunks, and
  checks total size and CRC32 after the last chunk. It saves a valid file under
  the download directory (default `~/Downloads`, or `--download-dir`), adding
  a numeric suffix instead of overwriting an existing file.
- Press `Ctrl+F` to attach a file. Sender and receiver must use the same
  profile and seed.

## CLI reference

```sh
bin/fhcss_modem --tx-text "Hello" --out-wav hello.wav --json
bin/fhcss_modem --tx-file payload.bin --out-wav payload.wav
bin/fhcss_modem --tx-text "Hello" --play --json --seed 0xACE1
bin/fhcss_modem --listen --json --level-warnings
bin/fhcss_modem --rx-wav hello.wav --json
bin/fhcss_modem --profile fast --tx-text "Hello" --out-wav hello.wav --json
bin/fhcss_modem --profile fast --rx-wav hello.wav --json
bin/fhcss_modem --play-device speaker-x --gain 0.8 --pre-roll 1000 --tx-text "Hi" --play
```

| Flag | Meaning |
|---|---|
| `--tx-text TEXT` | Modulate UTF-8 text (max 128 bytes) |
| `--tx-file PATH` | Modulate raw file bytes (max 128 bytes) |
| `--out-wav PATH` | Write a 48 kHz mono 16-bit WAV |
| `--play` | Play through PulseAudio |
| `--play-device NAME` | PulseAudio playback device (default system device) |
| `--record-device NAME` | PulseAudio capture device (default system device) |
| `--gain 0.1..2.0` | Playback gain (default 1.0) |
| `--pre-roll MS` | Playback silence before each frame, 0–5000 ms (default 2000) |
| `--level-warnings` | Emit input level warning status events while listening |
| `--rx-wav PATH` | Decode a WAV file |
| `--listen` | Listen on the microphone continuously |
| `--seed 0xNNNN` | Hopping LFSR seed (default `0xACE1`) |
| `--profile NAME` | `standard` (default), `fast`, or `robust` (alias `slow`); both ends must match |
| `--json` | Emit JSON events on stdout |
| `--help` | Show usage |

JSON receive events include `payload`, `payload_hex`, `bytes`, `snr`, and
`fec_corrected` (zero to 32; erased bytes count as corrected positions).
`--listen --json` also emits a `levels` event about five times per second with
`state`, `channel`, `snr`, `rms`, `peak`, and the three band levels in dBFS for
the selected profile. With `--level-warnings`, the listener emits tagged
status messages when the input peak is near clipping or the received level is
very low.

The TUI accepts:

| Option | Meaning |
|---|---|
| `--profile NAME` | `standard` (default), `fast`, or `robust` (alias `slow`) |
| `--seed VALUE` | Hopping seed (default `0xACE1`; also `FHCSS_SEED`) |
| `--log-file PATH` | Write timestamped TX/RX/status lines to `PATH` while running |
| `--log-mode MODE` | `append` (default) or `overwrite` for the live log file |
| `--retries N` | Retries after the first TX attempt, 0–10 (default 2; 3 attempts total) |
| `--ack-timeout S` | ACK wait timeout in seconds, 0.1–60 (default depends on profile) |
| `--gain 0.1..2.0` | Playback gain (default 1.0) |
| `--pre-roll MS` | Playback pre-roll in ms, 0–5000 (default 2000) |
| `--play-device NAME` | PulseAudio playback device (default system) |
| `--record-device NAME` | PulseAudio capture device (default system) |
| `--download-dir PATH` | Directory for received files (default `~/Downloads`) |

Press `Ctrl+P` to open the settings dialog for these values (profile, seed,
retries, timeout, gain, pre-roll, playback/capture devices, log mode, download
directory). `FHCSS_PROFILE` and `FHCSS_MODEM_BIN` are also read from the
environment.

## Verification

### Loopback and TUI tests

```sh
uv run --project tui --with pytest pytest \
  tests/test_loopback.py tests/test_tui_ack.py tests/test_tui_features.py -q
```

- `tests/test_loopback.py` checks clean loopback, noise and echo, RS correction,
  erasure correction beyond 16 bytes, rejection beyond 32 erased bytes, header
  copy loss, custom seeds, ACK frame loopback, raw binary `--tx-file` loopback,
  all three profiles, profile mismatch, invalid profile handling, and audio
  option validation/help.
- `tests/test_tui_ack.py` uses a fake modem process to check CRC16, waiting for
  an ACK, retrying three times without an ACK, automatic ACK replies, profile
  arguments, live logging, and the save-log dialog.
- `tests/test_tui_features.py` uses a fake modem process to check file-chunk
  build/parse validation, duplicate RX suppression and ACK resend, configurable
  retries with random delay, mismatch and level hints, the settings dialog,
  chunked file send and receive/reassembly/save, save-last-RX, log
  append/overwrite modes, hex payload logging, CLI parser options, and the TUI
  acoustic self-test for the current or all profiles.

Current result: **30 tests passed**. CI runs the same test command on each push
and pull request.

### Table data check

```sh
python3 scripts/gen_tables.py --check
```

The generator validates table lengths, finite values, value ranges, window
taper and symmetry, and compares its output with the checked-in files for all
three profiles. It writes Ada constant arrays with constrained element types in
`src/fhcss_tables.adb` (standard, 6 blocks), `src/fhcss_tables_fast.adb`
(4 blocks), and `src/fhcss_tables_robust.adb` (12 blocks), split into
256-entry blocks per table so SPARK can prove every entry is in range. CI runs
this check on each push and pull request.

### SPARK proof

Run the full proof locally after changing proof sources:

```sh
alr -n install gnatprove
export PATH="$HOME/.alire/bin:$PATH"
alr exec -- gnatprove -P fhcss_modem.gpr --level=4 -j 8 | tee /tmp/proof.log
python3 scripts/proof_receipt.py --record /tmp/proof.log
```

The GF(256) arithmetic used by Reed–Solomon is in `src/fhcss_gf.ads` and
`src/fhcss_gf.adb`, with SPARK contracts. The shared core is joined by
profile-specific DSP, decoder, and table packages for `fast` and `robust`.
Current result: **all 2136 checks proved** at level 4. See
[`docs/spark_proof_summary.txt`](docs/spark_proof_summary.txt) for the summary
and log tail.

CI does not run GNATprove. Instead, it runs `python3 scripts/proof_receipt.py
--check`. The receipt in `docs/proof_receipt.json` records the successful
result and SHA-256 fingerprints of every `src/` Ada file and
`fhcss_modem.gpr`. The check fails if a proof file changed without a new
receipt, or if the proof summary does not contain the same result. This saves
CI minutes but relies on the receipt being recorded honestly; it is not a
cryptographic proof that GNATprove ran.

The current build was verified with WAV loopbacks, laptop speaker/microphone
acoustic trials for the modem CLI (including the chosen `fast` profile), one
real TUI acoustic self-test trial on `fast`, and mock TUI tests for all three
profiles. The TUI feature flows are covered with a fake modem in the test
suite; a two-computer over-air test was not run.

## Chat client details

The TUI starts `fhcss_modem --listen --json` as a subprocess and stops the
listener while the speaker is active (half-duplex squelch). It displays:

- receiver state, active channel, live SNR, profile, lock/header/payload error
  counters, duplicate count, and retry count;
- three input-band meters for the selected profile's bands in dBFS RMS;
- a message log with TX/RX text and hex payloads, ACK/retry status, mismatch
  hints, level warnings, file transfer progress, and self-test results, saved
  with `Ctrl+O` or written live with `--log-file` in append or overwrite mode.

### Tips for acoustic links

- Check that the other computer's signal appears in all three band meters and
  is well above the noise floor.
- Built-in laptop speakers can distort or smear the chirps. In earlier tests,
  an external Bluetooth speaker worked better with the 2 s pre-roll.
- Keep the microphone gain reasonable to avoid clipping. The TUI warns when
  the input peak is near clipping or reception is weak.
- Both ends must use the same seed and profile. If audio is strong but no
  preamble locks, or a header/payload CRC error occurs, check both settings.
- Use `Ctrl+T` for a quick acoustic self-test and `--rx-wav` loopbacks to check
  a recorded signal when a live link fails.

## Repository layout

```text
.github/workflows/      CI and tag-release workflows
src/                    Ada 2022 / SPARK sources and all profile packages
scripts/gen_tables.py   Generates standard/fast/robust tables (supports --check)
scripts/proof_receipt.py  Records and checks the SPARK proof receipt
tests/test_loopback.py  WAV loopback tests
tests/test_tui_ack.py   TUI ACK/retry tests with a fake modem
tests/test_tui_features.py  TUI file, hint, settings, and self-test tests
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
