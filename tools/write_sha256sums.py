#!/usr/bin/env python3
"""Regenerate SHA256SUMS for a release.

Covers the same files as the 1.0.0.1 list: every tracked file except SHA256SUMS
itself, build/ and dataset/ (dataset files are Git LFS objects with their own
SHA-256 in the pointer). Inside a Git checkout the file list comes from
`git ls-files`; elsewhere (an unpacked zip) from a directory walk.

    python3 tools/write_sha256sums.py            # write SHA256SUMS
    python3 tools/write_sha256sums.py --check    # compare without writing
"""
from __future__ import annotations

import argparse
import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXCLUDED_PREFIXES = ("build/", "dataset/", ".git/")
EXCLUDED_FILES = {"SHA256SUMS"}
EXCLUDED_PARTS = {"__pycache__"}


def tracked_files() -> list[str]:
    try:
        out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, check=True,
                             capture_output=True).stdout.decode()
        files = [f for f in out.split("\0") if f]
    except (OSError, subprocess.CalledProcessError):
        files = [str(p.relative_to(ROOT)).replace("\\", "/")
                 for p in ROOT.rglob("*") if p.is_file()]
    keep = []
    for f in files:
        if f in EXCLUDED_FILES or f.startswith(EXCLUDED_PREFIXES):
            continue
        if EXCLUDED_PARTS & set(Path(f).parts) or f.endswith(".pyc"):
            continue
        if (ROOT / f).is_file():
            keep.append(f)
    return sorted(keep)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    lines = []
    for f in tracked_files():
        h = hashlib.sha256((ROOT / f).read_bytes()).hexdigest()
        lines.append(f"{h}  {f}")
    text = "\n".join(lines) + "\n"
    target = ROOT / "SHA256SUMS"
    if a.check:
        old = target.read_text() if target.exists() else ""
        if old == text:
            print(f"SHA256SUMS up to date ({len(lines)} files)")
            return 0
        print("SHA256SUMS differs from the working tree; run without --check to rewrite it")
        return 1
    target.write_text(text)
    print(f"wrote SHA256SUMS ({len(lines)} files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
