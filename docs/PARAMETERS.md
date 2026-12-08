# Parameter reference — RAP-UNIWARD 1.1.0.0

Every option, environment variable, Java system property, script variable, tool flag and
detection-study key, with its default. Values were read from the 1.1.0.0 source
(8 December 2026). `docs/RUNTIME.md` explains the runtime contract in prose.

Conventions: CLI options take a **separate value** (`--resume true`, not `--resume=true`);
duplicate and unknown options are rejected. Where an option has an environment fallback, the
CLI value wins. A Java system property (`JAVA_OPTS="-Drap.x=y"`) wins over its environment
variable.

---

## 1. Build (`./build.sh`)

| Variable | Default | Allowed / meaning |
|---|---|---|
| `RAP_BUILD_BACKEND` | `CPU` | `CPU`, `CUDA`, `HIP` (`ROCM` = `HIP`), `ALL`, `AUTO` |
| `RAP_JAVA_RELEASE` | `22` | Java target ≥ 21; use `21` with a JDK 21 |
| `JAVA_HOME`, `PATH` | host | JDK with `javac` and JNI headers |
| `JAVA_BIN` | `java` | Java launcher |
| `JPEG_INCLUDE_DIR` | `/usr/include` | Folder with `jpeglib.h` (`libjpeg-turbo8-dev` / `libjpeg-dev`) |
| `JPEG_LIB_DIR` | linker default | Optional libjpeg library folder |
| `CUDA_ROOT`, `NVCC` | `/usr/local/cuda`, `$CUDA_ROOT/bin/nvcc` | CUDA toolkit |
| `RAP_CUDA_ARCH` | sm_80/86/89/90 + compute_90 PTX | One `sm_XX` to build for a single architecture |
| `ROCM_ROOT`, `HIPCC` | `/opt/rocm`, `$ROCM_ROOT/bin/hipcc` | ROCm toolkit |
| `RAP_HIP_ARCH` | required for HIP | Device target, e.g. `gfx90a` |
| argument `--java-only` | off | Java, tests and JAR only (diagnostic) |

`build.sh` stops unless `VERSION` equals `APPLICATION_VERSION` in `RapUniward.java`.
Output: `build/rap-uniward-<VERSION>.jar` and `build/native/`.

---

## 2. Commands (`./run.sh COMMAND …`)

### Keys (embed, batch-embed, extract)

Use one trio, not both:

| Option | Meaning |
|---|---|
| `--encKeyEnv NAME`, `--xorKeyEnv NAME`, `--stcKeyEnv NAME` | Names of environment variables holding the three keys (recommended: `RAP_ENC_KEY`, `RAP_XOR_KEY`, `RAP_STC_KEY`) |
| `--encKey HEX`, `--xorKey HEX`, `--stcKey HEX` | Keys as values (visible in process lists and shell history) |

Generate each key with `python3 -c 'import secrets; print(secrets.token_hex(32))'` and keep them
for extraction.

### Shared embedding options

| Option | Default | Allowed / meaning | Env fallback |
|---|---|---|---|
| `--geometryMode` | `ALL_GEOMETRY` | `ALL_GEOMETRY` or one/comma list of `444,422,420,440,411,441,410` (colons allowed: `4:2:0`) | — |
| `--minQf`, `--maxQf` | `75`, `100` | Conformance requires 75–100. Other ranges only with `RAP_ALLOW_CUSTOM_QF_RANGE=true` (any 75 ≤ min ≤ max ≤ 100) or `RAP_STUDY_ALLOW_FIXED_QF=true` (min = max) | — |
| `--selectionPolicy` | `capacity` | Only `capacity` | — |
| `--maxCandidateLoading`, `--maxCandidateBpnzAC`, `--maxStcUtilization` | not set | Rejected: the conformance profile allows no extra QF gates | — |
| `--stcHeight` | embed `10`; extract `auto` | Embed: `10` or `12`. Extract: `auto` (tries 10 then 12), `10`, `12` | `RAP_STC_HEIGHT` |
| `--auditEnabled` | `true` | `true`/`false` (verification still runs when false) | `RAP_AUDIT_ENABLED` |
| `--auditMode` | `RESULT_ONLY` | `RESULT_ONLY`, `QF_FORENSIC` | `RAP_AUDIT_MODE` |
| `--auditProfile` | `THESIS` | `THESIS`, `CHANGES`, `FULL_AUDIT` (forensic mode) | `RAP_AUDIT_PROFILE` |

### `embed` — one image, one message

Required: `--png FILE`, `--msgFile FILE`, `--out FILE.jpg`, keys. Optional: shared options above.

### `extract`

Required: `--png FILE` (the shared reference PNG), `--stego FILE.jpg`, `--outFile FILE`, keys.
Optional: `--minQf`, `--maxQf`, `--stcHeight`, `--geometryMode`.

### `batch-embed` — every PNG × every message × every geometry

Required: `--pngDir`, `--msgDir`, `--outDir`, keys. Optional: shared options and:

| Option | Direct-CLI default | Wrapper default (`scripts/batch.sh`) | Meaning |
|---|---|---|---|
| `--recursive` | `true` | `true` | Find PNGs and messages in subfolders |
| `--resume` | `false` | `false` | Skip conditions whose verified output and sidecar match (sidecars from another release are rebuilt) |
| `--continueOnError` | `true` | `true` | `false` = sequential fail-fast |
| `--startIndex` | `1` | `1` | One-based terminal-condition index to start from |
| `--pairModulo`, `--pairRemainder` | `1`, `0` | `1`, `0` | Shard ownership: this process runs units with index mod M = R |
| `--shardUnit` | `PAIR` | `IMAGE` | `PAIR` or `IMAGE` (whole images per shard) |
| `--manifest` | generated | `$RAP_REPORT_DIR/batch_manifests/batch_v<VERSION>_<time>_<R>_<pid>.csv` | Operational status CSV |
| `--messageExtension` | `.msg` | `.msg` | Must start with a dot |
| `--onlyMessageName` | none | none | Run one message file only |
| `--threadMode` | `platform` | `virtual` | `platform` or `virtual` |
| `--workers` | `1` | `auto` | Positive integer; `auto` only in virtual mode |
| `--carrierParallelism` | CPU count | `CPU_SLOTS` | ≤ 4096 |
| `--cpuSlots` | platform: min(workers, carriers); virtual: carriers | `nproc` | Simultaneous whole-condition kernels |
| `--cpuAffinity` | none | `CPU_AFFINITY` | Recorded only; the wrapper applies it with `taskset` |
| `--deleteJpegsAfterEvaluation` | `false` | `false` | Delete accepted JPEGs after evaluation; not with resume |

Output names: `output/i<len>_<image>__m<len>_<message>__g<geometry>_stego.jpg` plus `.verified`.

### `export-reference` — new in 1.1.0.0 (detection study)

| Option | Required | Meaning |
|---|---|---|
| `--png FILE` | yes | Source PNG |
| `--out FILE.jpg` | yes | Writes the embedder's canonical reference JPEG (the cover) and `<stem>.reference.json` |
| `--qf N` | yes | 1–100 (the embedder itself uses 75–100) |
| `--geometryMode G` | yes | Exactly one of `444,422,420,440,411,441,410` |
| `--precoverDir DIR` | no | Also writes `<stem>_precover_c0/1/2.npy`: unrounded DCT coefficients in quantization-bin units, shape (rows, cols, 64), natural order |

Exit status 3 means the reference cannot be encoded at that QF (an AC magnitude above 1023).

### `summarize`

| Option | Default |
|---|---|
| `--runs` | `$RAP_REPORT_DIR/evaluation_runs.csv` |
| `--positions` | `$RAP_REPORT_DIR/evaluation_zz_positions.csv` |
| `--channels` | `$RAP_REPORT_DIR/evaluation_channels.csv` |
| `--channelPositions` | `$RAP_REPORT_DIR/evaluation_channel_zz_positions.csv` |
| `--attempts` | `$RAP_REPORT_DIR/evaluation_attempts.csv` |
| `--outDir` | `$RAP_REPORT_DIR/experiment_summary` |

Direct CLI uses `RAP_REPORT_DIR=results` unless set; for wrapper runs use
`RAP_REPORT_DIR=results/v1.1.0.0 ./run.sh summarize`.

### `detector-summary`

`--csv FILE` (required), `--labelColumn` (`label`), `--scoreColumn` (`score`),
`--out` (`$RAP_REPORT_DIR/detector_summary.csv`). Scores external detector output only.

### `--help`, `--version`

`--version` prints `RAP-UNIWARD 1.1.0.0`; the same tag is written in every log banner, the
`application_version` column of `audit_final_qf.csv` and the evaluation CSV/JSON, and in each
`.verified` sidecar.

---

## 3. Study switches (new in 1.1.0.0)

| Variable | Default | Meaning |
|---|---|---|
| `RAP_ALLOW_CUSTOM_QF_RANGE` | unset | `true` accepts any `--minQf A --maxQf B` with 75 ≤ A ≤ B ≤ 100 and logs `NON_CONFORMANCE_QF_RANGE`. For the detection study and QF-cap experiments only; never export it globally (the conformance self-test expects rejection) |
| `RAP_STUDY_ALLOW_FIXED_QF` | unset | `true` accepts min = max only (kept for compatibility) |
| `RAP_BALANCE_PROFILE` | `B` | `B` net zero-count change ≤ 4 (thesis); `U` no balance (one attempt); `S` net change 0 |

---

## 4. Engine environment and Java properties

| Environment variable | Java property | Default | Meaning |
|---|---|---|---|
| `RAP_BACKEND` | `rap.backend` | engine `AUTO`; wrapper `CPU` | `CPU`, `CUDA`, `HIP`, `AUTO` for the whole process |
| `RAP_ACCELERATOR_FALLBACK` | `rap.accelerator.fallback` | `false` | Allow CPU fallback in explicit CUDA/HIP mode |
| `RAP_TRUE_GPU_STRICT` | `rap.true.gpu.strict` | `false` | Per-stage strictness without an explicit process backend |
| `RAP_REPORT_DIR` | `rap.report.dir` | direct `results`; wrapper `results/v<VERSION>` | Root of ledgers, audits, manifests |
| `RAP_BALANCE_PROFILE` | — | `B` | See section 3 |
| `RAP_STC_HEIGHT` | — | — | Fallback for `--stcHeight` |
| `RAP_AUDIT_ENABLED`, `RAP_AUDIT_MODE`, `RAP_AUDIT_PROFILE` | — | — | Fallbacks for the audit options |
| `RAP_TRUE_PARALLEL_CACHE` | `rap.true.parallel.cache` | `true` | Reuse source/geometry/QF preparation |
| `RAP_PREPARED_CACHE_STATES` | `rap.true.parallel.cache.states` | `32` | 1–4096 |
| `RAP_SOURCE_CACHE_IMAGES` | `rap.true.parallel.source.images` | `2` | 1–128 |
| `RAP_QF_PREFETCH_DEPTH` | `rap.true.parallel.qf.prefetch.depth` | `4` | 0–26; 0 disables |
| `RAP_QF_PREFETCH_WORKERS` | `rap.true.parallel.qf.prefetch.workers` | `4` | Clamped 1–16 |
| `RAP_PREPARED_CACHE_DIR` | — | `build/true_parallel_prepared_cache` | Temporary preparation folder |
| `RAP_KEEP_PREPARED_CACHE` | `rap.true.parallel.keep.cache` | `false` | Keep that folder |
| `RAP_SI_BACKEND` | `rap.si.backend` | `AUTO` | `CPU`, `HIP`, `CUDA`, `AUTO`, `VERIFY`, `VERIFY_HIP`, `VERIFY_CUDA` |
| `RAP_STC_BACKEND` | `rap.stc.backend` | `AUTO` | `CPU`, `CUDA`, `AUTO` |
| `RAP_SI_CUDA_MIN_CANDIDATES` | `rap.si.cudaMinCandidates` | `8192` | CUDA cost-batch threshold |
| `RAP_SI_HIP_MIN_CANDIDATES` | `rap.si.hipMinCandidates` | `8192` | HIP cost-batch threshold |
| `RAP_STC_CUDA_MIN_CARRIERS` | `rap.stc.cuda.min.carriers` | `4096` | Smaller STC calls stay on CPU |
| `RAP_GPU_SLOTS` | `rap.gpu.slots` | `1` | SI accelerator admission slots |
| `RAP_CUDA_INFLIGHT` | `rap.cuda.inflight` | `16` | SI CUDA in-flight limit |
| `RAP_CUDA_GLOBAL_INFLIGHT` | — | `1` | Process-wide CUDA JNI calls, 1–64 |
| `RAP_CUDA_STREAMS` | — | `8` | Native stream pool, 1–64 |
| `RAP_CUDA_STC_STREAMS` | — | `RAP_CUDA_STREAMS` | STC stream pool, 1–64 |
| `RAP_CUDA_DEVICE` | — | `0` | Logical CUDA device |
| `RAP_PHYSICAL_GPU_ID` | — | `CPU_OR_UNDECLARED` | Label in records only |
| `RAP_GPU_VERIFY_VERBOSE` | `rap.gpu.verifyVerbose` | `false` | Verbose SI parity checks |
| `RAP_GPU_PREPROCESS` | `rap.gpu.preprocess` | `true` | CUDA preprocessing stage |
| `RAP_GPU_DCT` | `rap.gpu.dct` | `true` | CUDA DCT stage |
| `RAP_GPU_CANONICAL_LUMA` | `rap.gpu.canonical.luma` | `true` | CUDA reference-luma stage |
| `RAP_GPU_CANDIDATE_SORT` | `rap.gpu.candidate.sort` | `true` | CUDA candidate sorting |
| `RAP_GPU_REDUCTIONS` | `rap.gpu.reductions` | `true` | CUDA statistical reductions |
| `RAP_GPU_CRYPTO` | `rap.gpu.crypto` | `true` | CUDA HMAC ordering |
| `RAP_GPU_BALANCE_MEDIAN` | `rap.gpu.balance.median` | `true` | CUDA balance median |
| `RAP_GPU_BALANCE_PLAN` | `rap.gpu.balance.plan` | `true` | CUDA balance plan |
| — | `thesis.rap.verboseBalanceAttempts` | `false` | Print every balance attempt (debugging) |
| `JAVA_OPTS` | — | `-Djava.awt.headless=true` | JVM arguments for `run.sh` (split on spaces) |
| `RAP_JAR` | — | `build/rap-uniward-<VERSION>.jar` | JAR used by `run.sh` |

---

## 5. Batch wrapper (`scripts/batch.sh`, configured only by environment)

| Variable | Default | CLI option |
|---|---|---|
| `RAP_ENC_KEY`, `RAP_XOR_KEY`, `RAP_STC_KEY` | required | keys (by name) |
| `INPUT_DIR`, `MSG_DIR`, `OUTPUT_DIR` | `input`, `msg`, `output` | `--pngDir`, `--msgDir`, `--outDir` |
| `GEOMETRIES` | `ALL_GEOMETRY` | `--geometryMode` |
| `STC_HEIGHT` | `10` | `--stcHeight` |
| `WORKERS` | `auto` | `--workers` |
| `THREAD_MODE` | `virtual` | `--threadMode` |
| `CPU_SLOTS` | `nproc` | `--cpuSlots` |
| `CARRIER_PARALLELISM` | `CPU_SLOTS` | `--carrierParallelism` |
| `CPU_AFFINITY` | unset | `taskset -c` + `--cpuAffinity` |
| `RECURSIVE`, `RESUME`, `CONTINUE_ON_ERROR` | `true`, `false`, `true` | same names |
| `START_INDEX` | `1` | `--startIndex` |
| `PAIR_MODULO`, `PAIR_REMAINDER` | `1`, `0` | sharding |
| `SHARD_UNIT` | `IMAGE` | `--shardUnit` |
| `MANIFEST` | `…/batch_v<VERSION>_<time>_<R>_<pid>.csv` | `--manifest` |
| `MESSAGE_EXTENSION` | `.msg` | `--messageExtension` |
| `ONLY_MESSAGE_NAME` | unset | `--onlyMessageName` |
| `AUDIT_ENABLED`, `AUDIT_MODE`, `AUDIT_PROFILE` | `true`, `RESULT_ONLY`, `THESIS` | audit options |
| `DELETE_JPEGS_AFTER_EVALUATION` | `false` | `--deleteJpegsAfterEvaluation` |
| `RAP_BACKEND` | `CPU` | process backend |
| `RAP_REPORT_DIR` | `results/v<VERSION>` | report root |

`config/cpu.env.example` is a template for these (copy to `config/local.env`, then `source` it).

## 6. Multi-GPU and background control

| Variable | Default | Meaning |
|---|---|---|
| `GPU_IDS` | `0` | Distinct physical GPU IDs, comma-separated |
| `RAP_BACKEND` | `CUDA` | `CUDA` or `HIP` for `scripts/multi-gpu.sh` |
| `SHARD_CPU_SLOTS` | host CPUs / GPUs | CPU slots per shard |
| `RAP_FAILOVER_POLICY` | `NONE` | `NONE`, `CPU`, `GPU_THEN_CPU` |
| `RUN_ROOT` | `results/v<VERSION>/multi_gpu_<time>_<pid>` | New folder per invocation |
| `RAP_ALLOW_INCOMPLETE_MERGE` | `false` | Merge a deliberately partial set |
| `CONTROL_DIR` | `logs/background` | `scripts/background.sh start|status|tail|stop`; log `batch_v<VERSION>_<time>.log` |
| `LINES` | `100` | Lines shown by `tail` |

Multi-GPU requires `START_INDEX=1` and `DELETE_JPEGS_AFTER_EVALUATION=false`.

## 7. Tools

| Command | Flags | Purpose |
|---|---|---|
| `./test.sh` | passes flags to `run_cpu_tests.py` | Repository checks, Python, native and Java tests |
| `python3 tools/check_repository.py` | — | Layout, executable bits, JNI names, VERSION = APPLICATION_VERSION |
| `python3 tools/run_cpu_tests.py` | `--output FILE`, `--require-no-skips` | Java test programs |
| `python3 tools/check_messages.py` | `--dir`, `--expected`, `--warn-only` | Messages against the historical SHA-256 list (new) |
| `python3 tools/write_sha256sums.py` | `--check` | Rewrite or check `SHA256SUMS` (new) |
| `python3 tools/paper_numbers.py` | `--audit FILE` (required), `--out DIR` (`results/paper_numbers`), `--bootstrap N` (5000), `--seed N` (20261208), `--exclude-message ID` (repeatable) | Paper tables from the selected audit (new) |
| `python3 tools/check_thesis.py` | `--thesis-dir`, `--evidence-dir` (required), `--out` | LaTeX/evidence reconciliation |
| `python3 tools/merge_manifests.py` | (used by multi-GPU) | Merge shard manifests |
| `scripts/background.sh` | `start`, `status`, `tail`, `stop` | Detached batch control |

## 8. Detection study (`detection/`, Python package `rapdet` 1.1.0.0)

### Configuration keys (`study.json`)

| Key | Default | Meaning |
|---|---|---|
| `repo` | required | Folder of this source tree (built) |
| `images` | required | Folder of source PNGs (all `*.png`) |
| `messages` | required | Folder of the 15 `.msg` files (+ `expected_messages.csv`) |
| `work` | required | Output folder (manifests, features, results) |
| `geometries` | all seven | Geometries for the operating point and its plausibility check |
| `sweep_geometries` | `null` (= `geometries`) | Geometries for the fixed-QF payload sweep |
| `adaptive` | `true` | Run the operating point (thesis messages, profile B, adaptive QF) |
| `adaptive_qf_range` | `[75, 100]` | Adaptive search range; other ranges are labelled `adaptive<lo>to<hi>` |
| `qfs` | `[75, 95]` | Fixed QFs for the sweep (75–100; `[]` = no sweep) |
| `payloads` | `[0.01, 0.02, 0.05]` | Sweep payloads in bpnzAC; `"op"` adds the thesis messages at fixed QF |
| `methods` | `rap, juniward, uerd, siuniward, juniward_band` | `rap` is required |
| `features` | `["dctr"]` | Any of `dctr`, `gfr` (QF 75/95), `jrm`, `rjca` (QF 100) |
| `reference_check` | `true` | Ordinary libjpeg encoding of each cover's PNG, for cover plausibility |
| `workers` | `2` | Parallel images (pipeline) and trainings (classify) |
| `rap_backend` | `CPU` | `RAP_BACKEND` for embedder calls |
| `java_opts` | `-Djava.awt.headless=true -Xmx3g` | JVM options per embedder call |
| `keep_jpegs` | `false` | Keep every cover and stego under `work/jpegs/` (large) |
| `rap_band` | `[16, 47]` | Zig-zag ranks of RAP-UNIWARD's band (for `juniward_band`) |
| `seed` | `20261208` | Seeds messages and baseline simulators |
| `splits` | `10` | Random 50/50 splits by source image |
| `min_images` | `20` | Fewer matched images than this: setting skipped |
| `fld` | `{"d_sub": "automatic", "L": "automatic", "max_base_learners": 500}` | FLD ensemble settings |

Changing any of `geometries`, `sweep_geometries`, `qfs`, `payloads`, `methods`, `features`,
`adaptive`, `adaptive_qf_range`, `reference_check`, `rap_band`, `seed` changes the configuration
hash; finished images are then recomputed, not mixed.

### Command-line flags

| Command | Flags |
|---|---|
| `python -m rapdet.pipeline` | `--config FILE` (required), `--workers N`, `--limit N`, `--ids FILE` |
| `python -m rapdet.classify` | `--config FILE` (required), `--feature dctr|gfr|jrm|rjca`, `--splits N`, `--setting KEY` (repeatable), `--workers N` |
| `python -m rapdet.report` | `--config FILE` (required) |

Setting keys: `g<geometry>_adaptive_op` (operating point), `g<geometry>_q<QF>_r<X>` (sweep),
`g<geometry>_q<QF>_op` (thesis messages at a fixed QF), `<group>_reference` (plausibility).
