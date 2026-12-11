# Detection study for RAP-UNIWARD 1.1.0.0

This folder tests whether a warden can tell RAP-UNIWARD outputs from ordinary JPEGs, and
compares RAP-UNIWARD under matched conditions with J-UNIWARD, UERD and SI-UNIWARD. It is the
experiment the journal paper needs and the thesis leaves out of scope.

## Threat model

* The **warden holds only the transmitted JPEG.** It has no keys, no reference PNG and no
  reference JPEG of that image. Only sender and receiver share the PNG.
* The warden can read the JPEG header: chroma geometry and quantization tables. **The
  geometry is therefore analysed for every image:** the pipeline reads it from each file's
  header, checks it, and trains and reports a separate detector for each of the seven geometries.
* Following Kerckhoffs' principle, the warden knows the embedding algorithm and can make its
  own training covers and stegos from **other** images of the same source. Training and test
  images never overlap (splits by source image).
* The warden with the PNG (a known-cover attack) is out of scope: with the PNG the changes can
  be located directly, as the thesis states.

## What was added to the application

| Change | File | Why |
|---|---|---|
| `export-reference` command | `src/main/java/thesis/rap/app/ReferenceExport.java`, dispatch in `RapUniward.java` | Writes the embedder's own canonical reference JPEG (the cover) at one QF and geometry, plus the unrounded DCT coefficients that SI-UNIWARD needs. A RAP-UNIWARD stego made at the same QF and geometry differs from this cover only in Cb/Cr zig-zag ranks 16–47, by ±1. |
| `RAP_ALLOW_CUSTOM_QF_RANGE=true` | `RapUniward.qfRange` | Accepts `--minQf A --maxQf B` with 75 ≤ A ≤ B ≤ 100: one fixed QF (A = B) for the matched study, or a capped search such as 75–95. Without the variable the conformance rule (75–100 only) is unchanged. `RAP_STUDY_ALLOW_FIXED_QF=true` still allows A = B only. |

Existing switches used by the study: `RAP_BALANCE_PROFILE` (`B` = thesis default, |ΔH0| ≤ 4;
`U` = zero-count balance off; `S` = strict) and `RAP_REPORT_DIR`.

## Design

* **Covers.** Your PNG sources at full size, turned into JPEG by `export-reference`. Full size is
  required: on 512×512 crops the default balance profile could not embed even a 77-byte message
  at any QF from 75 to 95.
* **Geometries.** `geometries` (default: all seven) are used for the operating point. The fixed-QF
  payload sweep, an ablation, runs on `sweep_geometries` (example: 4:2:0 and 4:4:4; `null` = all seven).
* **Operating point** (setting key `g<geometry>_adaptive_op`). The thesis configuration: message
  `i mod 15` from `dataset/messages`, balance profile B, conformance QF search 75–100. The cover and
  all baselines use the QF that RAP-UNIWARD selected for that image and geometry. In the pilot,
  fixing the QF at 75 for these messages let RAP-UNIWARD embed in only 1 of 10 images, so the
  operating point is studied with the adaptive search. `adaptive_qf_range: [75, 95]` tests a
  capped search (key `g<geometry>_adaptive75to95_op`).
* **Payload sweep** (`g<geometry>_q<QF>_r<X>`). X bits per nonzero AC coefficient (bpnzAC, all
  three channels) at a fixed QF. Profile B could not carry these sizes in tests (it failed from
  120 bytes upward on a full-size image), so RAP-UNIWARD runs with profile **U** here. Report these
  rows as an ablation (“RAP-UNIWARD without zero-count balance”), not as the thesis configuration.
* **Methods** (all embed the same number of bits as RAP-UNIWARD's framed payload in that pair):
  * `rap` – the real embedder (real STC coding, authenticated self-check).
  * `juniward`, `uerd` – conseal implementations, costs pooled over Y, Cb and Cr, optimal-coding simulation.
  * `siuniward` – side-informed J-UNIWARD using the exported unrounded coefficients: binary,
    toward the unrounded value, cost (1 − 2|e|)·ρ_J; coefficients with e = 0 are not changed.
    This is our implementation; check it against the original authors' code if you have it.
  * `juniward_band` – J-UNIWARD costs, but only RAP-UNIWARD's carriers (Cb/Cr ranks 16–47) may
    change. This separates the effect of RAP-UNIWARD's cost model from the effect of its band.
* **Features.** DCTR (default), GFR (QF 75/95 only) or JRM, computed separately on Y, Cb and Cr at
  native resolution and concatenated (3 × 8,000 = 24,000 dimensions for DCTR). `rjca` adds the
  reverse JPEG compatibility attack at QF 100.
* **Cover plausibility** (`reference_check`). For every cover, the same PNG is also encoded by
  ordinary libjpeg (integer samples, IJG tables) at the same QF and geometry. The classifier asks
  whether RAP-UNIWARD's reference JPEG, with no payload, can be told from that ordinary JPEG. A real
  warden compares against ordinary JPEGs, not against RAP covers. On one pilot image at QF 100,
  RAP-UNIWARD's reference cover had RJCA variance 0.082–0.083 per component (1/12 = 0.0833),
  against 0.065 for ordinary libjpeg and Pillow encodings of the same PNG. Check this at scale.
* **Classifier.** FLD ensemble (Kodovský et al.), via `sealwatch`, one per setting (so one per
  geometry). Only images for which every method produced a stego enter the comparison. 10 random
  50/50 splits by source image; P_E (error at the ensemble's threshold), AUC and TPR at 5 % FPR,
  mean ± SD.

## Running it

```bash
# 1. Build the application from this tree (writes build/rap-uniward-1.1.0.0.jar)
RAP_JAVA_RELEASE=21 RAP_BUILD_BACKEND=CPU ./build.sh
./run.sh --version                               # RAP-UNIWARD 1.1.0.0

# 2. Python environment
python3 -m venv ~/rapdet-venv && . ~/rapdet-venv/bin/activate
pip install -r detection/requirements.txt

# 3. Configure: copy, then set repo, images (your 3,550 PNGs), messages, work, workers
cp detection/config.example.json ~/study.json

# 4. Checks, a 20-image pilot, then the full run (resumable: rerun the same command)
export PYTHONPATH="$PWD/detection"
python detection/tests/test_classify_synthetic.py
python -m rapdet.pipeline --config ~/study.json --limit 20
python -m rapdet.pipeline --config ~/study.json

# 5. Detectors and report
python -m rapdet.classify --config ~/study.json --workers 8
python -m rapdet.report   --config ~/study.json
```

Outputs in `<work>/results/`, every name tagged with the release, for example
`feasibility_v1.1.0.0.csv`, `detection_dctr_v1.1.0.0.csv`, `detection_dctr_splits_v1.1.0.0.csv`,
`reference_check_dctr_v1.1.0.0.csv`, `detection_rjca_v1.1.0.0.csv` and `REPORT_v1.1.0.0.md`.
Per-image records, with the application and rapdet versions, are in `<work>/manifest/`.
All keys, flags and defaults are listed in `docs/PARAMETERS.md`.

## Expected run time

Measured in the pilot on a 2-vCPU cloud machine, two workers (8 December 2026): cover export
2.6 s, one fixed-QF RAP-UNIWARD embed 23.1 s, the four baselines for one payload 41.3 s,
per-channel DCTR 4.4 s per JPEG (4:2:0). With the historical mean adaptive search time of each
geometry (60–272 s), the estimates are:

| Configuration | Per image | 3,550 images | 2,000 images |
|---|---|---|---|
| Operating point, all 7 geometries, no sweep | 23 min | ≈ 1,360 worker-h | ≈ 770 worker-h |
| + sweep on 4:2:0 and 4:4:4 (example config) | 41 min | ≈ 2,430 worker-h | ≈ 1,370 worker-h |
| + sweep on all 7 geometries | 86 min | ≈ 5,100 worker-h | ≈ 2,870 worker-h |

Divide by the number of workers (for example 32 workers: ≈ 43 h, 76 h and 159 h for 3,550 images).
The sweep estimates use 4:2:0 timings; geometries with more chroma blocks take longer. The
classification stage adds 10 trainings per setting and method; use `--workers`. With
`"fld": {"d_sub": "automatic"}` each training searches its own subspace size, which is slow for
24,000-dimensional features; once the first setting has run you can fix the values it chose.

## Checks before the full run

* `PYTHONPATH=detection python detection/tests/test_classify_synthetic.py` — the classifier
  separates a shifted feature set (P_E 0) and not a noise-only one (P_E ≈ 0.5).
* `python3 tools/check_messages.py` — message 004 in the repository duplicates 003; restore the
  117-byte historical file (SHA-256 `e6330627…3fc4`) if you have it.
* Run the 20-image pilot and check `feasibility_v1.1.0.0.csv` (written by `rapdet.classify`;
  `scripts/lot.sh detect-pilot` prints it straight after the pilot): every baseline should be `ok` for
  every image; RAP-UNIWARD's `infeasible` counts are results, not faults. `REPORT_v1.1.0.0.md` lists
  how many files' header geometry disagreed with the requested one (should be 0).
