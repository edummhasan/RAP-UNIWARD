"""Calls into the RAP-UNIWARD command-line application."""
from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import time
from pathlib import Path

UNENCODABLE_EXIT = 3

_RESULT = re.compile(r"GEOMETRY_RESULT geometry=(\S+) selected_qf=(\S+) verified_output=(\S+)")
_FINAL = re.compile(r"FINAL_QF_STATE .*?status=(\S+) payload_bits=(\S+)")


def _env(cfg: dict, report_dir: Path, *, custom_qf: bool, balance_profile: str | None) -> dict:
    env = dict(os.environ)
    env["RAP_BACKEND"] = cfg.get("rap_backend", "CPU")
    env["RAP_TRUE_PARALLEL_CACHE"] = "false"
    env["RAP_REPORT_DIR"] = str(report_dir)
    env["JAVA_OPTS"] = cfg.get("java_opts", "-Djava.awt.headless=true")
    env.pop("RAP_STUDY_ALLOW_FIXED_QF", None)
    if custom_qf:
        env["RAP_ALLOW_CUSTOM_QF_RANGE"] = "true"
    else:
        env.pop("RAP_ALLOW_CUSTOM_QF_RANGE", None)
    if balance_profile:
        env["RAP_BALANCE_PROFILE"] = balance_profile
    else:
        env.pop("RAP_BALANCE_PROFILE", None)
    # Keys only need to exist for the duration of one embed; the embedder
    # verifies extraction with them before it accepts an output.
    for k in ("RAP_ENC_KEY", "RAP_XOR_KEY", "RAP_STC_KEY"):
        env[k] = secrets.token_hex(32)
    return env


def _run(cfg: dict, args: list[str], env: dict, timeout: int) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(Path(cfg["repo"]) / "run.sh"), *args],
        cwd=cfg["repo"], env=env, capture_output=True, text=True, timeout=timeout,
    )


def export_reference(cfg, png, out, qf, geometry, precover_dir, report_dir) -> dict:
    env = _env(cfg, report_dir, custom_qf=False, balance_profile=None)
    args = ["export-reference", "--png", str(png), "--out", str(out), "--qf", str(qf),
            "--geometryMode", str(geometry)]
    if precover_dir is not None:
        args += ["--precoverDir", str(precover_dir)]
    t = time.time()
    p = _run(cfg, args, env, timeout=1800)
    res = {"seconds": round(time.time() - t, 2), "exit": p.returncode}
    if p.returncode == UNENCODABLE_EXIT:
        res["status"] = "UNENCODABLE"
    elif p.returncode != 0 or not Path(out).exists():
        res["status"] = "ERROR"
        res["log_tail"] = (p.stdout + p.stderr)[-1500:]
    else:
        res["status"] = "OK"
        sidecar = Path(out).with_name(Path(out).stem + ".reference.json")
        res["reference"] = json.loads(sidecar.read_text())
    return res


def embed(cfg, png, message, out, geometry, report_dir, *, qf=None, qf_range=(75, 100),
          balance_profile="B") -> dict:
    """qf=None runs the adaptive search over qf_range (75-100 = the conformance search);
    an int fixes the QF."""
    if qf is not None:
        lo = hi = int(qf)
    else:
        lo, hi = int(qf_range[0]), int(qf_range[1])
    custom = (lo, hi) != (75, 100)
    env = _env(cfg, report_dir, custom_qf=custom, balance_profile=balance_profile)
    args = ["embed", "--png", str(png), "--msgFile", str(message), "--out", str(out),
            "--geometryMode", str(geometry),
            "--encKeyEnv", "RAP_ENC_KEY", "--xorKeyEnv", "RAP_XOR_KEY", "--stcKeyEnv", "RAP_STC_KEY",
            "--auditEnabled", "true", "--auditMode", "RESULT_ONLY"]
    if custom:
        args += ["--minQf", str(lo), "--maxQf", str(hi)]
    t = time.time()
    p = _run(cfg, args, env, timeout=6 * 3600)
    text = p.stdout + p.stderr
    res = {"seconds": round(time.time() - t, 2), "exit": p.returncode,
           "balance_profile": balance_profile}
    m = _RESULT.findall(text)
    f = _FINAL.findall(text)
    if f:
        res["final_status"], bits = f[-1]
        res["payload_bits"] = int(bits) if bits.isdigit() else None
    if m:
        _, sel, ok = m[-1]
        res["selected_qf"] = int(sel) if sel.isdigit() else None
        verified = ok == "true"
    else:
        verified = False
    no_qf = ("NO_VERIFIED_QF" in text
             or "no verified output was found" in text
             or (m and not verified))
    if p.returncode == 0 and verified and Path(out).exists():
        res["status"] = "OK"
    elif no_qf:
        # The embedder searched its QF(s) and rejected every candidate
        # (for example the zero-count balance bound); not a software fault.
        res["status"] = "INFEASIBLE"
    else:
        res["status"] = "ERROR"
        res["log_tail"] = text[-1500:]
    return res
