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
RAP_PREPARED_CACHE_DIR, so parallel extractions cannot disturb one another. An extraction that
stops because Java ran out of memory (large images, 4:4:4) is run once more with a bigger heap
(4 x the -Xmx of JAVA_OPTS, at least 8g, at most 32g); the column heap_retry records it.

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
import re
import secrets
import shutil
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


def _xmx_mb(opts: str) -> int | None:
    found = re.findall(r"-Xmx(\d+)([gGmMkK]?)", opts or "")
    if not found:
        return None
    n, unit = int(found[-1][0]), found[-1][1].lower()
    return {"g": n * 1024, "m": n, "k": max(1, n // 1024)}.get(unit, max(1, n // (1024 * 1024)))


def bigger_heap(env: dict):
    """(env with a bigger -Xmx, label) for a retry after OutOfMemoryError, or None if already at the cap."""
    opts = env.get("JAVA_OPTS", "")
    cur = _xmx_mb(opts) or 2048
    new = min(max(cur * 4, 8192), 32768)
    if new <= cur:
        return None
    label = f"-Xmx{new // 1024}g"
    return {**env, "JAVA_OPTS": (re.sub(r"-Xmx\S+", "", opts) + " " + label).strip()}, label


def extract(row: dict, env: dict, timeout: int) -> dict:
    """run.sh extract once; if Java ran out of memory, once more with a bigger heap."""
    x = _extract_once(row, env, timeout)
    if "OutOfMemoryError" in x["text"]:
        big = bigger_heap(env)
        if big:
            x = _extract_once(row, big[0], timeout)
            x["heap_retry"] = big[1]
    x.pop("text")
    return x


def _extract_once(row: dict, env: dict, timeout: int) -> dict:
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
    return dict(code=code, data=data, seconds=round(seconds, 2), tail=tail, auth_rejected=rejected, text=text,
                **found)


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
            "heap_retry": x.get("heap_retry", ""),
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
    ap.add_argument("--follow", action="store_true",
                    help="stream mode: one incremental pass over the verified records added to the "
                         "audit since the last pass; every one is checked")
    ap.add_argument("--delete-passed", action="store_true",
                    help="with --follow: delete each stego JPEG once its check passed (failed ones "
                         "are moved to stego_failed/)")
    ap.add_argument("--control-every", type=int, default=1000,
                    help="with --follow: wrong-key control on about 1 in N checked outputs")
    ap.add_argument("--recheck-failed", action="store_true",
                    help="with --follow --delete-passed: check every set whose latest check failed once more "
                         "(its stego is taken back from stego_failed/), whatever the reason")
    ap.add_argument("--final", action="store_true",
                    help="with --follow: last pass; adds the audit's status counts and sets the exit status")
    ap.add_argument("--per-set", type=Path, metavar="DIR",
                    help="with --follow: per-set mode - after a passed extraction, recreate the set's "
                         "reference JPEG, check it is the stego's cover, store DCTR features of both in DIR, "
                         "then delete (needs the detection environment: PYTHONPATH=detection)")
    ap.add_argument("--png-dir", type=Path,
                    help="find each PNG as <png-dir>/<image id>.png instead of the audit's image_path")
    a = ap.parse_args(argv)
    missing = [k for k in KEYS if not os.environ.get(k)]
    if missing:
        raise SystemExit("Set " + ", ".join(missing) + " (the keys used for embedding)")
    if not a.audit.is_file():
        raise SystemExit(f"audit not found: {a.audit}")
    env = dict(os.environ)
    env.setdefault("JAVA_OPTS", "-Djava.awt.headless=true -Xmx2g")
    a.out.mkdir(parents=True, exist_ok=True)
    if a.follow:
        return follow_pass(a, env)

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


# ---- stream mode ---------------------------------------------------------------------------------
CHECK_FIELDS = ["image", "message", "geometry", "audit_qf", "completed_utc", "stego_path", "stego_sha_ok",
                "exit_code", "recovered_geometry", "recovered_qf", "bytes_ok", "message_sha_ok", "seconds",
                "result", "reason", "stego_after", "reference_status", "reference_qf", "header_geometry",
                "changes_y", "changes_cb", "changes_cr", "cover_feature", "stego_feature", "set_seconds",
                "heap_retry", "log_tail"]
CONTROL_FIELDS = ["image", "message", "geometry", "wrong_key", "exit_code", "wrote_output", "seconds",
                  "result", "log_tail"]


def _append(path: Path, fields: list, rows: list) -> None:
    new = not path.exists()
    if not new:                                     # keep the file's columns; add ones it lacks (older release)
        with open(path, newline="", encoding="utf-8") as fh:
            header = next(csv.reader(fh), [])
        missing = [f for f in fields if f not in header]
        if missing:
            old = _read(path)
            header = header + missing
            tmp = path.with_name(path.name + ".tmp")
            with open(tmp, "w", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=header, restval="", extrasaction="ignore")
                w.writeheader()
                w.writerows(old)
            os.replace(tmp, path)
        fields = header
    with open(path, "a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, restval="", extrasaction="ignore")
        if new:
            w.writeheader()
        w.writerows(rows)


def _read(path: Path) -> list:
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def recheck_rows(a, checks: list) -> list:
    """Audit rows of sets whose latest check failed only because Java ran out of memory, with the stego
    moved back from stego_failed/; each is checked once more with a bigger heap (marked heap_retry)."""
    if not a.delete_passed:
        return []
    latest = {}
    for r in checks:
        k = (r["image"], r["message"], r["geometry"])
        if k not in latest or r["completed_utc"] >= latest[k]["completed_utc"]:
            latest[k] = r
    if getattr(a, "recheck_failed", False):      # asked for: every set whose latest check failed
        want = {(k, r["completed_utc"]) for k, r in latest.items() if r["result"] != "PASS"}
    else:                                        # automatic: only sets that ran out of memory, once
        want = {(k, r["completed_utc"]) for k, r in latest.items()
                if r["result"] != "PASS" and not r.get("heap_retry")
                and "OutOfMemoryError" in (r.get("log_tail") or "") + (r.get("reason") or "")
                + (r.get("reference_status") or "")}
    if not want:
        return []
    rows = []
    with open(a.audit, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            k = ((r["image_id_text"], r["message_id_text"], r["sampling_geometry"]), r.get("completed_utc", ""))
            if k not in want or r.get("status") != "VERIFIED_SUCCESS":
                continue
            want.discard(k)
            out = Path(r["output_path"])
            failed = out.parent.parent / "stego_failed" / out.name
            if failed.is_file() and not out.exists():
                shutil.move(str(failed), str(out))
            if out.is_file():
                rows.append({**r, "_recheck": True})
    return rows


def follow_pass(a, env) -> int:
    """Check every verified record the audit gained since the last pass (state in follow_state.json)."""
    import io, json, shutil, zlib
    state_path = a.out / "follow_state.json"
    state = json.loads(state_path.read_text()) if state_path.exists() else {"offset": 0, "header": ""}
    size = a.audit.stat().st_size
    if size < state["offset"]:                       # audit replaced: start again (checked rows are skipped)
        state = {"offset": 0, "header": ""}
    with open(a.audit, "rb") as fh:
        if state["offset"] == 0:
            state["header"] = fh.readline().decode("utf-8")
            start = fh.tell()
        else:
            fh.seek(state["offset"])
            start = state["offset"]
        data = fh.read()
    cut = data.rfind(b"\n") + 1                     # complete lines only; the rest waits for the next pass
    new_rows = [r for r in csv.DictReader(io.StringIO(state["header"] + data[:cut].decode("utf-8")))
                if r.get("status") == "VERIFIED_SUCCESS"]
    check_csv, ctrl_csv = a.out / "extraction_check.csv", a.out / "wrong_key_control.csv"
    checks = _read(check_csv)
    done = {(r["image"], r["message"], r["geometry"], r["completed_utc"]) for r in checks}
    todo = [r for r in new_rows if (r["image_id_text"], r["message_id_text"], r["sampling_geometry"],
                                    r.get("completed_utc", "")) not in done]
    todo += recheck_rows(a, checks)
    big = bigger_heap(env)

    def task(row):
        retry = row.pop("_recheck", False)
        e = big[0] if retry and big else env
        if a.png_dir:
            p = a.png_dir / f"{row['image_id_text']}.png"
            if p.is_file():
                row = {**row, "image_path": str(p)}
        res = check_one(row, e, a.timeout)
        res["completed_utc"] = row.get("completed_utc", "")
        if retry:
            res["heap_retry"] = res.get("heap_retry") or (big[1] if big else "recheck")
        if a.per_set and res["result"] == "PASS":
            from rapdet import perset            # detection environment (sealwatch, jpeglib)
            ps = perset.process_set(row, row["image_path"], a.per_set, e, ROOT / "run.sh", a.timeout)
            res["heap_retry"] = res.get("heap_retry") or ps.pop("heap_retry", "")
            res.update(ps)
            if ps.get("reference_status") != "OK":   # keep the set for inspection; it counts as failed
                res["result"], res["reason"] = "FAIL", "reference/features: " + ps.get("reference_status", "")
        ctrl = None
        key = f"{row['image_id_text']}|{row['message_id_text']}|{row['sampling_geometry']}"
        stego = Path(row["output_path"])
        if not retry and a.control_every > 0 and zlib.crc32(key.encode()) % a.control_every == 0 \
                and stego.is_file():
            ctrl = control_one(row, env, KEYS[zlib.crc32(key.encode()) // a.control_every % 3], a.timeout)
        res["stego_after"] = "kept"
        if stego.is_file() and a.delete_passed:
            if res["result"] == "PASS":
                stego.unlink()
                res["stego_after"] = "deleted"
            else:
                failed = stego.parent.parent / "stego_failed"
                failed.mkdir(exist_ok=True)
                shutil.move(str(stego), str(failed / stego.name))
                res["stego_after"] = "moved to stego_failed/"
        return res, ctrl

    results, ctrls = [], []
    if todo:
        with cf.ThreadPoolExecutor(max_workers=a.workers) as pool:
            for fut in cf.as_completed([pool.submit(task, r) for r in todo]):
                res, ctrl = fut.result()
                # record each check at once, so an interrupted pass never re-checks a deleted output
                _append(check_csv, CHECK_FIELDS, [res])
                results.append(res)
                if ctrl:
                    _append(ctrl_csv, CONTROL_FIELDS, [ctrl])
                    ctrls.append(ctrl)
    state["offset"] = start + cut
    state_path.write_text(json.dumps(state))
    fails = sum(r["result"] != "PASS" for r in results)
    rechecked = sum(bool(r.get("heap_retry")) for r in results)
    print(f"stream check: {len(todo)} new outputs checked, {fails} failed, {len(ctrls)} wrong-key controls"
          + (f", {rechecked} with a bigger Java heap" if rechecked else ""), flush=True)

    # summary of everything checked so far (latest check per condition)
    latest = {}
    for r in _read(check_csv):
        k = (r["image"], r["message"], r["geometry"])
        if k not in latest or r["completed_utc"] >= latest[k]["completed_utc"]:
            latest[k] = r
    allc = _read(ctrl_csv)
    bad = [r for r in latest.values() if r["result"] != "PASS"]
    badc = [c for c in allc if not c["result"].startswith("REJECTED")]
    per = defaultdict(Counter)
    for r in latest.values():
        per[r["geometry"]][r["result"]] += 1
    lines = [f"# Extraction check{(' - ' + a.label) if a.label else ''} (stream mode)", "",
             f"* Audit: `{a.audit}`; updated "
             f"{datetime.datetime.now(datetime.timezone.utc):%Y-%m-%d %H:%M} UTC"
             + ("" if a.final else " (embedding still running)")]
    if a.final:
        status = Counter(r["status"] for r in load_audit(a.audit))
        lines.append(f"* Conditions in audit: {sum(status.values())}; status counts: "
                     + ", ".join(f"{k} {v}" for k, v in sorted(status.items())))
    lines += [f"* Checked: every verified output, as it was written ({len(latest)} conditions)",
              f"* **Passed: {len(latest) - len(bad)} / {len(latest)}**",
              f"* **Wrong-key controls rejected by authentication: {len(allc) - len(badc)} / {len(allc)}** "
              f"(about 1 in {a.control_every} outputs; encryption, XOR and STC key in turn)",
              ("* Per-set mode: for each passed set the reference JPEG was recreated, checked as the stego's "
              "cover and turned into features with the stego; both JPEGs were then deleted") if a.per_set else
             ("* Passed outputs were deleted after their check" if a.delete_passed else "* Outputs kept"),
              "  (their SHA-256 stays in the audit and the .verified files); failed ones are in stego_failed/.",
              "", "| Geometry | Checked | Passed | Failed |", "|---|---|---|---|"]
    for g in sorted(per):
        c = per[g]
        lines.append(f"| {g} | {sum(c.values())} | {c['PASS']} | {sum(c.values()) - c['PASS']} |")
    if bad:
        lines += ["", "## Failures", ""] + [f"* {r['image']} / {r['message']} / {r['geometry']}: {r['reason']}"
                                         for r in bad[:50]]
    if badc:
        lines += ["", "## Wrong-key controls not rejected by authentication", ""] + [
            f"* {c['image']} / {c['message']} / {c['geometry']} with wrong {c['wrong_key']}: {c['result']}"
            for c in badc]
    (a.out / "SUMMARY.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 1 if a.final and (bad or badc) else 0


if __name__ == "__main__":
    sys.exit(main())
