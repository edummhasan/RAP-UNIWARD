# Message lots: embedding, extraction check, detection and results packages

Operator's cheat sheet (status, restarts, disk space, errors and fixes): [MAINTENANCE.md](MAINTENANCE.md).
Which stages of a lot are finished, and whether each succeeded: `scripts/lot.sh check X` (or `check` for every lot).

`scripts/lot.sh` runs the experiments one **message lot** at a time and keeps everything a lot
produces in one folder, `message_lot_X/`, with a results package
`RAP-UNIWARD-1.1.0.0_message_lot_X.zip`. Lot X takes messages `(X−1)·5+1 … X·5` of
`dataset/messages` (lot 1 = 001–005, lot 2 = 006–010, lot 3 = 011–015), or the messages you give.

The embedding always runs the thesis configuration (balance profile B, conformance QF search
75–100, the lot's geometries). The detection study runs the thesis operating point and, if asked,
the fixed-QF payload sweep (an ablation).

## 0. Everything in one call

```bash
scripts/lot.sh run 1 PNG_DIR=/data/rap/source_png WORK=/data/rap/lots \
    LOT_CPU_CORES=0-29 LOT_JAVA_HEAP=64g VERIFY_WORKERS=12 DET_WORKERS=12 LOT_NICE=5
scripts/lot.sh run-status            # RUNNING / STOPPED, each lot's stages, the last log lines
scripts/lot.sh run-stop              # stops the run, its embedding batch and its detection
```

One background job runs, for each lot in turn: `setup`, `embed` (waits for the batch to finish),
`verify`, `numbers`, `detect`, `package`. Give lots as `1`, `1,2,3` or `1-3`. Any setting of
`config/lot.env` can follow as `NAME=value`; it applies to every stage of the run, and without a
`config/lot.env` the defaults of `config/lot.env.example` are used. The first run creates the keys
file and the Python environment if they are missing (back up the keys file it reports).

**Continue after a stop, a crash or a reboot:** start the same command again. Finished
embeddings are skipped, an unfinished one continues with `RESUME=true` (verified outputs are kept),
a finished detection report is kept (`REDO_DETECT=true` redoes it), and verify, numbers and
package run again. If `setup` or `embed` fails, the run stops and says why; a failed
`verify`, `numbers` or `detect` is logged and the run goes on.

Useful extras: `STAGES=setup,embed,verify,numbers,package` (no detection),
`STAGES=detect,package` (detection only, e.g. on a second machine), `VERIFY_SAMPLE=all`,
`"LOT_MSGS=001 002 003 005 006"` (one lot only), `POLL_SECONDS=60` (how often the run checks the
embedding batch). Each lot keeps a `run_summary.txt` with the exit status of every stage; the
run's log is `$WORK/logs/run_v1.1.0.0_<time>.log`.

**Using the repository's own folders** (all four are ignored by Git, so results never end up in a
commit): images in `input/`, messages in `msg/` (`.msg` files, taken in name order: lot 1 = the
first five), results in `results/`, logs in `logs/`:

```bash
scripts/lot.sh run 1 PNG_DIR=input MSG_SOURCE=msg WORK=results LOG_DIR=logs \
    LOT_CPU_CORES=0-29 LOT_GEOMETRIES=ALL_GEOMETRY VERIFY_WORKERS=15 DET_WORKERS=15 LOT_NICE=5
```

Results then go to `results/message_lot_1/` and `results/packages/`, the run log to `logs/`, and the
lot's embedding and detection logs to `logs/message_lot_1/` (also copied into the package). Put
the same settings in `config/lot.env` and `run-status` / `run-stop` need no arguments.

The sections below describe the stages one by one; they are what `run` calls.

## 1. One time

```bash
sudo apt-get install -y openjdk-21-jdk-headless g++ libjpeg-turbo8-dev python3 python3-venv git git-lfs
RAP_JAVA_RELEASE=21 RAP_BUILD_BACKEND=CPU ./build.sh && ./test.sh   # 33 PASS, 2 SKIP (GPU) on CPU
cp config/lot.env.example config/lot.env       # set PNG_DIR, WORK and the resources (section 2)
scripts/lot.sh prepare                         # keys file (never overwritten) + Python environment
scripts/lot.sh resources                       # what each stage will use on this machine
```

`prepare` writes the three keys to `~/rap-keys/keys.env` (mode 600). **Back that file up.** Every
lot, every resume and every later extraction needs the same keys; they are never put in a package.

## 2. CPU cores, memory and Java

All in `config/lot.env`. `scripts/lot.sh resources` prints the plan and says whether it fits.

| Setting | Meaning | Default |
|---|---|---|
| `LOT_CPU_CORES` | Cores every stage may use (`taskset` list: `0-15`, `0-7,16-23`) | all |
| `LOT_JAVA_HEAP` | Heap of the embedding batch (one Java process on those cores) | 60 % of RAM |
| `LOT_NICE` | CPU priority (0 normal, 10 lower so the machine stays usable) | 0 |
| `LOT_MEMORY_LIMIT_PERCENT` | A stage does not start if its planned memory exceeds this share of the memory available then (`FORCE=true` overrides) | 85 |
| `VERIFY_WORKERS`, `VERIFY_JAVA_HEAP` | Parallel extractions and the heap of each | memory/cores, 2g |
| `DET_WORKERS`, `DET_JAVA_HEAP` | Detection workers (one image each: Java + ~1.5 GB Python) | 8, 3g |
| `DET_CLASSIFY_WORKERS` | Classifier trainings at a time (~2 GB each on 3,550 images) | 8 |

What lot.sh sets for you:

* Embedding: `CPU_AFFINITY` (taskset), `CPU_SLOTS` and `CARRIER_PARALLELISM` = number of chosen
  cores, `JAVA_OPTS=-Djava.awt.headless=true -Xmx<LOT_JAVA_HEAP> -XX:+UseG1GC
  -XX:+ExitOnOutOfMemoryError -XX:ActiveProcessorCount=<cores>`. The cache settings of
  `config/cpu.env.example` (small prepared-state and source caches, no QF prefetch) apply; put your
  own in `config/local.env`.
* Extraction check: each extraction is its own Java process with `-Xmx<VERIFY_JAVA_HEAP>
  -XX:+UseSerialGC` and `ActiveProcessorCount` = its share of the cores.
* Detection: `java_opts` and `workers` of the lot's `study.json`, the same pinning and priority;
  Python's BLAS/OpenMP threads are 1 per worker.
* **Out of memory:** Java exits at once instead of running on in a broken state. Lower the heap or
  workers and continue with `RESUME=true scripts/lot.sh embed X` (verified outputs are kept) or
  `scripts/lot.sh detect X` (finished images are kept).
* **Own cache folder per lot** (`message_lot_X/cache/`) and per extraction. Java processes that
  share the default `build/true_parallel_prepared_cache` can fail with “Cannot open output JPEG”
  when another one exits, so never run two batches from one checkout without separate
  `RAP_PREPARED_CACHE_DIR` folders; lot.sh does this for you.

A rough guide: a 32-core, 128 GB machine running one stage at a time could use
`LOT_CPU_CORES=0-29` (two cores left free), `LOT_JAVA_HEAP=64g`, `VERIFY_JAVA_HEAP=2g` with 14
workers, and `DET_WORKERS=14` with `DET_JAVA_HEAP=3g` (about 70 GB). Check with
`scripts/lot.sh resources`, run the 20-image pilot, and watch `free -g` during the first hour.

## 3. Each lot

```bash
scripts/lot.sh setup 1                 # lot 1 = messages 001-005 (fixed from now on)
scripts/lot.sh embed 1                 # background; 3,550 x 5 x 7 = 124,250 conditions
scripts/lot.sh embed-status 1          # RUNNING / STOPPED   (embed-tail 1, embed-stop 1)
RESUME=true scripts/lot.sh embed 1     # continue after a stop or a crash

scripts/lot.sh verify 1                # independent extraction check (200 per geometry)
VERIFY_SAMPLE=all scripts/lot.sh verify 1     # or every verified output

scripts/lot.sh numbers 1               # paper tables + thesis numbers for the same messages

scripts/lot.sh detect-pilot 1          # 20 images in the foreground: feasibility table
scripts/lot.sh detect 1                # background: pipeline -> classify -> report
scripts/lot.sh detect-status 1         # (detect-stop 1); rerun 'detect 1' to continue

scripts/lot.sh package 1               # -> $WORK/packages/RAP-UNIWARD-1.1.0.0_message_lot_1.zip
scripts/lot.sh status 1                # overview;  scripts/lot.sh list  shows all lots
```

Your own messages: `LOT_MSGS="001 002 003 005 006" scripts/lot.sh setup 4`. A lot's messages and
geometries cannot be changed later; set up another lot number instead. `setup` warns about any
message that differs from the thesis message with the same number (see
`message_lot_X/lot_messages.csv`).

Run embedding and detection one after the other on one machine, or on two machines (detection
needs no keys). Several machines can share one lot's embedding with `PAIR_MODULO`/`PAIR_REMAINDER`
(see RUN_GUIDE.md), each with the same keys.

## 4. What each step checks

* **embed** – the embedder accepts an output only after it has extracted and authenticated the
  message itself (audit column `exact_message_verified`).
* **verify** – a separate receiver: `run.sh extract` with only the PNG, the stego JPEG and the keys.
  It checks the stego file's SHA-256 against the audit, the recovered geometry and QF, and the
  recovered bytes against the message file. The wrong-key controls replace the encryption, XOR or
  STC key in turn; each must be rejected by authentication. Results: `verification/SUMMARY.md`,
  `extraction_check.csv`, `wrong_key_control.csv`. Exit status 1 if anything fails.
* **numbers** – `tools/paper_numbers.py` on the lot's audit (`paper_numbers/`) and on the deposited
  thesis audit restricted to the same messages (`paper_numbers_thesis_same_messages/`; needs
  `git lfs pull` of the 1.89 GB audit, done automatically). Compare rates, not single rows: new keys
  give different per-condition outcomes.
* **detect** – the detection study of `detection/README.md`: the warden has only the stego JPEG;
  RAP-UNIWARD against J-UNIWARD, UERD, SI-UNIWARD and band-restricted J-UNIWARD at equal payload;
  one detector per geometry. Report: `detection/results/REPORT_v1.1.0.0.md`.

## 4a. Stream mode: check each output, then delete it (little disk space)

```bash
scripts/lot.sh run 1 STREAM=true STREAM_VERIFY_WORKERS=16 \
    STAGES=setup,embed,verify,numbers,detect,package,cleanup CLEANUP_FEATURES=true
```

With `STREAM=true` the embedding batch runs as usual and, beside it, a checker looks at the audit
every `POLL_SECONDS`. Each newly verified output is extracted independently (`run.sh extract` with
only the PNG, the stego JPEG and the keys; hash, geometry, QF and bytes checked), then

* deleted if it passed (its SHA-256 stays in the audit and its `.verified` file), or
* moved to `stego_failed/` if it did not (kept for inspection; cleanup then refuses).

About 1 in `CONTROL_EVERY` outputs also gets a wrong-key test before it is deleted. Every output is
checked, not a sample; `verification/SUMMARY.md` is updated during the run. The disk holds only
outputs not yet checked, so watch the run log's `stream check: N new outputs checked` lines and
`find results/message_lot_1/stego -name '*.jpg' | wc -l`: if the number keeps growing, give the
checker more workers.

The batch cannot resume over deleted outputs, so after a stop `run` (or `embed`) gives the batch
only the images that are not finished. An image that was half done is embedded again in full: its
old `.verified` files go to `stego_superseded/` and its new records replace the old ones (same keys,
same result; tables use the latest record). Outputs an interrupted batch wrote without an audit
record go to `stego_unrecorded/`.

Memory: the batch and the checker run together, so plan `LOT_JAVA_HEAP` + `STREAM_VERIFY_WORKERS` x
(`VERIFY_JAVA_HEAP` + 0.5 GB); `scripts/lot.sh resources STREAM=true` shows it.

Detection already works image by image: for each PNG it makes the cover and the stego images of
all five methods, extracts their features and deletes those JPEGs at once. Only the features stay
(about 16 GB per lot); `CLEANUP_FEATURES=true` deletes them in cleanup, after the report and
package exist. The detectors themselves are trained and tested across all images, so P_E and AUC
exist only once every image of the lot has its features.

## 4a-2. Per-set mode: every set finishes all its jobs before it is deleted

A set is one {image, message, geometry}. With `PER_SET=true` (which switches stream mode on) each
set goes through the whole chain on its own while the batch keeps embedding the next ones:

1. **embed** - the batch writes the stego JPEG (the embedder has already extracted and
   authenticated it);
2. **independent extraction** - `run.sh extract` with only the PNG, the stego JPEG and the keys;
3. **reference JPEG** - recreated with `run.sh export-reference` at the set's QF and geometry, and
   checked to be this stego's cover: same layout and quantization, luma untouched, changes only
   in chroma, frame-header geometry as expected (counts in `extraction_check.csv`);
4. **detection features** - per-component DCTR of the reference and of the stego (float16, about
   48 KB each; sets of one image, geometry and QF share one cover vector);
5. **delete** both JPEGs (the stego's SHA-256 stays in the audit). A set whose extraction,
   reference check or features failed is moved to `stego_failed/` instead and counts as failed.

```bash
scripts/lot.sh run 1 PER_SET=true STREAM_VERIFY_WORKERS=20 STREAM_CPU_CORES=96-127 \
    STAGES=setup,embed,verify,numbers,classify,package,cleanup CLEANUP_FEATURES=true
```

Stage **classify** then trains FLD-ensemble detectors per geometry on all the lot's sets (image-
grouped 50/50 splits, `DET_SPLITS`, default 10) and writes `perset/results/`:
`REPORT_perset_v1.1.0.0.md` and `detection_perset_v1.1.0.0.csv` (P_E, AUC, detection rate at 5 %
false alarms per geometry) and `detection_perset_sets_v1.1.0.0.csv` - each set's own result: in how
many of the splits that tested its image its stego was flagged. A detector cannot be trained or
judged on one set: it learns from many cover/stego pairs, so this last step needs all sets.

This detects the thesis outputs themselves (RAP-UNIWARD against its own reference covers). The
comparison with J-UNIWARD, UERD and SI-UNIWARD at equal payload is still the separate `detect`
stage; add it to `STAGES` if you want both.

Space per lot: about 12 GB of features at most (removed by `CLEANUP_FEATURES=true` after the report
and package exist) plus about 2 GB of audit and logs; the JPEGs never pile up. Each checker worker
needs `VERIFY_JAVA_HEAP` + about 1.5 GB; `scripts/lot.sh resources PER_SET=true` shows the total.

## 4b. Deleting the stego JPEGs when a lot is finished

The stego JPEGs (124,250 per lot) are the only large files left once a lot is done: the detection
study deletes its own cover (reference) and stego JPEGs as soon as it has their features
(`keep_jpegs: false`), and the embedder's temporary reference JPEGs go when the batch ends.

```bash
scripts/lot.sh cleanup 1 DRY_RUN=true      # what would be deleted, and how many GB
scripts/lot.sh cleanup 1                   # delete
# or as the last stage of a run:
scripts/lot.sh run 1 STAGES=setup,embed,verify,numbers,detect,package,cleanup
```

`cleanup` deletes nothing unless the embedding is complete and not running, the extraction check
is newer than the last embedding and found no failure, the paper tables exist, the detection
report exists (if the lot has a detection folder) and the package exists. It then deletes
`stego/*.jpg` and any leftovers in `detection/jpegs/`, `detection/tmp/` and `cache/`, keeps the
`.verified` files, the audit (with every stego file's SHA-256) and all results, writes
`CLEANED.txt` and `cleanup_deleted.csv`, and rebuilds the package so it contains that record.
Afterwards `embed` and `verify` refuse to run on that lot. `FORCE_CLEANUP=true` skips the checks.

## 5. Folder and package

```
$WORK/message_lot_1/
  lot.info  lot_messages.csv  study.json
  messages/            the lot's .msg files
  stego/               stego JPEGs + .verified sidecars
  records/             audit_final_qf.csv, batch_manifests/batch_v1.1.0.0_message_lot_1_<time>.csv
  verification/        SUMMARY.md, extraction_check.csv, wrong_key_control.csv
  paper_numbers/  paper_numbers_thesis_same_messages/
  detection/           results/, manifest/ (+ scratch: features/, jpegs/, tmp/)
  logs/embedding/  logs/detection/   (in $LOG_DIR/message_lot_1/ when LOG_DIR is set)
$WORK/packages/RAP-UNIWARD-1.1.0.0_message_lot_1.zip
$WORK/logs/ or $LOG_DIR/   run_v1.1.0.0_<time>.log of each 'run'
```

The package holds everything except the stego JPEGs (`PACKAGE_STEGO=true` adds them; about 124,250
files per lot), the detection scratch folders and the keys, plus a README and a SHA256SUMS list.
