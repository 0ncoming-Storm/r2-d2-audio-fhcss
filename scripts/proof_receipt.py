#!/usr/bin/env python3
"""Create or check the SPARK proof receipt.

The receipt records a successful GNATprove result and SHA-256 fingerprints of
every proof-relevant source file. CI checks the receipt instead of running the
full proof on every push.

Record a proof after running GNATprove locally:
    python3 scripts/proof_receipt.py --record /tmp/proof.log

Check the committed receipt without running GNATprove:
    python3 scripts/proof_receipt.py --check
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RECEIPT = ROOT / "docs" / "proof_receipt.json"
SUMMARY = ROOT / "docs" / "spark_proof_summary.txt"
COMMAND = "alr exec -- gnatprove -P fhcss_modem.gpr --level=4 -j 8"
SUCCESS_RE = re.compile(r"^Success: all checks proved \((\d+) checks\)\.$")
FAILURE_MARKERS = (
    "not proved",
    "might fail",
    "cannot prove",
    "unproved",
    "time limit before completing",
)


def proof_sources() -> list[Path]:
    files = [
        *ROOT.glob("src/*.ads"),
        *ROOT.glob("src/*.adb"),
        ROOT / "fhcss_modem.gpr",
    ]
    return sorted(files, key=lambda p: p.relative_to(ROOT).as_posix())


def source_hashes() -> dict[str, str]:
    result = {}
    for path in proof_sources():
        rel = path.relative_to(ROOT).as_posix()
        result[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def tool_version() -> str:
    if SUMMARY.exists():
        for line in SUMMARY.read_text(encoding="utf-8").splitlines():
            if line.startswith("Toolchain:"):
                return line.split(":", 1)[1].strip()
    try:
        run = subprocess.run(
            ["gnatprove", "--version"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    lines = [line.strip() for line in run.stdout.splitlines() if line.strip()]
    return "; ".join(lines[:2])


def record(log_path: Path) -> int:
    text = log_path.read_text(encoding="utf-8", errors="replace")
    lowered = text.lower()
    for marker in FAILURE_MARKERS:
        if marker in lowered:
            print(f"proof log contains failure marker: {marker}", file=sys.stderr)
            return 1
    matches = []
    for line in text.splitlines():
        match = SUCCESS_RE.match(line.strip())
        if match:
            matches.append(int(match.group(1)))
    if not matches:
        print("proof log has no success line", file=sys.stderr)
        return 1
    checks = matches[-1]
    result = f"Success: all checks proved ({checks} checks)."
    summary_text = SUMMARY.read_text(encoding="utf-8") if SUMMARY.exists() else ""
    if result not in summary_text:
        print(
            f"summary does not contain result line: {result}",
            file=sys.stderr,
        )
        return 1
    receipt = {
        "schema": 1,
        "recorded_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "command": COMMAND,
        "tool": tool_version(),
        "result": result,
        "checks": checks,
        "sources": source_hashes(),
    }
    RECEIPT.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {RECEIPT.relative_to(ROOT)}: {result}")
    print(f"recorded {len(receipt['sources'])} proof source files")
    return 0


def check() -> int:
    if not RECEIPT.exists():
        print(f"missing proof receipt: {RECEIPT.relative_to(ROOT)}", file=sys.stderr)
        return 1
    try:
        receipt = json.loads(RECEIPT.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"cannot read proof receipt: {exc}", file=sys.stderr)
        return 1
    if receipt.get("schema") != 1:
        print("unsupported proof receipt schema", file=sys.stderr)
        return 1
    result = receipt.get("result", "")
    match = SUCCESS_RE.match(result)
    if not match:
        print(f"invalid proof result in receipt: {result!r}", file=sys.stderr)
        return 1
    checks = int(match.group(1))
    if receipt.get("checks") != checks:
        print("proof check count does not match result line", file=sys.stderr)
        return 1
    expected = receipt.get("sources")
    if not isinstance(expected, dict):
        print("proof receipt has no source hashes", file=sys.stderr)
        return 1
    actual = source_hashes()
    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    changed = sorted(
        path for path in set(expected) & set(actual) if expected[path] != actual[path]
    )
    if missing or extra or changed:
        for path in missing:
            print(f"source removed since proof: {path}", file=sys.stderr)
        for path in extra:
            print(f"source added since proof: {path}", file=sys.stderr)
        for path in changed:
            print(f"source changed since proof: {path}", file=sys.stderr)
        print(
            "re-run GNATprove and record a new receipt after changing proof sources",
            file=sys.stderr,
        )
        return 1
    summary_text = SUMMARY.read_text(encoding="utf-8") if SUMMARY.exists() else ""
    if result not in summary_text:
        print("proof summary does not contain the receipt result", file=sys.stderr)
        return 1
    print(
        f"proof receipt OK: {result} ({len(actual)} source files match)"
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--record", type=Path, metavar="LOG")
    group.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.record:
        return record(args.record)
    return check()


if __name__ == "__main__":
    raise SystemExit(main())
