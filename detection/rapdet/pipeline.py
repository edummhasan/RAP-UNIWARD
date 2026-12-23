"""Stage 1: covers, stegos and features, one source image per job.

    python -m rapdet.pipeline --config study.json [--workers N] [--limit N] [--ids ids.txt]

Each job writes work/features/<feature>/<image>.npz and, last,
work/manifest/<image>.json. A job whose manifest exists with the same
configuration hash is skipped, so an interrupted run can simply be restarted.
"""
from __future__ import annotations

import os

for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_v, "1")

import argparse  # noqa: E402
import json  # noqa: E402
import multiprocessing as mp  # noqa: E402
import shutil  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402
import traceback  # noqa: E402
from pathlib import Path  # noqa: E402

import numpy as np  # noqa: E402

from . import baselines, features, jpegtools, rap  # noqa: E402
from . import __version__ as RAPDET_VERSION  # noqa: E402
from .common import (RAP_FRAMING_BITS, adaptive_tag, app_version, config_hash,  # noqa: E402
                     list_images, list_messages, load_config, seed_for, setting_key, work_paths)


def _extract(cfg, jp, qf, store, key, timings):
    for f in cfg["features"]:
        if f == "gfr" and qf not in features.GFR_STEPS:
            continue
        if f == "rjca" and qf != 100:
            continue
        t = time.time()
        store[f][key] = features.EXTRACTORS[f](jp, qf)
        timings[f] = timings.get(f, 0.0) + time.time() - t


def _payload_message(cfg, tmp: Path, image_id, skey, nz, p) -> Path:
    bits_target = float(p) * nz
    nbytes = max(1, int(round((bits_target - RAP_FRAMING_BITS) / 8)))
    rng = np.random.default_rng(seed_for(cfg["seed"], image_id, skey, "message"))
    path = tmp / f"{skey}.msg"
    path.write_bytes(rng.integers(0, 256, size=nbytes, dtype=np.uint8).tobytes())
    return path


def process_image(job) -> dict:
    idx, image_id, cfg = job
    P = work_paths(cfg)
    chash = config_hash(cfg)
    man_path = P["manifest"] / f"{image_id}.json"
    if man_path.exists():
        try:
            old = json.loads(man_path.read_text())
            if old.get("config_hash") == chash and old.get("complete"):
                return {"image": image_id, "skipped": True}
        except json.JSONDecodeError:
            pass
    t0 = time.time()
    tmp = P["tmp"] / image_id
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    report_dir = tmp / "rap_reports"
    keep = bool(cfg["keep_jpegs"])
    jdir = (P["jpegs"] / image_id) if keep else (tmp / "jpegs")
    jdir.mkdir(parents=True, exist_ok=True)
    png = Path(cfg["images"]) / f"{image_id}.png"
    msgs = list_messages(cfg["messages"])
    op_msg = msgs[idx % len(msgs)]
    methods = cfg["methods"]
    store = {f: {} for f in cfg["features"]}
    records, timings = [], {}

    def rec(**kw):
        records.append(kw)

    sweep_geoms = cfg.get("sweep_geometries") or cfg["geometries"]
    settings = [(g, q) for g in sweep_geoms for q in cfg["qfs"]]
    atag = adaptive_tag(cfg)
    if cfg["adaptive"]:
        settings += [(g, atag) for g in cfg["geometries"]]

    for g, q in settings:
        is_adaptive = isinstance(q, str)
        qtag = q if is_adaptive else f"q{q}"
        group = f"g{g}_{qtag}"
        adaptive_rap = None
        if is_adaptive:
            skey = setting_key(g, q, "op")
            stego = jdir / f"{skey}__rap.jpg"
            r = rap.embed(cfg, png, op_msg, stego, g, report_dir, qf=None,
                          qf_range=tuple(cfg["adaptive_qf_range"]), balance_profile="B")
            timings["rap"] = timings.get("rap", 0.0) + r["seconds"]
            if r["status"] != "OK":
                rec(setting=skey, method="cover", status="NO_COVER", reason="adaptive RAP found no QF in range")
                for m in methods:
                    rec(setting=skey, method=m, status=r["status"] if m == "rap" else "NO_COVER",
                        bits=r.get("payload_bits"), seconds=r["seconds"] if m == "rap" else None)
                continue
            qf = r["selected_qf"]
            adaptive_rap = (stego, r)
            payloads = ["op"]
        else:
            qf = int(q)
            payloads = cfg["payloads"]

        cover = jdir / f"{group}__cover.jpg"
        need_pre = "siuniward" in methods
        pre_dir = tmp / "pre" if need_pre else None
        ex = rap.export_reference(cfg, png, cover, qf, g, pre_dir, report_dir)
        timings["cover"] = timings.get("cover", 0.0) + ex["seconds"]
        if ex["status"] != "OK":
            for p in payloads:
                skey = setting_key(g, q, p)
                rec(setting=skey, method="cover", status=ex["status"], qf=qf,
                    error=ex.get("log_tail", "")[-400:])
                for m in methods:
                    extra = {}
                    if m == "rap" and adaptive_rap is not None:
                        extra = {"rap_status": adaptive_rap[1]["status"],
                                 "selected_qf": adaptive_rap[1].get("selected_qf")}
                    rec(setting=skey, method=m, status="NO_COVER", qf=qf, **extra)
            continue
        jp_cover = jpegtools.read(cover)
        nz = jpegtools.nzac(jp_cover)
        cover_geometry = jpegtools.header_geometry(jp_cover)
        precover = None
        if need_pre:
            precover = [np.load(pth) for pth in ex["reference"]["precover"]]
        cover_costs = baselines.Cover(jp_cover, precover)
        _extract(cfg, jp_cover, qf, store, f"{group}__cover", timings)
        if cfg.get("reference_check", True):
            lj = jdir / f"{group}__libjpeg.jpg"
            try:
                jpegtools.write_libjpeg(png, lj, qf, g)
                jp_lj = jpegtools.read(lj)
                same_qt = all(np.array_equal(a[2], b[2]) for a, b in
                              zip(jpegtools.channels(jp_lj), jpegtools.channels(jp_cover)))
                _extract(cfg, jp_lj, qf, store, f"{group}__libjpeg", timings)
                rec(setting=f"{group}_reference", method="libjpeg", status="OK", qf=qf,
                    same_quant_tables=bool(same_qt))
            except Exception as e:  # noqa: BLE001
                rec(setting=f"{group}_reference", method="libjpeg", status="ERROR", qf=qf,
                    error=repr(e)[:400])
            if not keep and lj.exists():
                lj.unlink()

        for p in payloads:
            skey = setting_key(g, q, p)
            rec(setting=skey, method="cover", status="OK", qf=qf, nzac=nz,
                cover_sha256=ex["reference"]["cover_sha256"],
                header_geometry=cover_geometry, geometry_ok=cover_geometry == str(g))
            # ---- RAP-UNIWARD ------------------------------------------------
            if adaptive_rap is not None:
                stego, r = adaptive_rap
                msg = op_msg
            else:
                if p == "op":
                    msg, profile = op_msg, "B"
                else:
                    msg, profile = _payload_message(cfg, tmp, image_id, skey, nz, p), "U"
                stego = jdir / f"{skey}__rap.jpg"
                r = rap.embed(cfg, png, msg, stego, g, report_dir, qf=qf, balance_profile=profile)
                timings["rap"] = timings.get("rap", 0.0) + r["seconds"]
            bits = r.get("payload_bits") or (8 * msg.stat().st_size + RAP_FRAMING_BITS)
            entry = dict(setting=skey, method="rap", status=r["status"], qf=qf, bits=bits,
                         message=msg.name, message_bytes=msg.stat().st_size,
                         balance_profile=r.get("balance_profile"),
                         final_status=r.get("final_status"), seconds=r["seconds"])
            if r["status"] == "OK":
                try:
                    ch = jpegtools.count_changes(cover, stego)
                    entry.update(changes=ch["changes"], changes_Y=ch["Y"],
                                 changes_Cb=ch["Cb"], changes_Cr=ch["Cr"])
                    jp_rap = jpegtools.read(stego)
                    entry.update(header_geometry=jpegtools.header_geometry(jp_rap))
                    if entry["header_geometry"] != str(g):
                        raise RuntimeError(f"stego header geometry {entry['header_geometry']} != {g}")
                    _extract(cfg, jp_rap, qf, store, f"{skey}__rap", timings)
                except Exception as e:  # noqa: BLE001
                    entry.update(status="ERROR", error=repr(e))
            elif "log_tail" in r:
                entry["error"] = r["log_tail"][-400:]
            rec(**entry)
            if not keep and stego.exists():
                stego.unlink()
            # ---- baselines at the same number of bits ------------------------
            for m in methods:
                if m == "rap":
                    continue
                t = time.time()
                out = jdir / f"{skey}__{m}.jpg"
                try:
                    deltas = baselines.EMBEDDERS[m](
                        cover_costs, bits, seed_for(cfg["seed"], image_id, skey, m),
                        band=tuple(cfg["rap_band"]))
                    w = jpegtools.write_like(cover, deltas, out)
                    secs = time.time() - t
                    jp_m = jpegtools.read(out)
                    hg = jpegtools.header_geometry(jp_m)
                    if hg != str(g):
                        raise RuntimeError(f"stego header geometry {hg} != {g}")
                    _extract(cfg, jp_m, qf, store, f"{skey}__{m}", timings)
                    rec(setting=skey, method=m, status="OK", qf=qf, bits=bits, header_geometry=hg,
                        changes=w["changes"],
                        changes_Y=int(np.count_nonzero(deltas[0])),
                        changes_Cb=int(np.count_nonzero(deltas[1])),
                        changes_Cr=int(np.count_nonzero(deltas[2])),
                        seconds=round(secs, 2))
                except baselines.Infeasible as e:
                    rec(setting=skey, method=m, status="INFEASIBLE", qf=qf, bits=bits,
                        error=str(e)[:400])
                except Exception as e:  # noqa: BLE001
                    rec(setting=skey, method=m, status="ERROR", qf=qf, bits=bits,
                        error=repr(e)[:400])
                timings[m] = timings.get(m, 0.0) + time.time() - t
                if not keep and out.exists():
                    out.unlink()
        if not keep and cover.exists():
            cover.unlink()
        if pre_dir is not None:
            shutil.rmtree(pre_dir, ignore_errors=True)

    for f, arrays in store.items():
        d = P["features"] / f
        d.mkdir(parents=True, exist_ok=True)
        part = d / f"{image_id}.partial.npz"
        np.savez(part, **arrays)
        part.replace(d / f"{image_id}.npz")
    manifest = {
        "image": image_id, "index": idx, "config_hash": chash, "op_message": op_msg.name,
        "application_version": cfg.get("_application_version", "unknown"),
        "rapdet_version": RAPDET_VERSION,
        "records": records, "timings_seconds": {k: round(v, 2) for k, v in timings.items()},
        "seconds": round(time.time() - t0, 2), "complete": True,
    }
    part = man_path.with_suffix(".partial.json")
    part.write_text(json.dumps(manifest, indent=1))
    part.replace(man_path)
    shutil.rmtree(tmp, ignore_errors=True)
    return {"image": image_id, "skipped": False, "seconds": manifest["seconds"],
            "ok": sum(r["status"] == "OK" for r in records), "records": len(records)}


def _safe(job):
    try:
        return process_image(job)
    except Exception:  # noqa: BLE001
        return {"image": job[1], "error": traceback.format_exc()[-2000:]}


def _message_warnings(messages_dir: str) -> list[str]:
    """Compare the messages with expected_messages.csv when it is present."""
    import csv
    import hashlib
    exp = Path(messages_dir) / "expected_messages.csv"
    if not exp.exists():
        return []
    out = []
    with open(exp, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            p = Path(messages_dir) / f"{r['message_id_text']}.msg"
            if not p.exists():
                out.append(f"{p.name} missing")
            elif hashlib.sha256(p.read_bytes()).hexdigest() != r["message_sha256"]:
                out.append(f"{p.name} differs from the historical message "
                           f"({p.stat().st_size} bytes, expected {r['raw_bytes']})")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", required=True)
    ap.add_argument("--workers", type=int)
    ap.add_argument("--limit", type=int, help="process only the first N images (pilot)")
    ap.add_argument("--ids", help="file with one image id per line")
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    work_paths(cfg)
    ids = list_images(cfg["images"])
    index = {iid: i for i, iid in enumerate(ids)}
    if a.ids:
        wanted = [line.strip() for line in Path(a.ids).read_text().splitlines() if line.strip()]
        ids = [i for i in wanted if i in index]
    if a.limit:
        ids = ids[: a.limit]
    workers = a.workers or cfg["workers"]
    cfg["_application_version"] = app_version(cfg["repo"])
    print(f"RAP-UNIWARD {cfg['_application_version']} / rapdet {RAPDET_VERSION}", flush=True)
    if cfg["_application_version"] != RAPDET_VERSION:
        print(f"WARNING version mismatch: application {cfg['_application_version']}, "
              f"rapdet {RAPDET_VERSION}; rebuild the application from this source tree", flush=True)
    for w in _message_warnings(cfg["messages"]):
        print(f"WARNING message check: {w}", flush=True)
    jobs = [(index[i], i, cfg) for i in ids]
    print(f"{len(jobs)} images, {workers} workers, config {config_hash(cfg)}", flush=True)
    t0, done, errors = time.time(), 0, 0
    with mp.get_context("spawn").Pool(workers) as pool:
        for res in pool.imap_unordered(_safe, jobs):
            done += 1
            if "error" in res:
                errors += 1
                print(f"[{done}/{len(jobs)}] {res['image']} FAILED\n{res['error']}", flush=True)
            elif res.get("skipped"):
                print(f"[{done}/{len(jobs)}] {res['image']} already complete", flush=True)
            else:
                el = time.time() - t0
                print(f"[{done}/{len(jobs)}] {res['image']} {res['seconds']:.0f}s "
                      f"ok={res['ok']}/{res['records']} elapsed={el/60:.1f}min", flush=True)
    print(f"finished: {done} images, {errors} job errors, {(time.time()-t0)/60:.1f} min")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
