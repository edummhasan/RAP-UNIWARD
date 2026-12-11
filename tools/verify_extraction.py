#!/usr/bin/env python3
"""Independent receiver-side check of RAP-UNIWARD stego outputs.

The embedder already extracts and authenticates every output before it accepts it
(audit column exact_message_verified). This tool repeats that check from outside,
the way a receiver would: for each selected verified condition of an audit it runs

    run.sh extract --png <PNG> --stego <stego JPEG> --outFile <tmp> --encKeyEnv ... --stcKeyEnv ...

as a separate process and checks that
  * the stego file still has the SHA-256 that the embedder recorded,
  * extraction succeeds and finds the audit's sampling geometry and QF,
  * the recovered bytes equal the message file and its recorded SHA-256.
Wrong-key controls repeat a few extractions with one key replaced by a random key
(encryption, XOR and STC keys in turn); each must fail and write nothing.

    python3 tools/verify_extraction.py --audit <records>/audit_final_qf.csv --out <dir> \
        [--sample all|N] [--workers N] [--wrong-key-controls 21] [--seed 20261210]

--sample N checks N randomly chosen verified conditions per geometry (all of them if a
geometry has fewer); --sample all checks every verified condition. The keys are read
from RAP_ENC_KEY, RAP_XOR_KEY and RAP_STC_KEY. JAVA_OPTS is passed to every extraction
(default here: -Djava.awt.headless=true -Xmx2g). Each extraction uses its own temporary
RAP_PREPARED_CACHE_DIR, so parallel extractions cannot disturb one another.

Writes <out>/extraction_check.csv, <out>/wrong_key_control.csv and <out>/SUMMARY.md.
Exit status 1 if any check fails or a wrong-key control is accepted.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import csv
import datetime
import hashlib
import os
import random
import secrets
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KEYS = ("RAP_ENC_KEY", "RAP_XOR_KEY", "RAP_STC_KEY")
csv.field_size_limit(sys.maxsize)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def load_audit(path: Path) -> list[dict]:
    """One row per (image, message, geometry): the latest record, as paper_numbers --dedupe latest."""
    latest: dict[tuple, dict] = {}
    with open(path, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            key = (r["image_id_text"], r["message_id_text"], r["sampling_geometry"])
            old = latest.get(key)
            if old is None or r.get("completed_utc", "") >= old.get("completed_utc", ""):
                latest[key] = r
    return list(latest.values())


def extract(row: dict, env: dict, timeout: int) -> dict:
    stego = Path(row["output_path"])
    with tempfile.TemporaryDirectory(prefix="rapx_") as tmp:
        out = Path(tmp) / "recovered.msg"
        # Each process gets its own preparation folder: processes sharing the default
        # build/true_parallel_prepared_cache delete it on exit while another may be writing there.
        env = {**env, "RAP_PREPARED_CACHE_DIR": str(Path(tmp) / "prepared_cache")}
        cmd = [str(ROOT / "run.sh"), "extract", "--png", row["image_path"], "--stego", str(stego),
               "--outFile", str(out), "--encKeyEnv", "RAP_ENC_KEY", "--xorKeyEnv", "RAP_XOR_KEY",
               "--stcKeyEnv", "RAP_STC_KEY"]
        t0 = time.monotonic()
        try:
            p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=timeout)
            code, text = p.returncode, p.stdout + p.stderr
        except subprocess.TimeoutExpired as e:
            code, text = -9, f"timeout after {timeout} s\n{e.stdout or ''}{e.stderr or ''}"
        seconds = time.monotonic() - t0
        data = out.read_bytes() if out.is_file() else None
    found = {}
    for line in text.splitlines():
        for label, name in (("Recovered sampling geometry:", "geometry"), ("Recovered QF:", "qf")):
            if label in line:
                found[name] = line.split(label, 1)[1].strip()
    lines = [l.strip() for l in text.splitlines() if l.strip() and not l.startswith("Picked up")]
    errors = [l for l in lines if "Exception" in l or "Could not" in l or "rror" in l]
    tail = (errors[0] if errors else " | ".join(lines))[-300:]
    rejected = "PayloadRecoveryRejectedException" in text or "Could not recover and authenticate" in text
    return dict(code=code, data=data, seconds=round(seconds, 2), tail=tail, auth_rejected=rejected, **found)


def check_one(row: dict, env: dict, timeout: int) -> dict:
    stego, msg = Path(row["output_path"]), Path(row["message_path"])
    res = dict(image=row["image_id_text"], message=row["message_id_text"],
               geometry=row["sampling_geometry"], audit_qf=row.get("terminal_qf", ""),
               stego_path=str(stego))
    if not stego.is_file():
        return {**res, "result": "FAIL", "reason": "stego file missing"}
    if not msg.is_file() or not Path(row["image_path"]).is_file():
        return {**res, "result": "FAIL", "reason": "PNG or message file missing"}
    stego_ok = sha256(stego) == row.get("stego_sha256", "")
    x = extract(row, env, timeout)
    expected = msg.read_bytes()
    bytes_ok = x["data"] is not None and x["data"] == expected
    msg_sha_ok = hashlib.sha256(expected).hexdigest() == row.get("message_sha256", "")
    geom_ok = x.get("geometry") == row["sampling_geometry"]
    qf_ok = x.get("qf") == row.get("terminal_qf")
    reasons = [name for ok, name in ((stego_ok, "stego SHA-256 differs from audit"),
                                     (x["code"] == 0, f"extract exit {x['code']}"),
                                     (bytes_ok, "recovered bytes differ from message"),
                                     (msg_sha_ok, "message SHA-256 differs from audit"),
                                     (geom_ok, "recovered geometry differs"),
                                     (qf_ok, "recovered QF differs")) if not ok]
    return {**res, "stego_sha_ok": stego_ok, "exit_code": x["code"],
            "recovered_geometry": x.get("geometry", ""), "recovered_qf": x.get("qf", ""),
            "bytes_ok": bytes_ok, "message_sha_ok": msg_sha_ok, "seconds": x["seconds"],
            "result": "PASS" if not reasons else "FAIL", "reason": "; ".join(reasons),
            "log_tail": "" if not reasons else x["tail"]}


def control_one(row: dict, env: dict, wrong: str, timeout: int) -> dict:
    bad = dict(env)
    bad[wrong] = secrets.token_hex(32)
    x = extract(row, bad, timeout)
    accepted = x["code"] == 0 or x["data"] is not None
    if accepted:
        result = "ACCEPTED (problem)"
    elif x["auth_rejected"]:
        result = "REJECTED (correct)"
    else:                 # failed for another reason (I/O, memory, ...): says nothing about the key
        result = "ERROR (inconclusive)"
    return dict(image=row["image_id_text"], message=row["message_id_text"],
                geometry=row["sampling_geometry"], wrong_key=wrong, exit_code=x["code"],
                wrote_output=x["data"] is not None, seconds=x["seconds"], result=result,
                log_tail=x["tail"][-160:])


def write_csv(path: Path, rows: list[dict]) -> None:
    fields = []
    for r in rows:
        fields += [k for k in r if k not in fields]
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields or ["result"])
        w.writeheader()
        w.writerows(rows)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--audit", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--sample", default="200", help="'all' or verified conditions per geometry")
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    ap.add_argument("--wrong-key-controls", type=int, default=21)
    ap.add_argument("--seed", type=int, default=20261210)
    ap.add_argument("--timeout", type=int, default=3600, help="seconds per extraction")
    ap.add_argument("--label", default="", help="name shown in SUMMARY.md, e.g. message_lot_1")
    a = ap.parse_args(argv)
    missing = [k for k in KEYS if not os.environ.get(k)]
    if missing:
        raise SystemExit("Set " + ", ".join(missing) + " (the keys used for embedding)")
    if not a.audit.is_file():
        raise SystemExit(f"audit not found: {a.audit}")
    env = dict(os.environ)
    env.setdefault("JAVA_OPTS", "-Djava.awt.headless=true -Xmx2g")
    a.out.mkdir(parents=True, exist_ok=True)

    rows = load_audit(a.audit)
    status = Counter(r["status"] for r in rows)
    verified = [r for r in rows if r["status"] == "VERIFIED_SUCCESS"]
    by_geom = defaultdict(list)
    for r in sorted(verified, key=lambda r: (r["sampling_geometry"], r["image_id_text"], r["message_id_text"])):
        by_geom[r["sampling_geometry"]].append(r)
    rng = random.Random(a.seed)
    chosen = []
    for g in sorted(by_geom):
        group = by_geom[g]
        if a.sample != "all" and len(group) > int(a.sample):
            group = rng.sample(group, int(a.sample))
        chosen += group
    if not chosen:
        raise SystemExit("no verified conditions in the audit yet")
    n_ctrl = min(a.wrong_key_controls, len(chosen))
    controls = [(r, KEYS[i % 3]) for i, r in enumerate(rng.sample(chosen, n_ctrl))]
    print(f"{len(rows)} conditions in audit ({len(verified)} verified); checking {len(chosen)} "
          f"with {a.workers} workers, plus {n_ctrl} wrong-key controls", flush=True)

    started = datetime.datetime.now(datetime.timezone.utc)
    results, ctrl = [], []
    with cf.ThreadPoolExecutor(max_workers=a.workers) as pool:
        futs = [pool.submit(check_one, r, env, a.timeout) for r in chosen]
        cfuts = [pool.submit(control_one, r, env, k, a.timeout) for r, k in controls]
        for i, f in enumerate(cf.as_completed(futs), 1):
            results.append(f.result())
            if i % 50 == 0 or i == len(futs):
                fails = sum(x["result"] != "PASS" for x in results)
                print(f"  checked {i}/{len(futs)}  failures so far: {fails}", flush=True)
        ctrl = [f.result() for f in cfuts]
    results.sort(key=lambda r: (r["geometry"], r["image"], r["message"]))
    write_csv(a.out / "extraction_check.csv", results)
    write_csv(a.out / "wrong_key_control.csv", ctrl)

    fails = [r for r in results if r["result"] != "PASS"]
    accepted = [c for c in ctrl if not c["result"].startswith("REJECTED")]   # accepted or inconclusive
    per = defaultdict(Counter)
    for r in results:
        per[r["geometry"]][r["result"]] += 1
    secs = [r["seconds"] for r in results if isinstance(r.get("seconds"), (int, float))]
    lines = [f"# Extraction check{(' - ' + a.label) if a.label else ''}", "",
             f"* Audit: `{a.audit}` ({started:%Y-%m-%d %H:%M} UTC)",
             f"* Conditions in audit: {len(rows)}; status counts: "
             + ", ".join(f"{k} {v}" for k, v in sorted(status.items())),
             f"* Checked: {len(results)} verified conditions "
             f"({'all' if a.sample == 'all' else f'up to {a.sample} per geometry, seed {a.seed}'})",
             f"* **Passed: {len(results) - len(fails)} / {len(results)}**"
             + (f"; mean extraction time {sum(secs) / len(secs):.1f} s" if secs else ""),
             f"* **Wrong-key controls rejected by authentication: {len(ctrl) - len(accepted)} / {len(ctrl)}** "
             "(encryption, XOR and STC key replaced in turn)", "",
             "| Geometry | Checked | Passed | Failed |", "|---|---|---|---|"]
    for g in sorted(per):
        c = per[g]
        lines.append(f"| {g} | {sum(c.values())} | {c['PASS']} | {sum(c.values()) - c['PASS']} |")
    if fails:
        lines += ["", "## Failures", ""] + [f"* {r['image']} / {r['message']} / {r['geometry']}: {r['reason']}"
                                         for r in fails[:50]]
    if accepted:
        lines += ["", "## Wrong-key controls not rejected by authentication", ""] + [
            f"* {c['image']} / {c['message']} / {c['geometry']} with wrong {c['wrong_key']}: {c['result']}"
            for c in accepted]
    lines += ["", "Each check ran `run.sh extract` with only the PNG, the stego JPEG and the keys, and compared "
              "the recovered bytes with the message file. Details: `extraction_check.csv`, "
              "`wrong_key_control.csv`."]
    (a.out / "SUMMARY.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[4:7]))
    print(f"written: {a.out / 'SUMMARY.md'}")
    return 1 if fails or accepted else 0


if __name__ == "__main__":
    sys.exit(main())
