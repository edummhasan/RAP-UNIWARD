# Changes in RAP-UNIWARD 1.1.0.0 (8 December 2026)

Base: public repository commit `9112f9e` (release 1.0.0.1, 12 November 2026), identical to
`RAP-UNIWARD-main.zip`. The conformance search (QF 75–100), the cost model, the payload protocol
and its fixed bytes (`AHP-PAYLOAD-AAD-V14.2.0-GEOM-V1`) are unchanged.

## Release identity

| File | Change |
|---|---|
| `VERSION` | `1.0.0.1` → `1.1.0.0` |
| `src/main/java/thesis/rap/app/RapUniward.java` | `APPLICATION_VERSION = "1.1.0.0"`. This one constant feeds `--version`, every log banner (`RAP-UNIWARD 1.1.0.0`), the `application_version` column of `audit_final_qf.csv` and `evaluation_runs.csv`, the evaluation JSON, and the `.verified` sidecars |
| `build.sh` | No hard-coded version: stops unless `VERSION` equals `APPLICATION_VERSION`. JAR name `build/rap-uniward-1.1.0.0.jar` follows `VERSION` |
| `tools/check_repository.py` | Same rule: `VERSION` must be four integers and equal `APPLICATION_VERSION` |
| `scripts/batch.sh` | Default `RAP_REPORT_DIR=results/v<VERSION>`; manifest `batch_v<VERSION>_<time>_<R>_<pid>.csv` |
| `scripts/multi-gpu.sh` | Default `RUN_ROOT=results/v<VERSION>/multi_gpu_<time>_<pid>` |
| `tools/background.py` | Log `logs/background/batch_v<VERSION>_<time>.log` |
| `NOTICE`, `README.md`, `docs/RUNTIME.md`, `docs/result-schema.json` | Version 1.1.0.0, JAR name, report folder |
| `src/test/.../MethodologyConformanceSelfTest.java`, `VerifiedOutputManifestSelfTest.java` | Test fixtures use 1.1.0.0 |
| `docs/THESIS_ALIGNMENT.md` | Note: its review, `docs/validation.json` and `docs/thesis-check.json` describe 1.0.0.1 and stay unchanged as historical records |

To change the release again, edit `VERSION` and `APPLICATION_VERSION` together; the build and
the repository check refuse a mismatch.

## New functions

| File | Change | Why |
|---|---|---|
| `src/main/java/thesis/rap/app/ReferenceExport.java` (new), `RapUniward.java` | Command `export-reference --png --out --qf --geometryMode [--precoverDir]` | Writes the embedder's canonical reference JPEG (the cover a warden would see without a message) and the unrounded DCT coefficients for SI-UNIWARD |
| `RapUniward.qfRange` | `RAP_ALLOW_CUSTOM_QF_RANGE=true` accepts 75 ≤ min ≤ max ≤ 100; `RAP_STUDY_ALLOW_FIXED_QF=true` accepts min = max; both log `NON_CONFORMANCE_QF_RANGE` | Fixed QF for matched detection pairs; capped searches (e.g. 75–95) to test the QF-100 risk. Without the variables the 75–100 rule is unchanged |
| `detection/` (new, package `rapdet` 1.1.0.0) | Pipeline, baselines, features, classifier, report, synthetic test | JPEG-only detection study: all seven geometries, geometry read from each header, five methods at equal bits, cover-plausibility check, RJCA |
| `tools/paper_numbers.py` (new) | Paper tables with source-clustered bootstrap CIs, all 21 geometry pairs, Bonferroni intervals, omit-004 sensitivity; reads the deposited audit or a new ledger (`--dedupe`) | Makes the paper's numbers reproducible from files |
| `tools/check_messages.py`, `dataset/messages/expected_messages.csv` (new) | Checks the 15 messages against the historical SHA-256 list | Catches the duplicated `004.msg` |
| `tools/write_sha256sums.py` (new) | Rewrites or checks `SHA256SUMS` | The 1.0.0.1 list named files missing from the public repository |
| `.github/workflows/ci.yml` (new) | Build, `test.sh`, message check, classifier check on Ubuntu 24.04 | Listed in the 1.0.0.1 `SHA256SUMS` but absent from the repository |

## Repository fixes

| File | Change | Why |
|---|---|---|
| `test.sh`, `scripts/batch.sh`, `scripts/background.sh`, `scripts/multi-gpu.sh`, `tools/run_native_tests.sh` | Executable bit set | `test.sh` failed its own repository check |
| `.gitignore` (new) | Ignores `build/*`, run outputs and Python caches, keeps `.gitkeep` and `build/main-sources.txt` | Required by the repository check; the original file was not in the public repository (replace with yours if you have it) |
| `README.md`, `docs/THESIS_ALIGNMENT.md` | Method name *Reference-Assisted, Proxy-Regularized UNIWARD* | Name decision of 5 December 2026 |
| `docs/PARAMETERS.md`, `docs/RUN_GUIDE.md`, this file (new) | Full parameter list and run steps | — |
| `SHA256SUMS` | Regenerated for 1.1.0.0 by `tools/write_sha256sums.py` | — |

## Verified on 8 December 2026 (Ubuntu 24.04, OpenJDK 21.0.13, g++ 13.3, libjpeg-turbo 2.1.5)

* Build passes; `./test.sh` exits 0 (33 PASS, 2 SKIP_OR_PARTIAL); `check_repository.py` PASS.
* `export-reference` cover vs RAP-UNIWARD stego: changes only in Cb/Cr zig-zag ranks 16–47, by ±1;
  luma and quantization tables identical.
* `tools/paper_numbers.py` on the deposited 1.89 GB audit (SHA-256 matches its LFS pointer)
  reproduces the thesis headline numbers (see `RUN_GUIDE.md`, section 5).
* Detection pipeline: 10-image pilot (4:2:0, QF 75), adaptive operating point on 4:2:0 and 4:4:4,
  QF 100 with RJCA, synthetic classifier check.

## Additions of 10 December 2026 (application unchanged, still 1.1.0.0)

| File | Change | Why |
|---|---|---|
| `scripts/lot.sh`, `config/lot.env.example`, `docs/LOTS.md` (new) | Runs embedding, extraction check, paper tables, detection and a results package per message lot (`message_lot_X`, package `RAP-UNIWARD-1.1.0.0_message_lot_X.zip`), with chosen CPU cores (taskset), Java heap, priority and a memory guard | One command set per lot; avoids overloading the machine |
| `tools/verify_extraction.py` (new) | Receiver-side check: `run.sh extract` with only PNG, stego JPEG and keys; checks hashes, geometry, QF and bytes; wrong-key controls must be rejected by authentication | Independent evidence that the outputs decode |
| `detection/rapdet/classify.py` | The cover-plausibility records (`*_reference`, method `libjpeg`) are left to `run_reference` | `classify` stopped with "need at least one array to concatenate" after the main detectors, so the plausibility check and report never ran |
| `tools/paper_numbers.py` | Tables only the geometries present; empty intervals are NaN | Crashed on runs with fewer than seven geometries |
| `config/cpu.env.example` | No longer sets `RAP_REPORT_DIR=results` | It overrode the wrapper's `results/v1.1.0.0` |
| `.github/workflows/ci.yml` | Java 21 fix of 9 December restored | The 9 December push to `main` brought back the earlier file, whose JDK step fails on GitHub's runner |
| `.gitignore` | Ignores `config/local.env`, `config/lot.env` | Local settings stay out of Git |

Found while testing: Java processes that share one `RAP_PREPARED_CACHE_DIR` (default
`build/true_parallel_prepared_cache`) can fail with "Cannot open output JPEG", because each deletes
the folder when it exits if it is empty at that moment. A single batch is not affected; `lot.sh` and
`verify_extraction.py` give every lot and every extraction its own folder, and `multi-gpu.sh` already
did so per GPU. The detection pipeline turns the cache off.

### Single-call run (10 December 2026, later)

`scripts/lot.sh run LOTS [NAME=value ...]` runs setup, embedding, extraction check, tables,
detection and package for one or more lots (`1`, `1,2,3`, `1-3`) in one background job;
`run-status` and `run-stop` watch and stop it, and the same command continues an interrupted run.
Settings can be given as `NAME=value` arguments to every lot.sh command; without
`config/lot.env` the example's defaults apply. Batch status checks now read the whole status
output: a reader that stopped after the first line made the status tool fail under `pipefail`.

### Log folder and repository folders (11 December 2026)

`LOG_DIR` puts the run logs in one folder and each lot's embedding and detection logs in
`LOG_DIR/message_lot_X/` (the package still contains them). `PNG_DIR`, `MSG_SOURCE`, `WORK` and
`LOG_DIR` may be given as folders inside the repository (`input`, `msg`, `results`, `logs`).

### Cleanup stage (11 December 2026)

`scripts/lot.sh cleanup X` (or `cleanup` as the last of `STAGES`) deletes a finished lot's stego
JPEGs and scratch files after checking that embedding, extraction check, tables, detection report
and package are complete; it keeps the `.verified` files, the audit and a list of what it deleted,
and rebuilds the package. Fixed: without `LOG_DIR`, the run log folder was never set
("RUN_LOGS: unbound variable"), a slip in the LOG_DIR change.

### Stream mode (11 December 2026)

`STREAM=true`: a checker beside the embedding batch extracts every new output independently,
deletes it once it passed (moves failures to `stego_failed/`) and runs wrong-key tests on about 1 in
`CONTROL_EVERY`; after a stop the batch gets only unfinished images, half-finished ones are embedded
again in full (old `.verified` files to `stego_superseded/`, because the batch refuses to overwrite
them). `tools/verify_extraction.py --follow` does the incremental checks. `CLEANUP_FEATURES=true`
lets cleanup delete the detection features. Cleanup removes links without touching their targets.

### Per-set mode (12 December 2026)

`PER_SET=true`: each set {image, message, geometry} is finished on its own while the batch embeds
the next ones - independent extraction, its reference JPEG recreated with `export-reference` and
checked as the stego's cover (layout, quantization, luma untouched, header geometry), DCTR features
of both JPEGs, then both JPEGs deleted. New `detection/rapdet/perset.py`; new lot.sh stage
`classify` trains FLD-ensemble detectors per geometry on image-grouped splits and gives each set
its own out-of-fold result. `STREAM_CPU_CORES` gives the checkers cores of their own.

Core numbers checked against the machine (2026-12-12): `STREAM_CPU_CORES` is now checked like
`LOT_CPU_CORES` before anything starts, so a core the machine does not have stops the run with a
clear message instead of every stream check failing with `taskset: ... Invalid argument`. The
`resources` report shows the cores that are online (`nproc --all` can list many more on a VM, for
CPUs it could hot-plug), and the run log warns when the stream check keeps failing.

Out-of-memory retry in the checks (2026-12-12): an extraction or reference export that stops with
`java.lang.OutOfMemoryError` (large images in 4:4:4 with the 2g checker heap) runs once more with a
bigger heap (4 x the -Xmx, at least 8g, at most 32g); column `heap_retry` of extraction_check.csv
records it. In stream mode, sets whose earlier check failed only for that reason are taken back from
stego_failed/ and checked again automatically. The latest check of each set counts in the summary,
in `classify` and now also in the `cleanup` gate, which no longer stops when no wrong-key control has
run yet.

No duckdb; Python environment checked before a run (2026-12-13): `tools/paper_numbers.py` reads
the audit with pandas instead of duckdb (same tables, checked file by file against the duckdb
version). Current duckdb wheels need AVX/AVX2 and stop with `Illegal instruction` on CPUs, or VM
CPU models, without them; `prepare` no longer installs duckdb. lot.sh checks that the detection
packages load (not only that the environment exists): a run repairs an incomplete environment
with `prepare` and, in per-set mode, stops at the start if the packages still cannot load.

Baseline simulator edge cases (2026-12-23): two payload cases were passed through conseal silently.
A payload larger than a method's capacity on a cover (above k*log2(q) for its k changeable
elements) is now recorded as INFEASIBLE, left out of the detectors and counted in the feasibility
table; before, conseal returned lambda = 0 and a change pattern that carried fewer bits than
recorded. A payload smaller than what the zero-cost changes already carry (side-informed costs are 0
at |e| = 0.5) made conseal warn "target unreachable, lambda is infinite" and return NaN
probabilities, which changed every zero-cost coefficient; the exact lambda -> infinity limit is used
now. Ordinary payloads give identical changes (checked on 60 random cases). baselines.SIMULATOR_REVISION
is part of the detection configuration hash, so images finished with the old simulator are embedded
again when the detection runs next.

Detection settings written atomically (2026-12-23): `study.json` was rewritten in place at every
detection start, so a run stopped at that moment could leave it empty, and the next detection failed
at once with `JSONDecodeError`. setup and the resource refresh now write it through a temporary file
and an atomic rename, and a missing or damaged `study.json` is rebuilt from the template (the same
settings setup writes) before a detection starts.

`scripts/lot.sh check [X]` (2026-12-24): for one lot or every lot, which stages are finished and
whether each succeeded (OK, RUNNING, NOT DONE, OUTDATED, PROBLEM), with the evidence and the next
command; `tools/lot_check.py` reads files only. Exit status 0 when every stage is OK.
docs/MAINTENANCE.md describes it.
`check` tells detection images where RAP-UNIWARD found no QF in any geometry (only INFEASIBLE and
NO_COVER records: nothing to compare, a correct result) apart from images that failed with errors;
only the latter are a PROBLEM (2026-12-24).

Per-set feature race; `recheck` (2026-12-24): the checker threads of one process saved the shared
cover vector of an image, geometry and QF under a temporary name made from the process id alone, so
two sets of the same image checked at once could collide and one failed with "No such file or
directory" although its extraction passed (one set in lot 2). Feature files are now written through a
temporary name unique to each call. `scripts/lot.sh recheck X` checks every set whose latest check
failed once more (verify_extraction.py --recheck-failed), taking its stego back from stego_failed/.
