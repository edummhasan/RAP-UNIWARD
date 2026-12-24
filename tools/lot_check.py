#!/usr/bin/env python3
"""Which stages of a message lot are finished, and did each one succeed?

Called by `scripts/lot.sh check [X]`, which passes the lot's folders. Reads files only; safe while
jobs run. For each stage it prints one of

    OK        finished and successful
    RUNNING   being worked on now
    NOT DONE  not started or not finished (with the last attempt's exit code, if one failed)
    OUTDATED  finished, but older than what it depends on: run that stage again
    PROBLEM   finished with failures that need a look

followed by the evidence and, where something is left, the command for the next step.
Exit status: 0 when every stage is OK, 1 otherwise.
"""
from __future__ import annotations

import argparse
import csv
import datetime
import glob
import json
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

csv.field_size_limit(sys.maxsize)
UTC = datetime.timezone.utc
# Detection results made before the baseline simulator fix (2026-12-23) must be made again.
DETECTION_FIX = datetime.datetime(2026, 12, 23, 17, 0, tzinfo=UTC)
STAGE_ORDER = ["setup", "embed", "verify", "numbers", "classify", "package", "cleanup", "detect"]


def mtime(p: Path) -> datetime.datetime | None:
    return datetime.datetime.fromtimestamp(p.stat().st_mtime, UTC) if p.exists() else None


def stamp(t: datetime.datetime | None) -> str:
    return t.strftime("%Y-%m-%d %H:%M UTC") if t else "-"


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ValueError):
        return False


def pid_file_alive(p: Path) -> int:
    try:
        pid = int(p.read_text().strip())
    except (OSError, ValueError):
        return 0
    return pid if pid_alive(pid) else 0


def batch_alive(control: Path) -> int:
    """The embedding batch of tools/background.py: alive only if pid and start time still match."""
    try:
        st = json.loads((control / "state.json").read_text())
        pid = int(st.get("pid", 0))
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return pid if fields[19] == str(st.get("starttime")) else 0
    except (OSError, ValueError, IndexError, json.JSONDecodeError):
        return 0


def run_events(run_logs: Path, lot: int) -> tuple[dict, Path | None]:
    """Last 'lot X: STAGE started/finished (exit N)' line of each stage, over all run logs."""
    pat = re.compile(rf"^\[([^\]]+)\] lot {lot}: (\w+) (started|finished \(exit (\d+)\))")
    last, where = {}, None
    for f in sorted(run_logs.glob("run_v*.log"), key=lambda p: p.stat().st_mtime):
        try:
            for line in f.open(errors="replace"):
                m = pat.match(line)
                if m:
                    code = None if m.group(3) == "started" else int(m.group(4))
                    last[m.group(2)] = dict(time=m.group(1), finished=code is not None, exit=code, log=f)
                    where = f
        except OSError:
            pass
    return last, where


def current_run(run_logs: Path, lot: int) -> str | None:
    """The stage the single-call run is doing for this lot right now, if a run is going."""
    pid = pid_file_alive(run_logs / "run.pid")
    if not pid:
        return None
    try:
        lots = (run_logs / "run.lots").read_text().split()
    except OSError:
        lots = []
    if lots and str(lot) not in lots:
        return None
    try:
        log = Path((run_logs / "run.current").read_text().strip())
    except OSError:
        return "run going"
    pat = re.compile(rf"\] lot {lot}: (\w+) (started|finished)")
    stage = None
    try:
        for line in log.open(errors="replace"):
            m = pat.search(line)
            if m:
                stage = m.group(1) if m.group(2) == "started" else None
    except OSError:
        pass
    return stage or "run going (between stages)"


def config_hash(python: str, root: Path, study: Path) -> str | None:
    """The detection configuration hash of the current code (needs the detection environment)."""
    if not Path(python).is_file():
        return None
    code = ("import json, sys; from rapdet.common import config_hash; "
            "print(config_hash(json.load(open(sys.argv[1]))))")
    try:
        p = subprocess.run([python, "-c", code, str(study)], capture_output=True, text=True, timeout=120,
                           env={**os.environ, "PYTHONPATH": str(root / "detection")})
        return p.stdout.strip() or None if p.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


class Report:
    def __init__(self):
        self.rows, self.todo = [], []

    def add(self, stage: str, state: str, text: str, todo: str | None = None):
        self.rows.append((stage, state, text))
        if todo:
            self.todo.append(todo)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lot", type=int, required=True)
    ap.add_argument("--lot-dir", type=Path, required=True)
    ap.add_argument("--lot-logs", type=Path, required=True)
    ap.add_argument("--run-logs", type=Path, required=True)
    ap.add_argument("--package", type=Path, required=True)
    ap.add_argument("--version", required=True)
    ap.add_argument("--python", default="", help="python of the detection environment (for the code check)")
    a = ap.parse_args()
    lot, d, v = a.lot, a.lot_dir, a.version
    root = Path(__file__).resolve().parents[1]
    cmd = f"scripts/lot.sh"
    r = Report()
    events, _ = run_events(a.run_logs, lot)

    def last_failure(stage: str) -> str:
        e = events.get(stage)
        if e and e["finished"] and e["exit"]:
            return f"; last attempt failed (exit {e['exit']}, {e['time']}, see {e['log']})"
        return ""

    # ---- what is running now ----------------------------------------------------------------
    running = []
    stage_now = current_run(a.run_logs, lot)
    if stage_now:
        running.append(f"run (stage {stage_now})" if not stage_now.startswith("run") else stage_now)
    emb_pid = batch_alive(a.lot_logs / "embedding")
    if emb_pid:
        running.append(f"embedding batch (pid {emb_pid})")
    det_pid = pid_file_alive(a.lot_logs / "detection" / "detection.pid")
    if det_pid:
        running.append(f"detection (pid {det_pid})")
    detecting = bool(det_pid) or stage_now == "detect"

    # ---- setup --------------------------------------------------------------------------------
    info = {}
    if (d / "lot.info").is_file():
        info = dict(l.rstrip("\n").split("=", 1) for l in (d / "lot.info").open() if "=" in l)
    msgs = info.get("messages", "").split()
    total = int(info.get("conditions", 0) or 0)
    n_images = int(info.get("png_count", 0) or 0)
    have = sorted(p.stem for p in (d / "messages").glob("*.msg"))
    study_ok = False
    try:
        json.loads((d / "study.json").read_text())
        study_ok = True
    except (OSError, ValueError):
        pass
    if not info:
        r.add("setup", "NOT DONE", "no lot.info", f"{cmd} setup {lot}")
    elif have != sorted(msgs):
        r.add("setup", "PROBLEM", f"messages {' '.join(msgs)} expected, found {' '.join(have) or 'none'}",
              f"{cmd} setup {lot}")
    else:
        r.add("setup", "OK" if study_ok else "PROBLEM",
              f"{len(msgs)} message(s), {n_images} images, {total} conditions"
              + ("" if study_ok else "; study.json missing or damaged (rebuilt at the next detection start)"))

    # ---- embedding ----------------------------------------------------------------------------
    audit = d / "records" / "audit_final_qf.csv"
    last = {}
    if audit.is_file():
        for row in csv.DictReader(audit.open(newline="", encoding="utf-8")):
            last[(row["image_id_text"], row["message_id_text"], row["sampling_geometry"])] = row["status"]
    st = Counter(last.values())
    verified = st.get("VERIFIED_SUCCESS", 0)
    other = len(last) - verified
    detail = (f"{len(last)} of {total} conditions; {verified} verified"
              + (f" ({100 * verified / len(last):.2f} %), {other} without output" if last else ""))
    if total and len(last) >= total:
        r.add("embedding", "OK", detail)
    elif emb_pid or stage_now == "embed":
        r.add("embedding", "RUNNING", detail)
    else:
        r.add("embedding", "NOT DONE", detail + last_failure("embed"), f"{cmd} run {lot}")
    emb_done = bool(total) and len(last) >= total

    # ---- independent extraction check -----------------------------------------------------------
    vdir = d / "verification"
    latest = {}
    if (vdir / "extraction_check.csv").is_file():
        for row in csv.DictReader((vdir / "extraction_check.csv").open(newline="", encoding="utf-8")):
            k = (row["image"], row["message"], row["geometry"])
            if k not in latest or row.get("completed_utc", "") >= latest[k].get("completed_utc", ""):
                latest[k] = row
    passed = sum(x["result"] == "PASS" for x in latest.values())
    failed = len(latest) - passed
    ctrl = list(csv.DictReader((vdir / "wrong_key_control.csv").open(newline="", encoding="utf-8"))) \
        if (vdir / "wrong_key_control.csv").is_file() else []
    bad_ctrl = sum(not x["result"].startswith("REJECTED") for x in ctrl)
    waiting = len(glob.glob(str(d / "stego" / "*_stego.jpg")))
    detail = (f"{len(latest)} of {verified} checked: {passed} passed, {failed} failed; "
              + (f"{len(ctrl)} wrong-key controls, " + ("all rejected" if not bad_ctrl else f"{bad_ctrl} NOT rejected")
               if ctrl else "no wrong-key control yet")
              + (f"; {waiting} stego JPEGs waiting" if waiting else ""))
    if verified and len(latest) >= verified and emb_done:
        if failed or bad_ctrl:
            r.add("extraction", "PROBLEM", detail,
                  f"see why (section 7 of docs/MAINTENANCE.md), then: {cmd} recheck {lot}")
        else:
            r.add("extraction", "OK", detail)
    elif emb_pid or stage_now in ("embed", "verify"):
        r.add("extraction", "RUNNING", detail)
    else:
        r.add("extraction", "NOT DONE", detail + last_failure("verify"), f"{cmd} run {lot}")
    check_time = mtime(vdir / "extraction_check.csv")

    # ---- paper numbers ------------------------------------------------------------------------
    pn = d / "paper_numbers" / "SUMMARY.md"
    if not pn.is_file():
        r.add("numbers", "RUNNING" if stage_now == "numbers" else "NOT DONE", "no paper_numbers/SUMMARY.md"
              + last_failure("numbers"), None if stage_now == "numbers" else f"{cmd} numbers {lot}")
    elif mtime(audit) and mtime(pn) < mtime(audit):
        r.add("numbers", "OUTDATED", f"made {stamp(mtime(pn))}, before the last embedding records",
              f"{cmd} numbers {lot}")
    else:
        r.add("numbers", "OK", f"paper_numbers/SUMMARY.md ({stamp(mtime(pn))})")

    # ---- classify (per-set detection) -----------------------------------------------------------
    rep = d / "perset" / "results" / f"REPORT_perset_v{v}.md"
    feats = d / "perset" / "features"
    if not (d / "perset").exists():
        r.add("classify", "OK", "not used by this lot (no per-set mode)")
    elif not rep.is_file():
        state = "RUNNING" if stage_now == "classify" else "NOT DONE"
        r.add("classify", state, "no per-set report" + last_failure("classify"),
              None if state == "RUNNING" else f"{cmd} classify {lot}")
    elif check_time and mtime(rep) < check_time - datetime.timedelta(minutes=5):
        r.add("classify", "OUTDATED", f"report {stamp(mtime(rep))} is older than the extraction check",
              f"{cmd} classify {lot}")
    else:
        r.add("classify", "OK", f"perset report ({stamp(mtime(rep))})"
              + ("" if feats.exists() else "; features already deleted"))

    # ---- detection (comparison methods, cover-source check) -------------------------------------
    det_rep = d / "detection" / "results" / f"REPORT_v{v}.md"
    mans = [Path(m) for m in glob.glob(str(d / "detection" / "manifest" / "*.json"))
            if not m.endswith(".partial.json")]
    now_hash = config_hash(a.python, root, d / "study.json") if (mans and study_ok) else None
    # An image without any OK record is either "no RAP output" (RAP-UNIWARD found no QF in range in
    # any geometry: INFEASIBLE, and the cover and comparison methods NO_COVER, which is a correct
    # result) or damaged (ERROR records, e.g. a full disk); only damaged images need redoing.
    complete = with_ok = damaged = no_rap = old = 0
    for m in mans:
        try:
            j = json.loads(m.read_text())
        except (OSError, ValueError):
            damaged += 1
            continue
        complete += bool(j.get("complete"))
        recs = j.get("records", [])
        ok = sum(x.get("status") == "OK" for x in recs)
        with_ok += ok > 0
        if j.get("complete") and ok == 0:
            if recs and all(x.get("status") in ("INFEASIBLE", "NO_COVER") for x in recs):
                no_rap += 1
            else:
                damaged += 1
        old += bool(now_hash) and j.get("config_hash") != now_hash
    detail = (f"{len(mans)} of {n_images} images processed, {with_ok} with results"
              + (f", {no_rap} where RAP-UNIWARD has no output (nothing to compare)" if no_rap else "")
              + (f", {damaged} FAILED (errors, e.g. a full disk)" if damaged else "")
              + (f", {old} made with older code" if old else "")
              + ("" if now_hash or not mans else " (code check skipped: no detection environment)"))
    if detecting:
        r.add("detection", "RUNNING", detail)
    elif det_rep.is_file():
        stale = mtime(det_rep) < DETECTION_FIX or old
        if stale:
            r.add("detection", "OUTDATED", f"report {stamp(mtime(det_rep))}; " + detail
                  + "; made before the detection fix", f"{cmd} detect {lot}")
        elif damaged:
            r.add("detection", "PROBLEM", f"report {stamp(mtime(det_rep))}; " + detail,
                  f"failed images are skipped on restart: delete {d / 'detection'} and run "
                  f"{cmd} detect {lot}")
        else:
            r.add("detection", "OK", f"report ({stamp(mtime(det_rep))}); " + detail)
    else:
        hint = f"{cmd} detect {lot}"
        if damaged:
            hint = f"delete {d / 'detection'} (failed images would be skipped), then {hint}"
        r.add("detection", "NOT DONE", detail + last_failure("detect"), hint)

    # ---- package and cleanup ------------------------------------------------------------------
    reports = [p for p in (pn, rep, det_rep, vdir / "SUMMARY.md") if p.is_file()]
    newest = max((mtime(p) for p in reports), default=None)
    if not a.package.is_file():
        r.add("package", "RUNNING" if stage_now == "package" else "NOT DONE", "no package yet",
              None if stage_now == "package" else f"{cmd} package {lot}")
    elif newest and mtime(a.package) < newest:
        r.add("package", "OUTDATED", f"{a.package.name} ({stamp(mtime(a.package))}) is older than the newest report",
              f"{cmd} package {lot}")
    else:
        r.add("package", "OK", f"{a.package} ({a.package.stat().st_size / 1e6:.1f} MB, {stamp(mtime(a.package))})")
    cleaned = d / "CLEANED.txt"
    if cleaned.is_file():
        r.add("cleanup", "OK", f"done ({stamp(mtime(cleaned))})")
    else:
        r.add("cleanup", "NOT DONE", "stego JPEGs, cache and features kept" + last_failure("cleanup"),
              f"{cmd} cleanup {lot} DRY_RUN=true   (it refuses while a stage above is not OK)")

    # ---- print ----------------------------------------------------------------------------------
    print(f"== message_lot_{lot}   messages {' '.join(msgs) or '?'}   ({d})")
    print(f"  now running : {', '.join(running) if running else 'nothing'}")
    for stage, state, text in r.rows:
        print(f"  {stage:<11} : {state:<8}  {text}")
    states = [s for _, s, _ in r.rows]
    if all(s == "OK" for s in states):
        print("  result      : ALL DONE - every stage finished successfully")
        return 0
    bad = [st_ for st_, s, _ in r.rows if s in ("PROBLEM", "OUTDATED")]
    left = [st_ for st_, s, _ in r.rows if s in ("NOT DONE", "RUNNING")]
    print("  result      : " + "; ".join(x for x in (
        ("needs a look: " + ", ".join(bad)) if bad else "",
        ("not finished: " + ", ".join(left)) if left else "") if x))
    if stage_now and not bad:
        print("  next        : nothing to do now - the run goes on with its remaining stages")
    else:
        for t in dict.fromkeys(r.todo):
            print(f"  next        : {t}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
