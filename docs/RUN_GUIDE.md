# Run guide — RAP-UNIWARD 1.1.0.0

From an unpacked source tree to the numbers for the journal paper, in order. Every option is
listed in [PARAMETERS.md](PARAMETERS.md); what changed and where is in
[CHANGES_v1.1.0.0.md](CHANGES_v1.1.0.0.md).

## 0. Prerequisites (Ubuntu 22.04/24.04)

```bash
sudo apt-get update
sudo apt-get install -y openjdk-21-jdk-headless g++ libjpeg-turbo8-dev python3 python3-venv git git-lfs
# optional GPU builds: CUDA toolkit (nvcc) or ROCm (hipcc)
```

## 1. Put the source in place

**From Git (recommended, keeps history):**

```bash
git clone https://github.com/edummhasan/rap-uniward.git && cd rap-uniward
git checkout -b release-1.1.0.0
git am /path/to/0001-RAP-UNIWARD-1.1.0.0.patch      # from the zip, folder patches/
```

**From the zip:** unzip `RAP-UNIWARD-1.1.0.0/` and `cd` into it (`unzip` keeps the executable bits).

## 2. Build, test and check

```bash
RAP_JAVA_RELEASE=21 RAP_BUILD_BACKEND=CPU ./build.sh       # build/rap-uniward-1.1.0.0.jar
./run.sh --version                                          # RAP-UNIWARD 1.1.0.0
./test.sh                                                   # 33 PASS, 2 SKIP_OR_PARTIAL on CPU
python3 tools/check_messages.py                             # fails until 004.msg is restored
```

Do not export `RAP_ALLOW_CUSTOM_QF_RANGE` or `RAP_STUDY_ALLOW_FIXED_QF` in the shell that runs
`test.sh`: the conformance self-test expects a narrowed QF range to be rejected.

**Message lots.** To run, check and package the experiments one lot of messages at a time
(`message_lot_1`, `message_lot_2`, …) with chosen CPU cores, memory and Java settings, use
`scripts/lot.sh`: see [LOTS.md](LOTS.md). Sections 3–6 describe the same steps by hand.

## 3. Inputs

* **Images.** Put the 3,550 normalized 24-bit RGB PNGs in one folder (for example
  `/data/rap/source_png`). The repository's `dataset/images` holds 99 of them as Git LFS objects
  (`git lfs pull` fetches them).
* **Messages.** `dataset/messages/001.msg … 015.msg`. Restore the historical 117-byte `004.msg`
  (SHA-256 `e6330627…3fc4`, listed in `dataset/messages/expected_messages.csv`); the file in the
  repository duplicates 003. If you cannot restore it, keep the copy and report the gap; the
  paper-numbers script gives the rate without 004 as a sensitivity check.

## 4. Re-run the thesis grid (3,550 × 15 × 7 = 372,750 conditions)

```bash
# keys: generate once, store them safely outside the repository, export before every session
export RAP_ENC_KEY="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
export RAP_XOR_KEY="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
export RAP_STC_KEY="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"

cp config/cpu.env.example config/local.env     # edit INPUT_DIR, MSG_DIR, OUTPUT_DIR, CPU_SLOTS …
source config/local.env
export INPUT_DIR=/data/rap/source_png MSG_DIR=$PWD/dataset/messages OUTPUT_DIR=/data/rap/output_v1.1.0.0

scripts/background.sh start        # detached; log: logs/background/batch_v1.1.0.0_<time>.log
scripts/background.sh status       # or: tail | stop
```

* Records go to `results/v1.1.0.0/` (the wrapper's default `RAP_REPORT_DIR`):
  `audit_final_qf.csv` (one row per executed condition, `application_version` = `1.1.0.0`) and
  `batch_manifests/batch_v1.1.0.0_*.csv`. Nothing is appended to the historical records.
* **Several machines:** give each machine the same keys and inputs and its own shard:
  `PAIR_MODULO=<machines> PAIR_REMAINDER=<0…machines-1> SHARD_UNIT=IMAGE`.
* **GPUs:** `RAP_BACKEND=CUDA GPU_IDS=0,1,2,3 scripts/multi-gpu.sh` (one process per GPU; records
  under `results/v1.1.0.0/multi_gpu_<time>_<pid>/`).
* **Interrupted:** run again with `RESUME=true`; outputs with a matching `.verified` sidecar are kept.
  Sidecars written by 1.0.0.1 do not match 1.1.0.0, so old outputs are rebuilt, not reused.
* **Time:** the historical grid averaged 123 s per condition (60 s for 4:1:0, 272 s for 4:4:4),
  about 12,700 single-worker hours in total. Plan the number of machines from that.

After the run:

```bash
pip install duckdb pandas numpy
python3 tools/paper_numbers.py --audit results/v1.1.0.0/audit_final_qf.csv --dedupe latest \
    --out results/v1.1.0.0/paper_numbers
```

Compare `results/v1.1.0.0/paper_numbers/SUMMARY.md` with the historical numbers (next section).

## 5. Historical numbers from the deposited audit

```bash
git lfs pull --include dataset/runtime-log-data/01_SELECTED_AUDIT.csv     # 1.89 GB
python3 tools/paper_numbers.py --audit dataset/runtime-log-data/01_SELECTED_AUDIT.csv \
    --out results/paper_numbers_historical
```

On 8 December 2026 this reproduced: 368,056 of 372,750 verified (98.7407 %); first passing QF 75
for 72,299 (19.6435 %); 98.8022 % without message 004; mean PSNR 56.65 dB (reference JPEG) and
36.14 dB (PNG); 1,335 images with at least one failure and 6 with none verified; 4:4:4 vs 4:4:0
completion difference −0.3230 pp (95 % source-cluster CI −0.4601 to −0.1953; Bonferroni-adjusted
for 21 pairs −0.5484 to −0.1161) and +3.8662 dB PSNR against each geometry's own reference.
The file also has all 21 geometry pairs, per-geometry rates with CIs, and per-message rates.

## 6. Detection study (warden sees only the stego JPEG)

```bash
python3 -m venv ~/rapdet-venv && . ~/rapdet-venv/bin/activate
pip install -r detection/requirements.txt
cp detection/config.example.json ~/study.json      # set repo, images, messages, work, workers
export PYTHONPATH="$PWD/detection"
python detection/tests/test_classify_synthetic.py
python -m rapdet.pipeline --config ~/study.json --limit 20      # pilot (then classify writes feasibility_v1.1.0.0.csv)
python -m rapdet.pipeline --config ~/study.json                 # full run, resumable
python -m rapdet.classify --config ~/study.json --workers 8
python -m rapdet.report   --config ~/study.json                 # <work>/results/REPORT_v1.1.0.0.md
```

The threat model, design, outputs and run-time table are in `detection/README.md`. The default
configuration analyses all seven geometries at the thesis operating point; the fixed-QF payload
sweep runs on `sweep_geometries`.

## 7. Release 1.1.0.0

```bash
python3 tools/write_sha256sums.py           # rewrite SHA256SUMS for this tree
python3 tools/check_repository.py           # PASS
git add -A && git commit -m "RAP-UNIWARD 1.1.0.0"
git tag -a v1.1.0.0 -m "RAP-UNIWARD 1.1.0.0: detection study, study QF switches, release tags"
git push origin HEAD --tags
```

Archive the tagged release (for example with Zenodo) and cite its DOI in the paper's data
statement, together with the historical build 14.2.1-r2 and release 1.0.0.1.

## 8. What to send back for the paper

* `results/v1.1.0.0/paper_numbers/` (re-run) and `results/paper_numbers_historical/`
* `<work>/results/*_v1.1.0.0.*` from the detection study, and one or two manifests from `<work>/manifest/`
* The console log of the 20-image detection pilot (it prints the time per image)
