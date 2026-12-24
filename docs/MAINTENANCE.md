# Maintenance guide: Linux and Python commands

Day-to-day commands for running, watching, repairing and cleaning up message lots on the server.
They come from real runs of release 1.1.0.0 (lots 1-3, December 2026). The lot workflow itself
is described in [LOTS.md](LOTS.md); this guide is the operator's cheat sheet.

Conventions:

- Run everything from the repository: `cd ~/RAP-UNIWARD`.
- `X` stands for a lot number (1, 2, 3, ...). Lot X uses messages 5X-4 to 5X of `msg/`
  (lot 1 = 001-005, lot 2 = 006-010, lot 3 = 011-015).
- Paste **commands only**, never output lines or the `user@host:~$` prompt; pasted output gives
  harmless but confusing `command not found` errors.
- Blocks in `( ... )` stop at the first error without closing your terminal.

---

## 1. Know which machine you are on

Cloned VMs can share one host name. Before acting, check which machine holds which lot:

```bash
hostname -I; df -h / | tail -1; ls ~/RAP-UNIWARD/results
```

Folder layout (as set in `config/lot.env`):

| Folder | Holds |
|---|---|
| `input/` | the 3,550 PNG cover images (needed by embedding, checks **and** the detect stage) |
| `msg/` | the 15 message files |
| `results/message_lot_X/` | one lot: records, verification, perset features and reports, detection |
| `results/packages/` | the result packages (`RAP-UNIWARD-1.1.0.0_message_lot_X.zip`) |
| `logs/` | run logs; `logs/message_lot_X/` holds embedding and detection logs |
| `~/rap-keys/keys.env` | the three keys (mode 600). **Back it up**: every extraction needs it |
| `~/rapdet-venv/` | the Python environment of the detection |

---

## 2. Status: is it running, is it done?

```bash
scripts/lot.sh run-status | tail -15        # the single-call run (all stages)
scripts/lot.sh embed-status X               # the embedding batch of lot X
scripts/lot.sh detect-status X              # a detection started with 'detect X'
scripts/lot.sh list                         # lots that are set up
tail -f "$(cat logs/run.current)"           # follow the run log live (Ctrl-C stops watching only)
```

Waiting stego JPEGs (per-set mode deletes each one after its check) and free space:

```bash
ls results/message_lot_X/stego | grep -c 'jpg$'
echo "checked: $(( $(wc -l < results/message_lot_X/verification/extraction_check.csv) - 1 ))"
df -h / | tail -1
```

### Which stages are finished, and did they succeed?

One command answers it for one lot or for every lot. It only reads files, so it is safe while jobs
run:

```bash
scripts/lot.sh check 2          # lot 2
scripts/lot.sh check            # every lot in results/
```

Example (lot 2 during its detection):

```
== message_lot_2   messages 006 007 008 009 010   (/home/scc/RAP-UNIWARD/results/message_lot_2)
  now running : run (stage detect)
  setup       : OK        5 message(s), 3550 images, 124250 conditions
  embedding   : OK        124250 of 124250 conditions; 121813 verified (98.04 %), 2437 without output
  extraction  : PROBLEM   121813 of 121813 checked: 121812 passed, 1 failed; 124 wrong-key controls, all rejected
  numbers     : OK        paper_numbers/SUMMARY.md (2026-12-23 15:40 UTC)
  classify    : OK        perset report (2026-12-23 15:52 UTC)
  detection   : RUNNING   1006 of 3550 images processed, 1005 with results
  package     : OUTDATED  RAP-UNIWARD-1.1.0.0_message_lot_2.zip (...) is older than the newest report
  cleanup     : NOT DONE  stego JPEGs, cache and features kept
  result      : needs a look: extraction, package; not finished: detection, cleanup
  next        : list the failed sets: section 7 of docs/MAINTENANCE.md
  ...
```

| State | Meaning |
|---|---|
| `OK` | finished and successful |
| `RUNNING` | being worked on now (a run's stage, the embedding batch or a detection) |
| `NOT DONE` | not started or not finished; a failed last attempt is shown with its exit code and log |
| `OUTDATED` | finished, but older than what it depends on (e.g. a detection made before the 2026-12-23 fix, a package older than a report): run that stage again |
| `PROBLEM` | finished with failures: failed extraction checks, wrong-key controls not rejected, detection images that failed with errors |

The `next` lines give the command for each open point. While a run is going they say so instead,
since the run continues by itself. The exit status is 0 only when every stage is OK, so
`scripts/lot.sh check 3 && echo "lot 3 complete"` works in scripts.

What each stage's check looks at: the audit (`records/audit_final_qf.csv`, one result per
condition), the latest independent check of each set and the wrong-key controls (`verification/`),
`paper_numbers/SUMMARY.md`, the per-set report, the detection manifests (also whether they were made
by the current code, using `~/rapdet-venv`) and its report, the package in `results/packages/`, and
`CLEANED.txt`.

### Where the results are

```
results/message_lot_X/paper_numbers/SUMMARY.md                   embedding numbers (completion, QF, PSNR)
results/message_lot_X/verification/SUMMARY.md                    independent extraction check
results/message_lot_X/perset/results/REPORT_perset_v1.1.0.0.md   classify: per-set detection (DCTR + FLD)
results/message_lot_X/detection/results/REPORT_v1.1.0.0.md       detect: comparison methods, cover-source check
```

---

## 3. Start, stop, continue

```bash
scripts/lot.sh run X                                    # all stages of lot X in the background
scripts/lot.sh run X STAGES=detect,package,cleanup      # only some stages
scripts/lot.sh run-stop                                 # stop the run (controller, embedding, checks)
scripts/lot.sh detect X                                 # the detect stage on its own
scripts/lot.sh detect-stop X
scripts/lot.sh classify X                               # per-set report from the saved features
scripts/lot.sh package X                                # rebuild the result package
scripts/lot.sh cleanup X DRY_RUN=true                   # what cleanup would delete, deleting nothing
scripts/lot.sh recheck X                                # check the lot's failed sets once more
```

Stages in order: `setup, embed, verify, numbers, classify, package, cleanup, detect, package, cleanup`.
A run continues where it stopped: run the same command again. Finished conditions and finished
detection images are kept.

### Restart only the controller (embedding keeps running)

Used to change checker settings during an embedding. Every check already done is recorded:

```bash
pid=$(cat logs/run.pid)
kill -TERM -- "-$pid"                          # the controller and its current check round
while kill -0 "$pid" 2>/dev/null; do sleep 2; done
scripts/lot.sh run X                           # attaches: "already running; waiting for it"
```

### Pause and resume the embedding (nothing is lost)

```bash
BPID=$(scripts/lot.sh embed-status X | grep -o 'pid=[0-9]*' | cut -d= -f2)
JPID=$(ps -s "$BPID" -o pid=,comm= | awk '$2=="java"{print $1}')
kill -STOP "$JPID"        # pause   (state T in: ps -o stat= -p "$JPID")
kill -CONT "$JPID"        # resume  (state S/R)
```

### Disk guard (pauses the embedding when free space runs low)

Pauses lot X's embedding below 8 GB free and resumes at 15 GB. Ends by itself when the embedding
finishes. Change `3` to the lot number:

```bash
pgrep -f disk_guard.sh >/dev/null && echo "guard already running" || {
cat > ~/disk_guard.sh <<'EOF'
#!/usr/bin/env bash
LOT=3
cd ~/RAP-UNIWARD
while true; do
  BPID=$(scripts/lot.sh embed-status $LOT | grep -o 'pid=[0-9]*' | cut -d= -f2)
  [ -z "$BPID" ] && { echo "$(date '+%F %T') lot $LOT embedding finished; guard ends"; exit 0; }
  JPID=$(ps -s "$BPID" -o pid=,comm= | awk '$2=="java"{print $1}')
  [ -z "$JPID" ] && { sleep 60; continue; }
  FREE=$(df --output=avail -BG / | tail -1 | tr -dc 0-9)
  STATE=$(ps -o stat= -p "$JPID" | cut -c1)
  if [ "$STATE" != T ] && [ "$FREE" -lt 8 ]; then
    kill -STOP "$JPID"; echo "$(date '+%F %T') paused embedding: free ${FREE}G"
  elif [ "$STATE" = T ] && [ "$FREE" -ge 15 ]; then
    kill -CONT "$JPID"; echo "$(date '+%F %T') resumed embedding: free ${FREE}G"
  fi
  sleep 60
done
EOF
chmod +x ~/disk_guard.sh
nohup ~/disk_guard.sh >> ~/RAP-UNIWARD/logs/disk_guard.log 2>&1 &
echo "guard started"; }
tail -3 ~/RAP-UNIWARD/logs/disk_guard.log      # pauses and resumes
pkill -f disk_guard.sh                         # stop the guard
```

---

## 4. CPU, memory and checker settings

```bash
scripts/lot.sh resources                       # cores online, memory plan per stage
cat /sys/devices/system/cpu/online             # the cores that really exist (a VM may list more)
free -g
grep -E '^(LOT_CPU_CORES|STREAM_CPU_CORES|STREAM_VERIFY_WORKERS|VERIFY_JAVA_HEAP|LOT_NICE|STAGES|PER_SET)=' config/lot.env
```

Rules learned on the 32-core / 188 GB VM:

- Use only core numbers shown as online (`0-31`); `taskset: Invalid argument` means a listed core
  does not exist.
- The per-set check takes about 30 s per set. The checkers must keep up with the embedding: if each
  `stream check:` round is bigger than the one before, add checkers or give them their own cores.
- Each checker needs about 5.5 GB (Java heap 4g plus features). Number of checkers for the memory
  available now: `W = (available GB - 10) / 5.5`, at most 24.
- Recommended split on 32 cores: `LOT_CPU_CORES=0-19`, `STREAM_CPU_CORES=20-31`,
  `STREAM_VERIFY_WORKERS=10..12`, `VERIFY_JAVA_HEAP=4g`.

Set checker values (one line each, then restart the controller as in section 3):

```bash
sed -i '/^STREAM_CPU_CORES=/d; /^STREAM_VERIFY_WORKERS=/d' config/lot.env
printf 'STREAM_CPU_CORES=20-31\nSTREAM_VERIFY_WORKERS=12\n' >> config/lot.env
```

Move a running embedding to other cores without stopping it:

```bash
taskset -a -cp 0-19 "$JPID"        # JPID as in section 3
```

`LOT_NICE=5` lowers the run's CPU priority so the server stays responsive; it costs nothing when the
machine is otherwise idle (`LOT_NICE=0` on a machine used for nothing else).

---

## 5. Disk space

```bash
df -h / | tail -1
du -sh ~/RAP-UNIWARD/*/ ~/rapdet-venv 2>/dev/null | sort -hr
du -sh results/message_lot_*/{stego,perset/features,detection} 2>/dev/null
```

Rough needs per lot: PNGs 15 GB (shared), per-set features about 9.5 GB, detection features
10-15 GB, plus the stego backlog while checks catch up (about 0.56 MB per JPEG).

### Use unallocated disk space (online, no reboot)

```bash
sudo vgs                                              # VFree > 0 means unused space
sudo lvs
sudo lvextend -r -l +100%FREE /dev/ubuntu-vg/ubuntu-lv   # only if VFree > 0
sudo resize2fs /dev/ubuntu-vg/ubuntu-lv                  # only if lvs is larger than df shows
df -h / | tail -1
```

### Safe clean-ups

```bash
~/rapdet-venv/bin/python -m pip cache purge
sudo apt-get clean
sudo journalctl --vacuum-size=200M
# PyTorch and its GPU libraries (~5 GB): the detection code never loads them
PK=$(~/rapdet-venv/bin/python -m pip list --format=freeze 2>/dev/null | grep -iE '^(nvidia-|cuda-|torch|triton)' | cut -d= -f1)
[ -n "$PK" ] && ~/rapdet-venv/bin/python -m pip uninstall -y -q $PK
```

Per-set features may go only after the lot's classify report and package exist:

```bash
scripts/lot.sh classify X && scripts/lot.sh package X \
  && ls results/message_lot_X/perset/results/REPORT_perset_v1.1.0.0.md \
  && rm -rf results/message_lot_X/perset/features
```

**Never delete** `results/message_lot_X/stego/*.jpg` by hand: those outputs are not checked yet.
Let the checks delete them, or pause the embedding (section 3).

---

## 6. Python environment (`~/rapdet-venv`)

```bash
[ -x ~/rapdet-venv/bin/python ] || python3 -m venv ~/rapdet-venv
~/rapdet-venv/bin/python -m pip install -r ~/RAP-UNIWARD/detection/requirements.txt
~/rapdet-venv/bin/python -c "import numpy, scipy, pandas, sklearn, jpeglib, conseal, sealwatch; print('detection environment OK')"
```

Functional test (imports, DCTR features, detector training) on this CPU:

```bash
cd ~/RAP-UNIWARD
PYTHONPATH=detection ~/rapdet-venv/bin/python - <<'EOF'
import numpy as np, tempfile, os, time, jpeglib
from rapdet import features, jpegtools, perset
img = (np.random.default_rng(1).random((512, 512, 3)) * 255).astype(np.uint8)
p = os.path.join(tempfile.mkdtemp(), "t.jpg")
jpeglib.from_spatial(img).write_spatial(p, qt=80)
t = time.time(); f = features.dctr(jpegtools.read(p), 80)
print("DCTR features ok:", f.shape, f"{time.time() - t:.1f} s")
EOF
PYTHONPATH=detection ~/rapdet-venv/bin/python detection/tests/test_classify_synthetic.py | tail -1
```

Find which package stops with `Illegal instruction` (a VM CPU model without AVX/AVX2):

```bash
for f in sse4_2 popcnt avx avx2 fma avx512f; do grep -qw $f /proc/cpuinfo && echo "$f: yes" || echo "$f: NO"; done
for m in numpy scipy pandas sklearn jpeglib conseal sealwatch; do
  ~/rapdet-venv/bin/python -c "import $m" 2>/dev/null && echo "$m: ok" || echo "$m: CRASH (exit $?)"
done
```

duckdb is no longer used (its wheels need AVX2). Setting the VM's CPU type to `host` gives the
system all instructions of the physical processor and makes Java, libjpeg-turbo and numpy faster.

System packages (Ubuntu), between lots:

```bash
sudo apt update
sudo apt install -y openjdk-21-jdk build-essential libjpeg-dev python3 python3-venv python3-dev python3-pip git git-lfs util-linux procps zip unzip curl
```

---

## 7. Checking results

### Sets whose latest extraction check failed

```bash
python3 - <<'EOF'
import csv, sys, os
csv.field_size_limit(sys.maxsize)
LOT = 3
f = os.path.expanduser(f"~/RAP-UNIWARD/results/message_lot_{LOT}/verification/extraction_check.csv")
latest = {}
for r in csv.DictReader(open(f, newline="")):
    k = (r["image"], r["message"], r["geometry"])
    if k not in latest or r["completed_utc"] >= latest[k]["completed_utc"]:
        latest[k] = r
bad = [r for r in latest.values() if r["result"] != "PASS"]
print(len(bad), "sets whose latest check failed")
for r in bad[:20]:
    print(r["image"], "m" + r["message"], r["geometry"], "|", r["reason"], "|", (r.get("log_tail") or "")[:120])
EOF
```

`OutOfMemoryError` in the log means the checker's Java heap was too small; the checks retry with
4x the heap and re-check such sets by themselves. Their JPEGs wait in `stego_failed/`.

To check every failed set of a finished lot once more (any reason; the stego is taken back from
`stego_failed/`, checked with a bigger heap, and its features computed again in per-set mode):

```bash
scripts/lot.sh recheck X
scripts/lot.sh check X          # extraction should now be OK
```

It refuses while the lot's embedding or a run's embed/verify stage is going (their own checks
handle the outputs then). A set that still fails after `recheck` is a real failure to look at.

### Wrong-key controls (every one must be REJECTED)

```bash
python3 - <<'EOF'
import csv, collections, os
LOT = 3
f = os.path.expanduser(f"~/RAP-UNIWARD/results/message_lot_{LOT}/verification/wrong_key_control.csv")
rows = list(csv.DictReader(open(f, newline="")))
print(len(rows), "wrong-key controls")
for (key, res), n in sorted(collections.Counter((r["wrong_key"], r["result"]) for r in rows).items()):
    print(f"  wrong {key:12s}: {res:22s} {n}")
EOF
```

### Speed of the checks (seconds per set, memory retries)

```bash
python3 - <<'EOF'
import csv, sys, os, statistics as st
csv.field_size_limit(sys.maxsize)
LOT = 3
f = os.path.expanduser(f"~/RAP-UNIWARD/results/message_lot_{LOT}/verification/extraction_check.csv")
rows = [r for r in csv.DictReader(open(f, newline="")) if r["result"] == "PASS"]
def t(r):
    try: return float(r.get("seconds") or 0) + float(r.get("set_seconds") or 0)
    except ValueError: return 0.0
for name, part in (("first 5000", rows[:5000]), ("last 5000", rows[-5000:])):
    print(f"{name}: median {st.median(map(t, part)):.1f} s per set, "
          f"memory retries {sum(1 for r in part if r.get('heap_retry'))}")
EOF
```

### Was the detection made with the current code?

Images processed with an older simulator are redone automatically when the detection runs again.
To count them:

```bash
cd ~/RAP-UNIWARD
PYTHONPATH=detection ~/rapdet-venv/bin/python - <<'EOF'
import json, glob, collections
LOT = 2
from rapdet.common import config_hash
now = config_hash(json.load(open(f"results/message_lot_{LOT}/study.json")))
c = collections.Counter(json.load(open(m)).get("config_hash") == now
                        for m in glob.glob(f"results/message_lot_{LOT}/detection/manifest/*.json")
                        if not m.endswith(".partial.json"))
print("images made with the current code:", c[True], "| with older code:", c[False])
EOF
```

---

## 8. Updating the code (laptop -> GitHub -> server)

Laptop, applying a patch file:

```bash
(
set -e
cd ~/git-vault/RAP-UNIWARD
git am --quit 2>/dev/null || rm -rf .git/rebase-apply     # clears a stuck earlier 'git am'
git pull --ff-only origin main
git am ~/Downloads/NNNN-name.patch
git push origin main
git log --oneline -3
)
```

Server, updating while keeping local edits (`config/lot.env` is ignored by git and never touched):

```bash
(
set -e
cd ~/RAP-UNIWARD
scripts/lot.sh run-stop                                   # lot.sh must not change under a running controller
[ -z "$(git status --porcelain --untracked-files=no)" ] || git stash push -m "server edits"
git pull --rebase origin main
git stash list | grep -q "server edits" && git stash pop
git log --oneline -3
)
```

If `git stash pop` reports a conflict, the edits stay in `git stash list`; resolve before running.

---

## 9. Errors seen and their fixes

| Message | Cause | Fix |
|---|---|---|
| `taskset: failed to set pid ...: Invalid argument` | a core in `STREAM_CPU_CORES`/`LOT_CPU_CORES` is not online | use cores from `cat /sys/devices/system/cpu/online` |
| `stream check:` rounds keep growing, `stego/` fills up | checkers slower than the embedding | more checkers or own cores (section 4); pause the embedding meanwhile |
| `java.lang.OutOfMemoryError: Java heap space` in a check | checker heap too small (large 4:4:4 images) | automatic retry with 4x heap; set `VERIFY_JAVA_HEAP=4g` |
| `ModuleNotFoundError: No module named 'numpy'` | incomplete Python environment | `pip install -r detection/requirements.txt` into `~/rapdet-venv` |
| `Illegal instruction (core dumped)`, exit 132 | a compiled package needs AVX/AVX2 the VM hides | section 6; VM CPU type `host` |
| `RuntimeWarning: target unreachable, lambda is infinite` | old baseline simulator (before 2026-12-23) | update; rerun `detect X` (old images are redone) |
| `JSONDecodeError` right after `detect started` | empty `study.json` (old lot.sh, run stopped mid-write) | update; it is rebuilt automatically |
| `FileNotFoundError: no .png files in .../input` | PNGs missing on this machine | copy the same 3,550 PNGs back into `input/` |
| `OSError: [Errno 28] No space left on device` | disk full | section 5; for detection also `rm -rf results/message_lot_X/detection` before restarting, since images finished with `ok=0/...` would be skipped |
| `ok=0/42` on a detection image, with `ERROR` records | every job of that image failed (often a full disk) | fix the cause, delete the lot's `detection/` folder, run `detect X` again |
| `ok=0/42` with only `INFEASIBLE` and `NO_COVER` | RAP-UNIWARD found no QF for that image in any geometry, so there is no stego to compare (one of the images with no verified output) | nothing: a correct result, counted in the report's feasibility table |
| cleanup: `the extraction check found failures` | at least one set's latest check is FAIL | list them (section 7), then `scripts/lot.sh recheck X` |
| `reference/features: ERROR features [Errno 2] No such file or directory: ...cover.<pid>.tmp.npy` | two checker threads saved the same shared cover vector under one temporary name (fixed 2026-12-24); the extraction itself passed | update, then `scripts/lot.sh recheck X` |
| `Not possible to fast-forward` / `You have unstaged changes` | server has its own commits or edits | section 8 (rebase with stash) |
| `previous rebase directory .git/rebase-apply still exists` | a stuck `git am` | `git am --quit` |
| `command not found` for lines like `classify ...` or `File "..."` | output pasted into the shell | paste commands only |
