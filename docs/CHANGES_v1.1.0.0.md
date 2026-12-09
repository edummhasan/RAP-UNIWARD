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
