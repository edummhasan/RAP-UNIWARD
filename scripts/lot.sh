#!/usr/bin/env bash
# Message lots: run, check and package RAP-UNIWARD experiments one lot of messages at a time.
#
# One call does everything in one background job (settings as NAME=value after the lots):
#   scripts/lot.sh run LOTS [NAME=value ...]   LOTS: 1 | 1,2,3 | 1-3. Stages, in order, for each lot:
#                                          setup, embed, verify, numbers, detect, package (STAGES=...);
#                                          add cleanup to STAGES to delete the stego JPEGs at the end.
#                                          Run it again to continue: finished stages are kept.
#   scripts/lot.sh run-status              RUNNING or STOPPED, the stage of each lot, the last log lines
#   scripts/lot.sh run-stop                stop the run, with its embedding batch and detection
#   e.g. scripts/lot.sh run 1-3 PNG_DIR=/data/png WORK=/data/lots LOT_CPU_CORES=0-29 LOT_JAVA_HEAP=64g
#   STREAM=true: while the batch embeds, every output is extracted independently as soon as it is
#   written and deleted once it passed, so the disk holds only outputs not yet checked.
#   PER_SET=true: each set {image, message, geometry} is finished on its own: embedding, its reference
#   JPEG, independent extraction, cover check and detection features; then both JPEGs are deleted.
#   Stage 'classify' trains the detectors on all sets' features and gives each set its own result.
#
# Single stages:
#   scripts/lot.sh prepare                 one time: keys file and Python environment
#   scripts/lot.sh resources               show the cores, memory and Java settings every stage will use
#   scripts/lot.sh setup         X         make message lot X (its messages are fixed from then on)
#   scripts/lot.sh embed         X         start the embedding batch in the background (RESUME=true to continue)
#   scripts/lot.sh embed-status  X         RUNNING or STOPPED, and the log path   (also: embed-tail, embed-stop)
#   scripts/lot.sh verify        X         independent extraction check + wrong-key controls
#   scripts/lot.sh numbers       X         paper tables for the lot, and the thesis numbers for the same messages
#   scripts/lot.sh detect-pilot  X         detection study on the first DET_PILOT images (foreground)
#   scripts/lot.sh detect        X         full detection study in the background: pipeline, classify, report
#   scripts/lot.sh detect-status X         RUNNING or STOPPED, and the last log lines   (also: detect-stop)
#   scripts/lot.sh classify      X         per-set mode: detectors per geometry from every set's features
#   scripts/lot.sh package       X         zip the lot's results as RAP-UNIWARD-<VERSION>_message_lot_X.zip
#   scripts/lot.sh cleanup       X         delete the lot's stego JPEGs once every stage has succeeded
#                                          (DRY_RUN=true lists them first; FORCE_CLEANUP=true skips the checks)
#   scripts/lot.sh status        X         one-screen overview of lot X
#   scripts/lot.sh recheck       X         check again every set of lot X whose latest extraction check failed
#   scripts/lot.sh check         [X]       which stages of lot X (or of every lot) are finished, and
#                                          whether each succeeded: OK, RUNNING, NOT DONE, OUTDATED, PROBLEM
#   scripts/lot.sh list                    all lots and their messages
#
# Lot X uses messages (X-1)*LOT_SIZE+1 ... X*LOT_SIZE of MSG_SOURCE in name order, or the ids in
# LOT_MSGS="001 002 ..." given at setup. Everything lot X produces is kept in $WORK/message_lot_X/.
# Settings: config/lot.env (copy config/lot.env.example). The embedding always runs the thesis
# configuration: balance profile B and the conformance QF search 75-100.
set -Eeuo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
SELF="$ROOT/scripts/$(basename -- "${BASH_SOURCE[0]}")"
cd "$ROOT"
VERSION="$(<VERSION)"
SETTINGS="${LOT_SETTINGS:-$ROOT/config/lot.env}"

die() { echo "lot.sh: $*" >&2; exit 2; }
usage() { sed -n '2,44p' "$SELF" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }

[[ $# -ge 1 ]] || usage 2
CMD="$1"; shift
[[ "$CMD" == -h || "$CMD" == --help || "$CMD" == help ]] && usage 0
LOT=""
if [[ $# -gt 0 && "$1" != *=* ]]; then LOT="$1"; shift; fi

# Settings: config/lot.env (or, without one, config/lot.env.example), on top of the batch's cache
# settings (config/local.env, else cpu.env.example). NAME=value arguments and variables set in the
# shell (RESUME=true scripts/lot.sh embed 1) win over both files and reach every stage of a run.
OVERRIDABLE=(RESUME FORCE LOT_MSGS LOT_GEOMETRIES LOT_CPU_CORES LOT_JAVA_HEAP LOT_JAVA_OPTS_EXTRA LOT_NICE
  LOT_MEMORY_LIMIT_PERCENT VERIFY_SAMPLE VERIFY_WORKERS VERIFY_JAVA_HEAP WRONG_KEY_CONTROLS
  DET_WORKERS DET_JAVA_HEAP DET_CLASSIFY_WORKERS DET_GEOMETRIES DET_QFS DET_PILOT DET_MIN_IMAGES
  DET_SPLITS PACKAGE_STEGO PNG_DIR WORK KEYS_FILE RAPDET_VENV MSG_SOURCE LOT_SIZE
  STAGES POLL_SECONDS REDO_DETECT LOG_DIR DRY_RUN FORCE_CLEANUP STREAM STREAM_VERIFY_WORKERS CONTROL_EVERY CLEANUP_FEATURES PER_SET STREAM_CPU_CORES)
for kv in "$@"; do
  [[ "$kv" =~ ^([A-Z][A-Z0-9_]*)=(.*)$ ]] || die "unexpected argument '$kv': give settings as NAME=value"
  [[ " ${OVERRIDABLE[*]} " == *" ${BASH_REMATCH[1]} "* ]] || die "unknown setting ${BASH_REMATCH[1]} (see config/lot.env.example)"
  export "${BASH_REMATCH[1]}=${BASH_REMATCH[2]}"
done
declare -A GIVEN=()
for v in "${OVERRIDABLE[@]}"; do [[ -n "${!v+x}" ]] && GIVEN[$v]="${!v}"; done
if [[ -f config/local.env ]]; then source config/local.env; else source config/cpu.env.example; fi
if [[ -f "$SETTINGS" ]]; then source "$SETTINGS"; else source config/lot.env.example; fi
for v in "${!GIVEN[@]}"; do printf -v "$v" '%s' "${GIVEN[$v]}"; export "$v"; done
: "${PNG_DIR:?set PNG_DIR in $SETTINGS}" "${WORK:?set WORK in $SETTINGS}"
MSG_SOURCE="${MSG_SOURCE:-$ROOT/dataset/messages}"
# Folder names without a leading / are inside the repository: PNG_DIR=input MSG_SOURCE=msg WORK=results LOG_DIR=logs
[[ "$MSG_SOURCE" = /* ]] || MSG_SOURCE="$ROOT/$MSG_SOURCE"
[[ "$PNG_DIR" = /* ]] || PNG_DIR="$ROOT/$PNG_DIR"
[[ "$WORK" = /* ]] || WORK="$ROOT/$WORK"
# Logs: by default in $WORK/logs (the run) and $WORK/message_lot_X/logs (each lot); with LOG_DIR set,
# in $LOG_DIR (the run) and $LOG_DIR/message_lot_X (each lot).
if [[ -n "${LOG_DIR:-}" ]]; then [[ "$LOG_DIR" = /* ]] || LOG_DIR="$ROOT/$LOG_DIR"; RUN_LOGS="$LOG_DIR"; else RUN_LOGS="$WORK/logs"; fi
LOT_SIZE="${LOT_SIZE:-5}"
LOT_GEOMETRIES="${LOT_GEOMETRIES:-ALL_GEOMETRY}"
KEYS_FILE="${KEYS_FILE:-$HOME/rap-keys/keys.env}"
RAPDET_VENV="${RAPDET_VENV:-$HOME/rapdet-venv}"
PY="$RAPDET_VENV/bin/python"
HIST_AUDIT="$ROOT/dataset/runtime-log-data/01_SELECTED_AUDIT.csv"

# ---- resources: cores, memory and Java settings --------------------------------------------
# CORES_LIST/NCORES: the cores every stage is pinned to (taskset); MEM_*_MB from /proc/meminfo.
# USABLE_LIST/NUSABLE: the cores this machine really has online for us. `nproc --all` can count far more
# (a VM may report CPUs it could hot-plug), and taskset cannot pin to those.
# STREAM_LIST: the cores of the stream checkers (STREAM_CPU_CORES; empty = the cores of the embedding).
read -r CORES_LIST NCORES MEM_TOTAL_MB MEM_AVAIL_MB USABLE_LIST NUSABLE STREAM_LIST < <(python3 - "${LOT_CPU_CORES:-}" "${STREAM_CPU_CORES:-}" <<'EOF' || true
import os, sys
usable = sorted(os.sched_getaffinity(0))
def runs(cores):
    out, start = [], cores[0]
    for prev, cur in zip(cores, cores[1:] + [None]):
        if cur != prev + 1:
            out.append(f"{start}-{prev}" if prev != start else f"{start}"); start = cur
    return ",".join(out)
def parse(name, spec):
    spec = spec.replace(" ", "")
    if not spec:
        return None
    cores = set()
    try:
        for part in spec.split(","):
            a, _, b = part.partition("-")
            cores.update(range(int(a), int(b or a) + 1))
    except ValueError:
        print(f"lot.sh: {name}={spec}: use core numbers like 0-23 or 0-11,24-35", file=sys.stderr); sys.exit(1)
    bad = sorted(cores - set(usable))
    if bad or not cores:
        print(f"lot.sh: {name}={spec} lists cores this machine cannot use: {bad[:6]}{' ...' if len(bad) > 6 else ''} "
              f"(usable here: {runs(usable)}, {len(usable)} cores)", file=sys.stderr); sys.exit(1)
    return sorted(cores)
cores = parse("LOT_CPU_CORES", sys.argv[1]) or usable
stream = parse("STREAM_CPU_CORES", sys.argv[2])
mem = {l.split(":")[0]: int(l.split()[1]) for l in open("/proc/meminfo")}
print(runs(cores), len(cores), mem["MemTotal"] // 1024, mem.get("MemAvailable", mem["MemFree"]) // 1024,
      runs(usable), len(usable), runs(stream) if stream else "")
EOF
)
[[ -n "${NCORES:-}" ]] || die "could not read the CPU cores or memory of this machine (see LOT_CPU_CORES and STREAM_CPU_CORES)"
to_mb() {  # 24g -> 24576, 2048m -> 2048
  local v="${1,,}"
  case "$v" in *g) echo $(( ${v%g} * 1024 ));; *m) echo "${v%m}";; *) die "heap '$1': use a size like 24g or 4096m";; esac
}
LOT_JAVA_HEAP="${LOT_JAVA_HEAP:-$(( MEM_TOTAL_MB * 60 / 100 / 1024 > 2 ? MEM_TOTAL_MB * 60 / 100 / 1024 : 2 ))g}"
VERIFY_JAVA_HEAP="${VERIFY_JAVA_HEAP:-2g}"
DET_JAVA_HEAP="${DET_JAVA_HEAP:-3g}"
DET_WORKERS="${DET_WORKERS:-$(( NCORES > 1 ? NCORES / 2 : 1 ))}"
LOT_NICE="${LOT_NICE:-0}"
LIMIT_PCT="${LOT_MEMORY_LIMIT_PERCENT:-85}"
JVM_OVERHEAD_MB=512          # per Java process beyond its heap: metaspace, thread stacks, JNI/libjpeg buffers
DET_PY_MB=1536               # per detection worker: Python feature extraction of one full-size image (estimate)
if [[ -z "${VERIFY_WORKERS:-}" ]]; then
  per=$(( $(to_mb "$VERIFY_JAVA_HEAP") + JVM_OVERHEAD_MB ))
  VERIFY_WORKERS=$(( MEM_AVAIL_MB * LIMIT_PCT / 100 / per ))
  (( VERIFY_WORKERS > NCORES / 2 )) && VERIFY_WORKERS=$(( NCORES / 2 ))
  (( VERIFY_WORKERS < 1 )) && VERIFY_WORKERS=1
fi
share() { local n=$(( NCORES / $1 )); (( n < 1 )) && n=1; echo "$n"; }   # cores per process
JVM_STABLE="-XX:+UseG1GC -XX:+ExitOnOutOfMemoryError"
EMBED_JAVA_OPTS="-Djava.awt.headless=true -Xmx$LOT_JAVA_HEAP $JVM_STABLE -XX:ActiveProcessorCount=$NCORES ${LOT_JAVA_OPTS_EXTRA:-}"
VERIFY_JAVA_OPTS="-Djava.awt.headless=true -Xmx$VERIFY_JAVA_HEAP -XX:+UseSerialGC -XX:+ExitOnOutOfMemoryError -XX:ActiveProcessorCount=$(share "$VERIFY_WORKERS")"
DET_JAVA_OPTS="-Djava.awt.headless=true -Xmx$DET_JAVA_HEAP $JVM_STABLE -XX:ActiveProcessorCount=$(share "$DET_WORKERS")"
EMBED_MB=$(( $(to_mb "$LOT_JAVA_HEAP") + JVM_OVERHEAD_MB ))
VERIFY_MB=$(( VERIFY_WORKERS * ($(to_mb "$VERIFY_JAVA_HEAP") + JVM_OVERHEAD_MB) ))
DET_MB=$(( DET_WORKERS * ($(to_mb "$DET_JAVA_HEAP") + JVM_OVERHEAD_MB + DET_PY_MB) ))
PER_SET="${PER_SET:-false}"
STREAM="${STREAM:-false}"
[[ "$PER_SET" == true ]] && STREAM=true
STREAM_VERIFY_WORKERS="${STREAM_VERIFY_WORKERS:-8}"
STREAM_JAVA_OPTS="-Djava.awt.headless=true -Xmx$VERIFY_JAVA_HEAP -XX:+UseSerialGC -XX:+ExitOnOutOfMemoryError -XX:ActiveProcessorCount=1"
STREAM_MB=$(( STREAM_VERIFY_WORKERS * ($(to_mb "$VERIFY_JAVA_HEAP") + JVM_OVERHEAD_MB) ))
[[ "$PER_SET" == true ]] && STREAM_MB=$(( STREAM_MB + STREAM_VERIFY_WORKERS * 1024 ))   # + Python features
CLASSIFY_MB=$(( 4096 + ${DET_CLASSIFY_WORKERS:-$DET_WORKERS} * 2048 ))
gb() { awk -v m="$1" 'BEGIN { printf "%.1f GB", m / 1024 }'; }
memory_guard() {  # stage planned_mb
  local allowed=$(( MEM_AVAIL_MB * LIMIT_PCT / 100 ))
  if (( $2 > allowed )); then
    [[ "${FORCE:-false}" == true ]] && { echo "warning: $1 plans $(gb "$2"), above $(gb "$allowed") (FORCE=true)"; return; }
    die "$1 plans $(gb "$2") of memory, but only $(gb "$allowed") is allowed ($LIMIT_PCT % of the $(gb "$MEM_AVAIL_MB") available now). Lower the heap or workers in $SETTINGS, stop other jobs, or start anyway with FORCE=true."
  fi
}
run_limited() { nice -n "$LOT_NICE" taskset -c "$CORES_LIST" "$@"; }

need_lot() {
  [[ "$LOT" =~ ^[1-9][0-9]*$ ]] || die "give the lot number, e.g. scripts/lot.sh $CMD 1"
  NAME="message_lot_$LOT"
  LOT_DIR="$WORK/$NAME"
  if [[ -n "${LOG_DIR:-}" ]]; then LOT_LOGS="$LOG_DIR/$NAME"; else LOT_LOGS="$LOT_DIR/logs"; fi
}
need_setup() { need_lot; [[ -f "$LOT_DIR/lot.info" ]] || die "$NAME is not set up: scripts/lot.sh setup $LOT"; }
need_keys() {
  [[ -f "$KEYS_FILE" ]] || die "keys file $KEYS_FILE missing: scripts/lot.sh prepare"
  source "$KEYS_FILE"
  local k; for k in RAP_ENC_KEY RAP_XOR_KEY RAP_STC_KEY; do [[ -n "${!k:-}" ]] || die "$k missing in $KEYS_FILE"; done
  export RAP_ENC_KEY RAP_XOR_KEY RAP_STC_KEY
}
# py_ok: the detection environment exists and its packages load (a package built for a newer CPU
# stops with "Illegal instruction"; a half-finished install misses modules)
py_ok() { [[ -x "$PY" ]] && "$PY" -c "import numpy, scipy, pandas, sklearn, jpeglib, conseal, sealwatch" >/dev/null 2>&1; }
need_python() {
  [[ -x "$PY" ]] || die "Python environment $RAPDET_VENV missing: scripts/lot.sh prepare"
  py_ok || die "the Python environment $RAPDET_VENV cannot load its detection packages. Run scripts/lot.sh prepare; if that does not help, see which import fails: $PY -c 'import numpy, scipy, pandas, sklearn, jpeglib, conseal, sealwatch'"
}
batch_env() {
  export CONTROL_DIR="$LOT_LOGS/embedding"
  export INPUT_DIR="$PNG_DIR" MSG_DIR="$LOT_DIR/messages" OUTPUT_DIR="$LOT_DIR/stego"
  export RAP_REPORT_DIR="$LOT_DIR/records" GEOMETRIES="$(sed -n 's/^geometries=//p' "$LOT_DIR/lot.info")"
  export CPU_AFFINITY="$CORES_LIST" CPU_SLOTS="$NCORES" CARRIER_PARALLELISM="$NCORES"
  export JAVA_OPTS="$EMBED_JAVA_OPTS"
  # Each lot has its own preparation folder: Java processes that share one can fail when another exits.
  export RAP_PREPARED_CACHE_DIR="$LOT_DIR/cache/prepared"
  export RAP_BALANCE_PROFILE=B
  unset RAP_ALLOW_CUSTOM_QF_RANGE RAP_STUDY_ALLOW_FIXED_QF
}
pid_alive() { [[ -f "$1" ]] && kill -0 "$(<"$1")" 2>/dev/null; }
# Read the whole status output (a reader that stops early, like grep -q, makes it fail on a closed pipe).
batch_status() { local st; st="$(scripts/background.sh status 2>/dev/null)" || true; printf '%s\n' "$st"; }
batch_running() { [[ "$(batch_status)" == RUNNING* ]]; }
write_study() {  # (re)create the lot's detection settings from the template; written atomically
  local dgeo="${DET_GEOMETRIES:-444,422,420,440,411,441,410}"
  python3 - "$LOT_DIR/study.json" <<EOF
import json, os, sys
p = sys.argv[1]
c = json.load(open("$ROOT/detection/config.example.json"))
c.update(repo="$ROOT", images="$PNG_DIR", messages="$LOT_DIR/messages", work="$LOT_DIR/detection",
         geometries="$dgeo".split(","), qfs=[int(q) for q in "${DET_QFS:-}".split(",") if q.strip()],
         min_images=int("${DET_MIN_IMAGES:-20}"), splits=int("${DET_SPLITS:-10}"))
with open(p + ".tmp", "w") as fh:
    json.dump(c, fh, indent=2)
os.replace(p + ".tmp", p)
EOF
}

study_resources() {  # refresh the resource keys of the lot's detection settings
  # A run stopped while the file was being rewritten (before this was atomic) could leave it empty.
  if ! python3 -c 'import json, sys; json.load(open(sys.argv[1]))' "$LOT_DIR/study.json" 2>/dev/null; then
    echo "$NAME: detection settings (study.json) missing or damaged - written again from the template"
    write_study
  fi
  python3 - "$LOT_DIR/study.json" "$DET_WORKERS" "$DET_JAVA_OPTS" <<'EOF'
import json, os, sys
p, workers, opts = sys.argv[1], int(sys.argv[2]), sys.argv[3]
with open(p) as fh:
    c = json.load(fh)
c.update(workers=workers, java_opts=opts)
with open(p + ".tmp", "w") as fh:
    json.dump(c, fh, indent=2)
os.replace(p + ".tmp", p)
EOF
}

# ---- helpers of the single-call run ------------------------------------------------------------
expand_lots() {  # "1" "1,3" "1-3" -> one lot number per line
  local part a b n
  for part in ${1//,/ }; do
    if [[ "$part" =~ ^([1-9][0-9]*)-([1-9][0-9]*)$ ]]; then
      a=${BASH_REMATCH[1]}; b=${BASH_REMATCH[2]}; (( a <= b )) || die "lot range $part runs backwards"
      for (( n = a; n <= b; n++ )); do echo "$n"; done
    elif [[ "$part" =~ ^[1-9][0-9]*$ ]]; then echo "$part"
    else die "lots '$1': use 1, 1,2,3 or 1-3"; fi
  done
}
conditions_done() {  # distinct conditions with a terminal record in the lot's audit
  [[ -f "$LOT_DIR/records/audit_final_qf.csv" ]] || { echo 0; return; }
  python3 - "$LOT_DIR/records/audit_final_qf.csv" <<'EOF'
import csv, sys
csv.field_size_limit(sys.maxsize)
print(len({(r["image_id_text"], r["message_id_text"], r["sampling_geometry"])
           for r in csv.DictReader(open(sys.argv[1], newline="", encoding="utf-8"))}))
EOF
}
stamp() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*"; }
record() { echo "$(date '+%Y-%m-%d %H:%M:%S')  $1  $2" >> "$LOT_DIR/run_summary.txt"; }
stream_pass() {  # one incremental extraction check of new outputs; "final" adds the totals
  local final=() rc=0
  if [[ "${1:-}" == final ]]; then final=(--final); shift; fi   # further arguments go to the checker
  [[ -f "$LOT_DIR/records/audit_final_qf.csv" ]] || return 0
  [[ -n "${RAP_ENC_KEY:-}" && -n "${RAP_XOR_KEY:-}" && -n "${RAP_STC_KEY:-}" ]] || need_keys
  local py=python3 perset=()
  if [[ "$PER_SET" == true ]]; then need_python; py="$PY"; perset=(--per-set "$LOT_DIR/perset/features"); fi
  # the checkers may have cores of their own (STREAM_CPU_CORES), so they do not slow the embedding
  JAVA_OPTS="$STREAM_JAVA_OPTS" PYTHONPATH="$ROOT/detection" nice -n "$LOT_NICE" \
    taskset -c "${STREAM_LIST:-$CORES_LIST}" "$py" tools/verify_extraction.py \
    --follow --delete-passed --audit "$LOT_DIR/records/audit_final_qf.csv" --out "$LOT_DIR/verification" \
    --png-dir "$PNG_DIR" --workers "$STREAM_VERIFY_WORKERS" --control-every "${CONTROL_EVERY:-1000}" \
    --label "$NAME" "${perset[@]}" "${final[@]}" "$@" || rc=$?
  return $rc
}
pending_input() {  # PNG folder for the batch: PNG_DIR, or links to the images not yet finished
  python3 - "$LOT_DIR" "$PNG_DIR" <<'EOF'
import csv, shutil, sys
from collections import defaultdict
from pathlib import Path
lot, png = Path(sys.argv[1]), Path(sys.argv[2])
info = dict(l.split("=", 1) for l in (lot / "lot.info").read_text().splitlines() if "=" in l)
per_image = int(info["conditions"]) // int(info["png_count"])
done = defaultdict(set)
audit = lot / "records" / "audit_final_qf.csv"
if audit.exists():
    csv.field_size_limit(sys.maxsize)
    for r in csv.DictReader(open(audit, newline="", encoding="utf-8")):
        done[r["image_id_text"]].add((r["message_id_text"], r["sampling_geometry"]))
pngs = sorted(p for p in png.iterdir() if p.suffix.lower() == ".png")
pending = [p for p in pngs if len(done.get(p.stem, ())) < per_image]
# Half-finished images are embedded again in full. The batch refuses to overwrite a .verified file,
# so move the old ones of those images aside (their audit records and checks stay).
partial = {p.stem for p in pending if done.get(p.stem)}
if partial:
    import datetime
    aside = lot / "stego_superseded" / datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    moved = 0
    for r in csv.DictReader(open(audit, newline="", encoding="utf-8")):
        if r["image_id_text"] in partial and r.get("output_path"):
            for f in (Path(r["output_path"] + ".verified"), Path(r["output_path"])):
                if f.exists():
                    aside.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(f), aside / f.name)
                    moved += 1
    print(f"{len(partial)} half-finished image(s) will be embedded again; {moved} old file(s) moved to {aside}",
          file=sys.stderr)
if len(pending) == len(pngs):
    print(png, len(pending))
else:
    d = lot / "input_pending"
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir()
    for p in pending:
        (d / p.name).symlink_to(p.resolve())
    print(d, len(pending))
EOF
}
run_embed_stage() {
  export CONTROL_DIR="$LOT_LOGS/embedding"
  local total done_n resume log
  total=$(sed -n 's/^conditions=//p' "$LOT_DIR/lot.info")
  done_n=$(conditions_done)
  if (( done_n >= total )); then echo "embedding complete ($done_n of $total conditions), skipped"; return 0; fi
  if batch_running; then
    echo "the embedding batch of $NAME is already running; waiting for it"
  else
    resume=false
    [[ "$STREAM" != true && -n "$(find "$LOT_DIR/stego" -maxdepth 1 -name '*_stego.jpg' -print -quit)" ]] && resume=true
    RESUME=$resume "$SELF" embed "$LOT" || return $?
  fi
  if [[ "$STREAM" == true ]]; then
    local fails=0
    while batch_running; do
      if stream_pass; then fails=0; else
        fails=$(( fails + 1 ))
        (( fails % 10 == 3 )) && stamp "WARNING lot $LOT: the stream check failed $fails times in a row - new outputs are NOT checked or deleted (see the lines above)"
      fi
      sleep "${POLL_SECONDS:-60}"
    done
  else
    while batch_running; do sleep "${POLL_SECONDS:-60}"; done
  fi
  log="$(batch_status | sed -n 's/^log=//p')"
  [[ -n "$log" ]] && grep 'Final status' "$log" | tail -1 | sed 's/.*Final status/Final status/'  || true
  done_n=$(conditions_done)
  if [[ "$STREAM" == true ]]; then stream_pass final || true; fi
  (( done_n >= total )) || { echo "embedding stopped after $done_n of $total conditions (log: $log)"; return 1; }
  echo "embedding finished: $done_n of $total conditions"
}
run_one_lot() {  # all stages of one lot; returns 1 if the lot cannot go on
  LOT="$1"; need_lot
  local s rc
  for s in ${RUN_STAGES//,/ }; do
    stamp "lot $LOT: $s started"
    rc=0
    case "$s" in
      setup)   "$SELF" setup "$LOT" || rc=$? ;;
      embed)   run_embed_stage || rc=$? ;;
      verify)
        if [[ -f "$LOT_DIR/CLEANED.txt" ]]; then echo "stego JPEGs already deleted by cleanup; the earlier check is kept"
        elif [[ "$STREAM" == true ]]; then echo "stream mode: every output was checked during embedding"
          stream_pass final || rc=$?
        else "$SELF" verify "$LOT" || rc=$?; fi ;;
      numbers) "$SELF" numbers "$LOT" || rc=$? ;;
      detect)
        if [[ -f "$LOT_DIR/detection/results/REPORT_v$VERSION.md" && "${REDO_DETECT:-false}" != true ]]; then
          echo "detection report already there, skipped (REDO_DETECT=true runs it again)"
        else
          "$SELF" _detect "$LOT" || rc=$?
        fi ;;
      classify)
        if [[ -f "$LOT_DIR/perset/results/REPORT_perset_v$VERSION.md" && "${REDO_DETECT:-false}" != true ]]; then
          echo "per-set detection report already there, skipped (REDO_DETECT=true runs it again)"
        else
          "$SELF" classify "$LOT" || rc=$?
        fi ;;
      package) "$SELF" package "$LOT" || rc=$? ;;
      cleanup) "$SELF" cleanup "$LOT" || rc=$? ;;
    esac
    [[ -d "$LOT_DIR" ]] && record "$s" "exit=$rc"
    stamp "lot $LOT: $s finished (exit $rc)"
    if (( rc != 0 )); then
      case "$s" in
        setup|embed) stamp "lot $LOT: cannot continue without $s - fix the cause and run the same command again"
                     return 1 ;;
        verify) (( rc == 1 )) && stamp "lot $LOT: the extraction check found problems - see verification/SUMMARY.md" ;;
        *) stamp "lot $LOT: $s failed; continuing with the next stage" ;;
      esac
    fi
  done
}

case "$CMD" in
run)
  [[ -n "$LOT" ]] || die "give the lots: scripts/lot.sh run 1   (or 1,2,3 or 1-3), then NAME=value settings"
  lots_text="$(expand_lots "$LOT")" || exit 2
  mapfile -t lots <<< "$lots_text"
  [[ -z "${LOT_MSGS:-}" || ${#lots[@]} -eq 1 ]] || die "LOT_MSGS can only be given with one lot"
  stages="${STAGES:-setup,embed,verify,numbers,detect,package}"
  for s in ${stages//,/ }; do
    [[ " setup embed verify numbers classify detect package cleanup " == *" $s "* ]] || die "unknown stage '$s' in STAGES"
  done
  [[ -d "$PNG_DIR" ]] || die "PNG_DIR=$PNG_DIR does not exist (set it in $SETTINGS or as PNG_DIR=...)"
  mkdir -p "$RUN_LOGS"
  pidf="$RUN_LOGS/run.pid"
  pid_alive "$pidf" && die "a run is already going in $WORK (pid $(<"$pidf")): scripts/lot.sh run-status"
  log="$RUN_LOGS/run_v${VERSION}_$(date +%Y%m%d_%H%M%S).log"
  { echo "lots: ${lots[*]}"; echo "stages: $stages"; echo "PNG_DIR=$PNG_DIR"; echo "WORK=$WORK"
    for v in "${!GIVEN[@]}"; do echo "given: $v=${GIVEN[$v]}"; done
    "$SELF" resources; echo; } > "$log" 2>&1
  RUN_STAGES="$stages" setsid nohup "$SELF" _run "$LOT" >> "$log" 2>&1 < /dev/null &
  echo $! > "$pidf"
  echo "$log" > "$RUN_LOGS/run.current"
  printf '%s\n' "${lots[@]}" > "$RUN_LOGS/run.lots"
  echo "run started (pid $!): lots ${lots[*]}; stages $stages"
  echo "log: $log"
  echo "watch: scripts/lot.sh run-status     stop: scripts/lot.sh run-stop     continue later: the same run command"
  ;;

_run)  # the background job started by 'run'
  export RUN_STAGES="${RUN_STAGES:-setup,embed,verify,numbers,detect,package}"
  RUN_LOTS="$LOT"
  stamp "run started on $(hostname): lots $RUN_LOTS, stages $RUN_STAGES"
  if [[ ! -f "$KEYS_FILE" ]] || ! py_ok; then
    stamp "keys file or Python environment missing or incomplete: running prepare"
    "$SELF" prepare
  fi
  if [[ "$PER_SET" == true ]] && ! py_ok; then   # per-set checks need it from the first output on
    stamp "RUN STOPPED: the Python environment $RAPDET_VENV cannot load its detection packages (see above)"
    exit 1
  fi
  lots_text="$(expand_lots "$LOT")" || exit 2
  for L in $lots_text; do
    run_one_lot "$L" || { stamp "RUN STOPPED at lot $L"; exit 1; }
  done
  stamp "RUN FINISHED: lots $RUN_LOTS"
  ;;

run-status)
  pidf="$RUN_LOGS/run.pid"
  if pid_alive "$pidf"; then echo "RUNNING pid=$(<"$pidf")"; else echo STOPPED; fi
  log="$(cat "$RUN_LOGS/run.current" 2>/dev/null || true)"
  [[ -n "$log" && -f "$log" ]] || exit 0
  echo "log=$log"
  echo "-- stages"; grep -E '^\[[0-9-]+ [0-9:]+\] (lot [0-9]+: .* (started|finished)|RUN )' "$log" | tail -n 12 || true
  echo "-- last lines"; grep -v '^\[' "$log" | grep -v '^$' | tail -n "${LINES:-6}" || true
  ;;

run-stop)
  pidf="$RUN_LOGS/run.pid"
  if pid_alive "$pidf"; then
    kill -TERM -- "-$(<"$pidf")" 2>/dev/null || kill -TERM "$(<"$pidf")" || true
    echo "run stopped (pid $(<"$pidf"))"
  else
    echo "no run going"
  fi
  # only the lots of the last 'run'; other lots' batches keep going
  for L in $(cat "$RUN_LOGS/run.lots" 2>/dev/null || true); do
    LOT="$L"; need_lot
    [[ -d "$LOT_DIR" ]] || continue
    if CONTROL_DIR="$LOT_LOGS/embedding" batch_running; then
      CONTROL_DIR="$LOT_LOGS/embedding" scripts/background.sh stop && echo "stopped the embedding batch of $NAME"
    fi
    dp="$LOT_LOGS/detection/detection.pid"
    if pid_alive "$dp"; then kill -TERM -- "-$(<"$dp")" 2>/dev/null || true; echo "stopped the detection of $NAME"; fi
  done
  echo "continue later with the same 'scripts/lot.sh run ...' command"
  ;;

prepare)
  if [[ -f "$KEYS_FILE" ]]; then
    echo "keys: $KEYS_FILE already exists (kept unchanged)"
  else
    mkdir -p "$(dirname "$KEYS_FILE")" && chmod 700 "$(dirname "$KEYS_FILE")"
    ( umask 077; python3 -c 'import secrets
for n in ("RAP_ENC_KEY", "RAP_XOR_KEY", "RAP_STC_KEY"): print(f"export {n}={secrets.token_hex(32)}")' > "$KEYS_FILE" )
    echo "keys: created $KEYS_FILE - back it up; every lot, resume and extraction needs these keys"
  fi
  if [[ ! -x "$PY" ]]; then python3 -m venv "$RAPDET_VENV"; fi
  "$PY" -m pip install -q --upgrade pip
  "$PY" -m pip install -q -r detection/requirements.txt
  echo "python: $RAPDET_VENV ready"
  ;;

resources)
  allowed=$(( MEM_AVAIL_MB * LIMIT_PCT / 100 ))
  echo "machine : $NUSABLE cores usable ($USABLE_LIST), $(gb "$MEM_TOTAL_MB") RAM, $(gb "$MEM_AVAIL_MB") available now"
  (( $(nproc --all) > NUSABLE )) && echo "          (the system lists $(nproc --all) CPUs, but only these $NUSABLE are online; use only these numbers)"
  echo "cores   : $CORES_LIST ($NCORES cores; LOT_CPU_CORES=${LOT_CPU_CORES:-all})   nice: $LOT_NICE"
  echo "limit   : $LIMIT_PCT % of available memory = $(gb "$allowed")"
  echo
  printf '%-11s %-52s %s\n' stage "processes" "planned memory"
  printf '%-11s %-52s %s\n' embedding "1 Java, heap $LOT_JAVA_HEAP, $NCORES cores" "$(gb "$EMBED_MB")"
  printf '%-11s %-52s %s\n' verify "$VERIFY_WORKERS Java, heap $VERIFY_JAVA_HEAP, $(share "$VERIFY_WORKERS") core(s) each" "$(gb "$VERIFY_MB")"
  printf '%-11s %-52s %s\n' detection "$DET_WORKERS workers, Java heap $DET_JAVA_HEAP + Python, $(share "$DET_WORKERS") core(s) each" "$(gb "$DET_MB")"
  [[ "$STREAM" == true ]] && printf '%-11s %-52s %s\n' "+ stream" "$STREAM_VERIFY_WORKERS set checks beside the embedding, heap $VERIFY_JAVA_HEAP$([[ "$PER_SET" == true ]] && echo ' + features')" "$(gb "$STREAM_MB")"
  [[ "$STREAM" == true ]] && echo "            checkers on cores ${STREAM_LIST:-$CORES_LIST (shared with the embedding; STREAM_CPU_CORES gives them their own)}"
  [[ "$PER_SET" == true ]] && printf '%-11s %-52s %s\n' classify "${DET_CLASSIFY_WORKERS:-$DET_WORKERS} detector trainings at a time" "$(gb "$CLASSIFY_MB")"
  echo
  [[ "$STREAM" == true ]] && EMBED_MB=$(( EMBED_MB + STREAM_MB ))
  for s in "embedding $EMBED_MB" "verify $VERIFY_MB" "detection $DET_MB"; do
    set -- $s; (( $2 <= allowed )) && echo "  $1: fits" || echo "  $1: TOO MUCH - lower its heap or workers"
  done
  (( EMBED_MB + DET_MB <= allowed )) && echo "  embedding and detection at the same time: fits" \
    || echo "  embedding and detection at the same time: does not fit - run them one after the other"
  echo
  echo "embedding JAVA_OPTS: $EMBED_JAVA_OPTS"
  echo "verify    JAVA_OPTS: $VERIFY_JAVA_OPTS"
  echo "detection JAVA_OPTS: $DET_JAVA_OPTS"
  ;;

setup)
  need_lot
  if [[ -n "${LOT_MSGS:-}" ]]; then
    read -r -a ids <<< "$LOT_MSGS"
  else
    mapfile -t all < <(find "$MSG_SOURCE" -maxdepth 1 -name '*.msg' -printf '%f\n' | sed 's/\.msg$//' | sort)
    first=$(( (LOT - 1) * LOT_SIZE ))
    (( first < ${#all[@]} )) || die "lot $LOT needs messages from number $((first + 1)), but $MSG_SOURCE has ${#all[@]}"
    ids=("${all[@]:first:LOT_SIZE}")
  fi
  for id in "${ids[@]}"; do [[ -f "$MSG_SOURCE/$id.msg" ]] || die "message $MSG_SOURCE/$id.msg not found"; done
  created="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  if [[ -f "$LOT_DIR/lot.info" ]]; then
    old="$(sed -n 's/^messages=//p' "$LOT_DIR/lot.info")"
    [[ "$old" == "${ids[*]}" ]] || die "$NAME already exists with messages $old; use another lot number"
    oldgeo="$(sed -n 's/^geometries=//p' "$LOT_DIR/lot.info")"
    [[ "$oldgeo" == "$LOT_GEOMETRIES" ]] || die "$NAME already exists with geometries $oldgeo"
    created="$(sed -n 's/^created_utc=//p' "$LOT_DIR/lot.info")"
  fi
  npng=$(find "$PNG_DIR" -maxdepth 1 -name '*.png' | wc -l)
  (( npng > 0 )) || die "no .png files directly in PNG_DIR=$PNG_DIR"
  if [[ "$LOT_GEOMETRIES" == ALL_GEOMETRY ]]; then ngeo=7; else ngeo=$(tr ',' '\n' <<< "$LOT_GEOMETRIES" | grep -c .); fi
  mkdir -p "$LOT_DIR"/{messages,stego,records,verification} "$LOT_LOGS"
  for id in "${ids[@]}"; do cp -p "$MSG_SOURCE/$id.msg" "$LOT_DIR/messages/"; done
  python3 - "$LOT_DIR/messages" "$ROOT/dataset/messages/expected_messages.csv" <<'EOF'
import csv, hashlib, sys
from pathlib import Path
d, exp = Path(sys.argv[1]), Path(sys.argv[2])
hist = {r["message_id_text"]: r for r in csv.DictReader(open(exp, encoding="utf-8"))} if exp.is_file() else {}
rows = []
for p in sorted(d.glob("*.msg")):
    b = p.read_bytes(); h = hashlib.sha256(b).hexdigest(); e = hist.get(p.stem, {})
    same = "yes" if e.get("message_sha256") == h else ("no" if e else "not listed")
    rows.append(dict(message_id=p.stem, bytes=len(b), sha256=h, thesis_sha256=e.get("message_sha256", ""),
                     same_as_thesis_message=same))
    if same == "no":
        print(f"WARNING {p.name}: {len(b)} bytes, differs from the thesis message "
              f"({e.get('raw_bytes')} bytes); its results are not comparable with the thesis")
w = csv.DictWriter(open(d.parent / "lot_messages.csv", "w", newline="", encoding="utf-8"), fieldnames=list(rows[0]))
w.writeheader(); w.writerows(rows)
EOF
  cat > "$LOT_DIR/lot.info" <<EOF
lot=$LOT
name=$NAME
application_version=$VERSION
source_commit=$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo unknown)
created_utc=$created
messages=${ids[*]}
png_dir=$PNG_DIR
png_count=$npng
geometries=$LOT_GEOMETRIES
conditions=$(( npng * ${#ids[@]} * ngeo ))
EOF
  write_study
  study_resources
  echo "$NAME ready in $LOT_DIR"
  sed -n 's/^\(messages\|png_count\|geometries\|conditions\)=/  \1: /p' "$LOT_DIR/lot.info"
  ;;

embed)
  need_setup; need_keys; batch_env
  [[ -f "$LOT_DIR/CLEANED.txt" ]] && die "$NAME: its stego JPEGs were deleted by cleanup ($(head -1 "$LOT_DIR/CLEANED.txt")); embedding it again would make new outputs - set up a new lot number instead"
  if [[ "$STREAM" == true ]]; then
    # check (and delete) what an earlier batch left, set aside unrecorded outputs, feed only unfinished images
    stream_pass final >/dev/null || true
    if [[ -n "$(find "$OUTPUT_DIR" -maxdepth 1 -name '*_stego.jpg' -print -quit)" ]]; then
      orphan="$LOT_DIR/stego_unrecorded/$(date +%Y%m%d_%H%M%S)"; mkdir -p "$orphan"
      find "$OUTPUT_DIR" -maxdepth 1 -name '*_stego.jpg' -exec mv -t "$orphan" {} +
      echo "outputs without an audit record (interrupted batch) moved to $orphan"
    fi
    read -r INPUT_DIR npending < <(pending_input)
    export INPUT_DIR RESUME=false
    (( npending > 0 )) || { echo "$NAME: every image is finished"; exit 0; }
    echo "$NAME: stream mode, $npending images to embed; each output is checked and then deleted"
    memory_guard "embedding + stream check" "$(( EMBED_MB + STREAM_MB ))"
  elif [[ "${RESUME:-false}" != true ]] && [[ -n "$(find "$OUTPUT_DIR" -maxdepth 1 -name '*_stego.jpg' -print -quit)" ]]; then
    die "$NAME already has stego outputs; continue it with: RESUME=true scripts/lot.sh embed $LOT"
  fi
  [[ "$STREAM" == true ]] || memory_guard "embedding" "$EMBED_MB"
  mkdir -p "$RAP_PREPARED_CACHE_DIR"
  export RESUME="${RESUME:-false}"
  [[ "$STREAM" == true ]] && export RESUME=false
  export MANIFEST="$RAP_REPORT_DIR/batch_manifests/batch_v${VERSION}_${NAME}_$(date +%Y%m%d_%H%M%S).csv"
  echo "$NAME: embedding $(sed -n 's/^conditions=//p' "$LOT_DIR/lot.info") conditions (resume=$RESUME)"
  echo "  cores $CORES_LIST ($NCORES), heap $LOT_JAVA_HEAP, nice $LOT_NICE"
  nice -n "$LOT_NICE" scripts/background.sh start
  ;;

embed-status|embed-tail|embed-stop)
  need_setup; export CONTROL_DIR="$LOT_LOGS/embedding"
  scripts/background.sh "${CMD#embed-}"
  ;;

verify)
  need_setup; need_keys
  [[ -f "$LOT_DIR/CLEANED.txt" ]] && die "$NAME: its stego JPEGs were deleted by cleanup; verification/SUMMARY.md keeps the earlier check"
  if [[ "$STREAM" == true ]]; then   # follow the batch until it stops, then a last pass
    export CONTROL_DIR="$LOT_LOGS/embedding"
    while batch_running; do stream_pass || true; sleep "${POLL_SECONDS:-60}"; done
    stream_pass final; exit $?
  fi
  export CONTROL_DIR="$LOT_LOGS/embedding"
  if batch_running; then
    echo "note: the embedding batch of $NAME is still running; checking the outputs written so far"
  fi
  [[ -f "$LOT_DIR/records/audit_final_qf.csv" ]] || die "no audit yet: run scripts/lot.sh embed $LOT first"
  memory_guard "verify" "$VERIFY_MB"
  echo "  cores $CORES_LIST, $VERIFY_WORKERS extractions at a time, heap $VERIFY_JAVA_HEAP each"
  JAVA_OPTS="$VERIFY_JAVA_OPTS" run_limited python3 tools/verify_extraction.py \
    --audit "$LOT_DIR/records/audit_final_qf.csv" --out "$LOT_DIR/verification" \
    --sample "${VERIFY_SAMPLE:-200}" --workers "$VERIFY_WORKERS" \
    --wrong-key-controls "${WRONG_KEY_CONTROLS:-21}" --label "$NAME"
  ;;

numbers)
  need_setup; need_python
  [[ -f "$LOT_DIR/records/audit_final_qf.csv" ]] || die "no audit yet: run scripts/lot.sh embed $LOT first"
  "$PY" tools/paper_numbers.py --audit "$LOT_DIR/records/audit_final_qf.csv" --dedupe latest \
    --out "$LOT_DIR/paper_numbers"
  read -r -a ids <<< "$(sed -n 's/^messages=//p' "$LOT_DIR/lot.info")"
  if [[ -f "$HIST_AUDIT" ]] && head -c 40 "$HIST_AUDIT" | grep -q git-lfs; then
    echo "fetching the thesis audit (Git LFS, 1.89 GB) ..."
    git lfs pull --include dataset/runtime-log-data/01_SELECTED_AUDIT.csv || true
  fi
  if [[ -f "$HIST_AUDIT" ]] && ! head -c 40 "$HIST_AUDIT" | grep -q git-lfs; then
    excl=()
    for m in $(seq -f %03g 1 15); do [[ " ${ids[*]} " == *" $m "* ]] || excl+=(--exclude-message "$m"); done
    "$PY" tools/paper_numbers.py --audit "$HIST_AUDIT" "${excl[@]}" --out "$LOT_DIR/paper_numbers_thesis_same_messages"
    echo "compare: $LOT_DIR/paper_numbers/SUMMARY.md  with  $LOT_DIR/paper_numbers_thesis_same_messages/SUMMARY.md"
    [[ "$(sed -n 's/^geometries=//p' "$LOT_DIR/lot.info")" == ALL_GEOMETRY ]] || \
      echo "note: this lot ran only some geometries; the thesis tables cover all seven - compare per geometry"
    if grep -q ',no$' "$LOT_DIR/lot_messages.csv"; then
      echo "note: $(grep ',no$' "$LOT_DIR/lot_messages.csv" | cut -d, -f1 | tr '\n' ' ')differ(s) from the thesis messages; compare those rows with care"
    fi
  else
    echo "thesis audit not available (git lfs pull failed); skipped the thesis comparison"
  fi
  ;;

detect-pilot)
  need_setup; need_python; study_resources
  memory_guard "detection" "$DET_MB"
  PYTHONPATH="$ROOT/detection" "$PY" detection/tests/test_classify_synthetic.py
  PYTHONPATH="$ROOT/detection" run_limited "$PY" -m rapdet.pipeline --config "$LOT_DIR/study.json" --limit "${DET_PILOT:-20}"
  PYTHONPATH="$ROOT/detection" "$PY" - "$LOT_DIR/study.json" <<'EOF'
import sys
from rapdet.common import load_config, tagged, work_paths
from rapdet.classify import feasibility, load_index
cfg = load_config(sys.argv[1])
f = feasibility(load_index(cfg))
out = work_paths(cfg)["results"] / tagged("feasibility.csv")
out.parent.mkdir(parents=True, exist_ok=True)
f.to_csv(out, index=False)
print(f[["setting", "method", "images", "ok", "infeasible", "errors", "no_cover", "seconds_mean"]].to_string(index=False))
print(f"\nwritten: {out}\nEvery baseline should be ok for every image; RAP-UNIWARD 'infeasible' counts are results.")
EOF
  echo "pilot done; the full run (scripts/lot.sh detect $LOT) continues from these images"
  ;;

detect)
  need_setup; need_python; study_resources
  mkdir -p "$LOT_LOGS/detection"
  pidf="$LOT_LOGS/detection/detection.pid"
  pid_alive "$pidf" && die "detection of $NAME is already running (pid $(<"$pidf"))"
  memory_guard "detection" "$DET_MB"
  log="$LOT_LOGS/detection/detection_v${VERSION}_$(date +%Y%m%d_%H%M%S).log"
  setsid nohup "$SELF" _detect "$LOT" > "$log" 2>&1 < /dev/null &
  echo $! > "$pidf"
  echo "$NAME: detection started (pid $!; cores $CORES_LIST, $DET_WORKERS workers, Java heap $DET_JAVA_HEAP each)"
  echo "log: $log"
  echo "after an interruption run the same command again: finished images are kept"
  ;;

classify)  # per-set mode: detectors per geometry from every set's features
  need_setup; need_python
  [[ -f "$LOT_DIR/verification/extraction_check.csv" ]] || die "no per-set records yet: run the embedding with PER_SET=true"
  memory_guard "classify" "$CLASSIFY_MB"
  PYTHONPATH="$ROOT/detection" run_limited "$PY" -m rapdet.perset classify --lot "$LOT_DIR" \
    --splits "${DET_SPLITS:-10}" --workers "${DET_CLASSIFY_WORKERS:-$DET_WORKERS}" --min-images "${DET_MIN_IMAGES:-20}"
  ;;

_detect)  # detection pipeline, classifiers and report in the foreground (used by 'detect' and 'run')
  need_setup; need_python; study_resources
  memory_guard "detection" "$DET_MB"
  cfg="$LOT_DIR/study.json"
  export PYTHONPATH="$ROOT/detection"
  echo "$NAME: detection on cores $CORES_LIST, $DET_WORKERS workers, Java heap $DET_JAVA_HEAP each"
  run_limited "$PY" -m rapdet.pipeline --config "$cfg"
  run_limited "$PY" -m rapdet.classify --config "$cfg" --workers "${DET_CLASSIFY_WORKERS:-$DET_WORKERS}"
  run_limited "$PY" -m rapdet.report --config "$cfg"
  echo "DETECTION FINISHED"
  ;;

detect-status|detect-stop)
  need_setup
  pidf="$LOT_LOGS/detection/detection.pid"
  if [[ "$CMD" == detect-stop ]]; then
    if pid_alive "$pidf"; then
      kill -TERM -- "-$(<"$pidf")" 2>/dev/null || kill -TERM "$(<"$pidf")"
      echo "stopped pid $(<"$pidf")"
    else
      echo STOPPED
    fi
  else
    if pid_alive "$pidf"; then echo "RUNNING pid=$(<"$pidf")"; else echo STOPPED; fi
    log="$(ls -t "$LOT_LOGS"/detection/detection_*.log 2>/dev/null | head -1 || true)"
    [[ -n "$log" ]] && { echo "log=$log"; tail -n 5 "$log"; }
  fi
  ;;

package)
  need_setup
  mkdir -p "$WORK/packages"
  zipf="$WORK/packages/RAP-UNIWARD-${VERSION}_${NAME}.zip"
  python3 - "$LOT_DIR" "$zipf" "${PACKAGE_STEGO:-false}" "$VERSION" "$LOT_LOGS" <<'EOF'
import datetime, hashlib, sys, zipfile
from pathlib import Path
lot, zipf, stego, version = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3] == "true", sys.argv[4]
logs = Path(sys.argv[5])
skip_dirs = {"tmp", "features", "jpegs"}           # detection scratch: large and rebuilt on demand
files = []
for p in sorted(lot.rglob("*")):
    rel = p.relative_to(lot)
    if not p.is_file() or p.name.endswith(".lock") or p.name in ("state.json", "detection.pid"):
        continue
    if rel.parts[0] in ("cache", "input_pending", "stego_unrecorded", "stego_superseded"):   # scratch
        continue
    if rel.parts[0] == "detection" and len(rel.parts) > 1 and rel.parts[1] in skip_dirs:
        continue
    if rel.parts[:2] == ("perset", "features"):      # per-set features: large; rebuilt only by a new run
        continue
    if rel.parts[0] == "stego" and p.name.endswith(".jpg") and not stego:
        continue
    files.append((p, rel))
if logs.is_dir() and lot not in logs.parents:     # LOG_DIR outside the lot folder: add as logs/
    for p in sorted(logs.rglob("*")):
        if p.is_file() and not p.name.endswith((".lock", ".pid")) and p.name != "state.json":
            files.append((p, Path("logs") / p.relative_to(logs)))
sums = []
for p, rel in files:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""): h.update(b)
    sums.append(f"{h.hexdigest()}  {lot.name}/{rel.as_posix()}")
summaries = ["paper_numbers/SUMMARY.md", "paper_numbers_thesis_same_messages/SUMMARY.md",
             "verification/SUMMARY.md", f"perset/results/REPORT_perset_v{version}.md",
             f"detection/results/REPORT_v{version}.md"]
readme = [f"{lot.name} - RAP-UNIWARD {version} results package",
          f"made {datetime.datetime.now(datetime.timezone.utc):%Y-%m-%d %H:%M} UTC", "",
          (lot / "lot.info").read_text(), "Contents:",
          "  messages/, lot_messages.csv          the lot's messages and SHA-256 (thesis match per message)",
          "  records/                             embedding audit (audit_final_qf.csv) and batch manifests",
          "  stego/                               .verified sidecars" + (" and stego JPEGs" if stego else
                                                  " (stego JPEGs left out; PACKAGE_STEGO=true adds them)"),
          "  verification/                        independent extraction check and wrong-key controls",
          "  paper_numbers/                       paper tables of this lot",
          "  paper_numbers_thesis_same_messages/  thesis numbers for the same messages",
          "  detection/results, detection/manifest  steganalysis results (scratch features and JPEGs left out)",
          "  logs/, study.json                    embedding and detection logs, detection settings",
          "  SHA256SUMS                           hash of every file in this package",
          "  CLEANED.txt, cleanup_deleted.csv     present when cleanup deleted the stego JPEGs (their",
          "                                       SHA-256 stay in the audit and the .verified files)", "",
          "Summaries:"] + [f"  {s}" + ("" if (lot / s).is_file() else "   (not run yet)") for s in summaries] + [
          "", "The keys are not in this package. Keep the keys file safe: extraction needs it."]
with zipfile.ZipFile(zipf, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
    for p, rel in files:
        z.write(p, f"{lot.name}/{rel.as_posix()}")
    z.writestr(f"{lot.name}/README.txt", "\n".join(readme) + "\n")
    z.writestr(f"{lot.name}/SHA256SUMS", "\n".join(sums) + "\n")
print(f"{zipf}  ({len(files) + 2} files, {zipf.stat().st_size / 1e6:.1f} MB)")
EOF
  ;;

cleanup)
  need_setup
  # 1. everything before must have succeeded
  problems=()
  total=$(sed -n 's/^conditions=//p' "$LOT_DIR/lot.info"); done_n=$(conditions_done)
  (( done_n >= total )) || problems+=("embedding has $done_n of $total conditions")
  CONTROL_DIR="$LOT_LOGS/embedding" batch_running && problems+=("the embedding batch is still running")
  vs="$LOT_DIR/verification/SUMMARY.md"
  if [[ -f "$LOT_DIR/CLEANED.txt" ]]; then
    :
  elif [[ ! -f "$vs" ]]; then problems+=("no extraction check (scripts/lot.sh verify $LOT)")
  elif [[ "$LOT_DIR/records/audit_final_qf.csv" -nt "$vs" ]]; then problems+=("the extraction check is older than the last embedding")
  elif ! python3 - "$LOT_DIR/verification" <<'EOF'
import csv, sys
from pathlib import Path
d = Path(sys.argv[1])
csv.field_size_limit(sys.maxsize)
latest = {}   # the latest check of each set counts (a set re-checked after a failure may have passed)
for r in csv.DictReader(open(d / "extraction_check.csv", newline="")):
    k = (r["image"], r["message"], r["geometry"])
    if k not in latest or r.get("completed_utc", "") >= latest[k].get("completed_utc", ""):
        latest[k] = r
bad = [r for r in latest.values() if r["result"] != "PASS"]
if (d / "wrong_key_control.csv").is_file():
    bad += [r for r in csv.DictReader(open(d / "wrong_key_control.csv")) if not r["result"].startswith("REJECTED")]
sys.exit(1 if bad else 0)
EOF
  then problems+=("the extraction check found failures (verification/SUMMARY.md)"); fi
  [[ -f "$LOT_DIR/paper_numbers/SUMMARY.md" ]] || problems+=("no paper tables (scripts/lot.sh numbers $LOT)")
  if [[ -d "$LOT_DIR/perset" ]]; then
    [[ -f "$LOT_DIR/perset/results/REPORT_perset_v$VERSION.md" ]] || problems+=("no per-set detection report yet (scripts/lot.sh classify $LOT)")
  fi
  if [[ -d "$LOT_DIR/detection" ]]; then
    [[ -f "$LOT_DIR/detection/results/REPORT_v$VERSION.md" ]] || problems+=("detection has no report yet")
    pid_alive "$LOT_LOGS/detection/detection.pid" && problems+=("detection is still running")
  fi
  [[ -f "$WORK/packages/RAP-UNIWARD-${VERSION}_${NAME}.zip" ]] || problems+=("no package yet (scripts/lot.sh package $LOT)")
  if (( ${#problems[@]} )); then
    if [[ "${FORCE_CLEANUP:-false}" == true ]]; then
      printf 'warning (FORCE_CLEANUP=true): %s\n' "${problems[@]}"
    else
      printf '%s: not deleting anything, because:\n' "$NAME"; printf '  - %s\n' "${problems[@]}"
      exit 3
    fi
  fi
  # 2. list (and with DRY_RUN=false delete) the JPEGs and scratch files
  python3 - "$LOT_DIR" "${DRY_RUN:-false}" "${CLEANUP_FEATURES:-false}" <<'EOF' || exit $?
import csv, datetime, os, shutil, sys
from pathlib import Path
lot, dry, features = Path(sys.argv[1]), sys.argv[2] == "true", sys.argv[3] == "true"
targets = [p for p in (lot / "stego").glob("*.jpg")]
subs = ["detection/jpegs", "detection/tmp", "cache", "input_pending"]
if features:   # detection features: only needed to retrain the detectors
    subs += ["detection/features", "perset/features"]
for sub in subs:
    d = lot / sub
    if d.is_dir():
        targets += [p for p in d.rglob("*") if p.is_symlink() or p.is_file()]   # links: only the link goes
size = sum(p.lstat().st_size for p in targets)
print(f"{lot.name}: {len(targets):,} files, {size / 1e9:.2f} GB "
      f"(stego JPEGs: {sum(1 for p in targets if p.parent.name == 'stego'):,}; .verified files, audit and results are kept)")
if dry:
    for p in targets[:5]:
        print("  e.g.", p.relative_to(lot))
    print("DRY_RUN=true: nothing deleted"); sys.exit(0)
if not targets:
    print("nothing left to delete"); sys.exit(0)
new = not (lot / "cleanup_deleted.csv").exists()
with open(lot / "cleanup_deleted.csv", "a", newline="") as fh:
    w = csv.writer(fh)
    if new:
        w.writerow(["path", "bytes", "deleted_utc"])
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for p in targets:
        b = p.lstat().st_size
        p.unlink()
        w.writerow([p.relative_to(lot).as_posix(), b, now])
for sub in subs:
    d = lot / sub
    if d.is_dir():
        shutil.rmtree(d, ignore_errors=True)
with open(lot / "CLEANED.txt", "a") as fh:
    fh.write(f"{now}: deleted {len(targets):,} files ({size / 1e9:.2f} GB) - stego JPEGs and scratch files. "
             "Their SHA-256 values stay in records/audit_final_qf.csv and stego/*.verified; "
             "the list is cleanup_deleted.csv.\n")
print(f"deleted {len(targets):,} files, freed {size / 1e9:.2f} GB")
EOF
  [[ "${DRY_RUN:-false}" == true ]] || "$SELF" package "$LOT"
  ;;

status)
  need_setup
  echo "== $NAME  ($LOT_DIR)"
  sed -n 's/^\(messages\|png_count\|geometries\|conditions\|created_utc\)=/  \1: /p' "$LOT_DIR/lot.info"
  export CONTROL_DIR="$LOT_LOGS/embedding"
  echo "  embedding: $(batch_status | head -1)"
  if [[ -f "$LOT_DIR/records/audit_final_qf.csv" ]]; then
    python3 - "$LOT_DIR/records/audit_final_qf.csv" <<'EOF'
import csv, sys
from collections import Counter
csv.field_size_limit(sys.maxsize)
last = {}
for r in csv.DictReader(open(sys.argv[1], newline="", encoding="utf-8")):
    last[(r["image_id_text"], r["message_id_text"], r["sampling_geometry"])] = r["status"]
c = Counter(last.values())
print("  conditions done: %d (%s)" % (len(last), ", ".join(f"{k} {v}" for k, v in sorted(c.items()))))
EOF
  fi
  pidf="$LOT_LOGS/detection/detection.pid"
  pid_alive "$pidf" && echo "  detection: RUNNING (pid $(<"$pidf"))" || echo "  detection: not running"
  for s in verification/SUMMARY.md paper_numbers/SUMMARY.md perset/results/REPORT_perset_v$VERSION.md detection/results/REPORT_v$VERSION.md; do
    [[ -f "$LOT_DIR/$s" ]] && echo "  done: $s" || echo "  not yet: $s"
  done
  zipf="$WORK/packages/RAP-UNIWARD-${VERSION}_${NAME}.zip"
  [[ -f "$zipf" ]] && echo "  package: $zipf" || true
  [[ -f "$LOT_DIR/CLEANED.txt" ]] && echo "  stego JPEGs deleted: $(tail -1 "$LOT_DIR/CLEANED.txt" | cut -d: -f1-3)" || true
  [[ -f "$LOT_DIR/run_summary.txt" ]] && { echo "  last stages of 'run':"; tail -n 6 "$LOT_DIR/run_summary.txt" | sed 's/^/    /'; } || true
  ;;

recheck)
  need_setup
  [[ -f "$LOT_DIR/CLEANED.txt" ]] && die "$NAME: cleanup already deleted its stego JPEGs; nothing left to re-check"
  [[ -f "$LOT_DIR/verification/extraction_check.csv" ]] || die "$NAME: no extraction check yet"
  export CONTROL_DIR="$LOT_LOGS/embedding"
  batch_running && die "$NAME: its embedding is running; its own checks handle new outputs (re-check after it finishes)"
  if pid_alive "$RUN_LOGS/run.pid" && grep -qw "$LOT" "$RUN_LOGS/run.lots" 2>/dev/null; then
    case "$(grep -o "lot $LOT: [a-z]* started" "$(cat "$RUN_LOGS/run.current")" 2>/dev/null | tail -1)" in
      *": embed started"|*": verify started") die "$NAME: a run is checking this lot right now; re-check after that stage" ;;
    esac
  fi
  [[ -d "$LOT_DIR/perset" ]] && PER_SET=true      # per-set lots compute the detection features again too
  echo "$NAME: checking every set whose latest check failed once more"
  stream_pass final --recheck-failed
  ;;

check)
  if [[ -n "$LOT" ]]; then lots=("$LOT"); else
    mapfile -t lots < <(for f in "$WORK"/message_lot_*/lot.info; do [[ -f "$f" ]] || continue
                          d="${f%/lot.info}"; echo "${d##*_}"; done | sort -n)
  fi
  [[ ${#lots[@]} -gt 0 ]] || die "no lots in $WORK"
  rc=0
  for LOT in "${lots[@]}"; do
    need_setup
    python3 tools/lot_check.py --lot "$LOT" --lot-dir "$LOT_DIR" --lot-logs "$LOT_LOGS" --run-logs "$RUN_LOGS" \
      --package "$WORK/packages/RAP-UNIWARD-${VERSION}_${NAME}.zip" --version "$VERSION" --python "$PY" || rc=1
    echo
  done
  exit $rc
  ;;

list)
  shopt -s nullglob
  for f in "$WORK"/message_lot_*/lot.info; do
    printf '%-16s %s\n' "$(sed -n 's/^name=//p' "$f")" "messages $(sed -n 's/^messages=//p' "$f")"
  done
  ;;

*) usage 2 ;;
esac
