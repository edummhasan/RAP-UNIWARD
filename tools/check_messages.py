#!/usr/bin/env python3
"""Check dataset/messages/*.msg against the historical message identities.

The expected SHA-256, byte length and framed bit count of each message come from
dataset/reports/message_identity.csv of the deposited evaluation and are copied to
dataset/messages/expected_messages.csv. framed_bits = 8 * raw_bytes + 280.

    python3 tools/check_messages.py [--dir dataset/messages] [--warn-only]

Exit status 1 if any message is missing or differs (0 with --warn-only).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", default=str(ROOT / "dataset" / "messages"))
    ap.add_argument("--expected", default=str(ROOT / "dataset" / "messages" / "expected_messages.csv"))
    ap.add_argument("--warn-only", action="store_true")
    a = ap.parse_args(argv)
    d = Path(a.dir)
    problems = []
    seen = {}
    with open(a.expected, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        mid = r["message_id_text"]
        p = d / f"{mid}.msg"
        if not p.is_file():
            problems.append(f"{mid}: missing ({p})")
            continue
        data = p.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if digest in seen:
            problems.append(f"{mid}: identical to message {seen[digest]}")
        seen[digest] = mid
        if digest != r["message_sha256"] or len(data) != int(r["raw_bytes"]):
            problems.append(
                f"{mid}: {len(data)} bytes, sha256 {digest[:12]}..; expected "
                f"{r['raw_bytes']} bytes, sha256 {r['message_sha256'][:12]}..")
    for line in problems:
        print("MESSAGE_CHECK " + line, file=sys.stderr)
    if problems:
        print(f"Message check: {len(problems)} problem(s). Restore the historical files before a "
              "re-run that must reproduce the thesis grid; otherwise report the gap.", file=sys.stderr)
        return 0 if a.warn_only else 1
    print(f"Message check: all {len(rows)} messages match the historical identities.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
