#!/usr/bin/env python3
"""Live A/B benchmark & W2-1 / O-02 / B5 policy-control harness for patched nanoda_bin.

Accepts explicit --export label=path arguments (no hardcoded workstation paths),
uses unconditional RuntimeError checks (safe under `python -O`), drains pipes concurrently
with timeouts, declares Win32 FFI prototypes explicitly, and runs a 4-control paired
schema-valid axiom-policy suite (RAM/Disk x permitted/forbidden) alongside optional
unpatched upstream baseline comparison.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import platform
import subprocess
import tempfile
import threading
import time
from ctypes import wintypes
from pathlib import Path

IS_WIN = platform.system() == "Windows"
IS_LINUX = platform.system() == "Linux"


def detect_linux_fstype(path: Path) -> str | None:
    """Best-effort mount filesystem type lookup on Linux via /proc/mounts (e.g. ext4, tmpfs, nfs)."""
    if not IS_LINUX:
        return None
    try:
        target = str(path.resolve())
        best_mp = ""
        best_fs: str | None = None
        with open("/proc/mounts", "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) < 3:
                    continue
                mp = parts[1].replace("\\040", " ")
                fs = parts[2]
                if (target == mp or target.startswith(mp.rstrip("/") + "/") or mp == "/") and len(mp) >= len(best_mp):
                    best_mp = mp
                    best_fs = fs
        return best_fs
    except OSError:
        return None


def sample_linux_proc_status_kib(pid: int) -> dict[str, int]:
    """Read key RSS/VM counters (KiB) from /proc/<pid>/status, including RssShmem (X1 finding)."""
    keys = ("RssAnon", "RssFile", "RssShmem", "VmHWM", "VmRSS", "VmData", "VmPeak", "VmSize")
    out: dict[str, int] = {}
    try:
        text = Path(f"/proc/{pid}/status").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    for line in text.splitlines():
        for k in keys:
            prefix = f"{k}:"
            if line.startswith(prefix):
                toks = line[len(prefix) :].split()
                if toks and toks[0].isdigit():
                    out[k] = int(toks[0])
                break
    return out

if IS_WIN:
    class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
            ("PrivateUsage", ctypes.c_size_t),
        ]

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.CloseHandle.restype = wintypes.BOOL

    _psapi = ctypes.WinDLL("psapi", use_last_error=True)
    _psapi.GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(PROCESS_MEMORY_COUNTERS_EX),
        wintypes.DWORD,
    ]
    _psapi.GetProcessMemoryInfo.restype = wintypes.BOOL


def require(cond: bool, msg: str) -> None:
    if not cond:
        raise RuntimeError(msg)


def run_nanoda_measure(
    nanoda_bin: Path,
    export_path: Path,
    use_disk: bool,
    label: str,
    out_json: Path | None,
    permitted: list[str] | None = None,
    patched_features: bool = True,
    timeout_sec: int = 300,
    arena_base_dir: Path | None = None,
) -> dict:
    if out_json is not None and out_json.exists():
        out_json.unlink()

    temp_root = str(arena_base_dir) if (use_disk and arena_base_dir is not None) else None
    with tempfile.TemporaryDirectory(prefix="nanoda_bench_", dir=temp_root) as td:
        td_p = Path(td)
        cfg_p = td_p / "cfg.json"
        arena_p = td_p / "arena" if (use_disk and patched_features) else None
        arena_fstype = detect_linux_fstype(td_p) if arena_p is not None else None
        cfg: dict = {
            "export_file_path": str(export_path),
            "permitted_axioms": permitted if permitted is not None else ["propext", "Classical.choice", "Quot.sound"],
            "unpermitted_axiom_hard_error": True,
            "nat_extension": True,
            "string_extension": True,
            "pp_to_stdout": False,
            "print_axioms": True,
            "print_success_message": True,
            "num_threads": 1,
            "stack_size_bytes": 33554432,
        }
        if patched_features and out_json is not None:
            cfg["axioms_json_path"] = str(out_json)
        if arena_p is not None:
            cfg["disk_arena_dir"] = str(arena_p)
        cfg_p.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

        env = dict(os.environ)
        env["NANODA_REPORT_STATS"] = "1"
        env["RAYON_NUM_THREADS"] = "1"
        t0 = time.monotonic()
        proc = subprocess.Popen(
            [str(nanoda_bin), str(cfg_p)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )

        peak_ws: int | None = None
        peak_commit: int | None = None
        linux_peaks_kib: dict[str, int] = {}
        stop_evt = threading.Event()

        def poll_mem() -> None:
            nonlocal peak_ws, peak_commit
            if IS_WIN:
                hproc = _k32.OpenProcess(0x0400 | 0x0010, False, proc.pid)
                if not hproc:
                    return
                try:
                    pmc = PROCESS_MEMORY_COUNTERS_EX()
                    pmc.cb = ctypes.sizeof(pmc)
                    while not stop_evt.is_set():
                        if _psapi.GetProcessMemoryInfo(hproc, ctypes.byref(pmc), pmc.cb):
                            peak_ws = max(peak_ws or 0, pmc.PeakWorkingSetSize)
                            peak_commit = max(peak_commit or 0, pmc.PeakPagefileUsage)
                        stop_evt.wait(0.05)
                    if _psapi.GetProcessMemoryInfo(hproc, ctypes.byref(pmc), pmc.cb):
                        peak_ws = max(peak_ws or 0, pmc.PeakWorkingSetSize)
                        peak_commit = max(peak_commit or 0, pmc.PeakPagefileUsage)
                finally:
                    _k32.CloseHandle(hproc)
            elif IS_LINUX:
                while not stop_evt.is_set():
                    snap = sample_linux_proc_status_kib(proc.pid)
                    for k, v in snap.items():
                        if v > linux_peaks_kib.get(k, 0):
                            linux_peaks_kib[k] = v
                    stop_evt.wait(0.02)

        poller = threading.Thread(target=poll_mem, daemon=True)
        poller.start()
        try:
            out, err = proc.communicate(timeout=timeout_sec)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, err = proc.communicate()
            stop_evt.set()
            poller.join(timeout=2)
            raise RuntimeError(f"[{label}] timed out after {timeout_sec}s")
        stop_evt.set()
        poller.join(timeout=2)

        dt = round(time.monotonic() - t0, 3)
        leftover_arena_files = (
            [str(f.name) for f in arena_p.rglob("*") if f.is_file()]
            if (arena_p and arena_p.exists())
            else []
        )
        summary = json.loads(out_json.read_text(encoding="utf-8")) if (out_json and out_json.exists()) else None
        if summary and isinstance(summary.get("disk_arena_bytes"), int):
            arena_bytes = summary["disk_arena_bytes"]
        else:
            arena_bytes = (
                sum(f.stat().st_size for f in arena_p.rglob("*") if f.is_file())
                if (arena_p and arena_p.exists())
                else 0
            )
        rec = {
            "label": label,
            "export_file": export_path.name,
            "export_mib": round(export_path.stat().st_size / 1048576, 2),
            "disk_arena_requested": use_disk,
            "arena_fstype": arena_fstype,
            "exit_code": proc.returncode,
            "elapsed_sec": dt,
            "peak_working_set_mib": round(peak_ws / 1048576, 2) if peak_ws is not None else None,
            "peak_commit_mib": round(peak_commit / 1048576, 2) if peak_commit is not None else None,
            "linux_proc_status_peak_mib": (
                {k: round(v / 1024, 2) for k, v in sorted(linux_peaks_kib.items())}
                if linux_peaks_kib
                else None
            ),
            "disk_arena_mib": round(arena_bytes / 1048576, 2),
            "leftover_arena_files": leftover_arena_files,
            "stdout": out.strip(),
            "stderr": err.strip(),
            "axioms_json": summary,
        }
        mem_desc = (
            f"peak_ws={rec['peak_working_set_mib']}MiB peak_commit={rec['peak_commit_mib']}MiB"
            if IS_WIN
            else f"linux_peaks={rec['linux_proc_status_peak_mib']} fs={arena_fstype}"
        )
        print(
            f"[{label}] rc={rec['exit_code']} time={dt}s {mem_desc} "
            f"disk_arena={rec['disk_arena_mib']}MiB "
            f"unfolds={summary.get('theorem_unfolds') if summary else None} "
            f"pp_errs={summary.get('pretty_printer_errors') if summary else None}",
            flush=True,
        )
        return rec


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="A/B benchmark & 4-control policy suite for patched nanoda_bin.")
    ap.add_argument("--nanoda", type=Path, required=True, help="Path to patched nanoda_bin executable")
    ap.add_argument("--unpatched-nanoda", type=Path, default=None, help="Optional unpatched upstream 0da9f98f nanoda_bin")
    ap.add_argument("--export", action="append", required=True, help="Export spec: slug=path/to/file.export (repeatable)")
    ap.add_argument("--receipts-dir", type=Path, required=True, help="Directory for output JSON receipts")
    ap.add_argument(
        "--arena-base-dir",
        type=Path,
        default=None,
        help="Optional parent directory for disk_arena_dir (on Linux, prefer a disk-backed filesystem such as /var/tmp rather than tmpfs /tmp or NFS)",
    )
    args = ap.parse_args(argv)
    args.receipts_dir.mkdir(parents=True, exist_ok=True)
    if args.arena_base_dir is not None:
        args.arena_base_dir.mkdir(parents=True, exist_ok=True)

    cases: list[tuple[str, Path]] = []
    for spec in args.export:
        require("=" in spec, f"Invalid --export spec (expected slug=path): {spec}")
        slug, p_str = spec.split("=", 1)
        p = Path(p_str)
        require(p.is_file(), f"Export file not found: {p}")
        cases.append((slug, p))

    results: dict = {"exports": {}, "policy_controls": {}}

    for slug, exp in cases:
        entry: dict = {}
        if args.unpatched_nanoda is not None:
            unp = run_nanoda_measure(
                args.unpatched_nanoda, exp, False, f"{slug}_upstream_unpatched", None, patched_features=False
            )
            require(unp["exit_code"] == 0, f"{slug}_upstream_unpatched failed: {unp['stderr']}")
            require(
                "Unable to print axioms" in unp["stdout"],
                f"Expected historical W2-1 message in unpatched upstream output, got: {unp['stdout']!r}",
            )
            entry["upstream_unpatched"] = unp

        ram = run_nanoda_measure(
            args.nanoda, exp, False, f"{slug}_ram", args.receipts_dir / f"nanoda_{slug}_ram.json"
        )
        disk = run_nanoda_measure(
            args.nanoda,
            exp,
            True,
            f"{slug}_disk",
            args.receipts_dir / f"nanoda_{slug}_disk.json",
            arena_base_dir=args.arena_base_dir,
        )

        require(disk["exit_code"] == 0, f"{slug}_disk failed: {disk['stderr']}")
        require(disk["axioms_json"] is not None, f"{slug}_disk missing axioms_json")
        require(disk["axioms_json"]["disk_arena_enabled"] is True, f"{slug}_disk did not use ExprStore::File!")
        require(disk["axioms_json"]["disk_arena_bytes"] > 0, f"{slug}_disk reported 0 disk_arena_bytes!")
        require(disk["leftover_arena_files"] == [], f"{slug}_disk leaked arena files: {disk['leftover_arena_files']}")
        require(disk["axioms_json"]["pretty_printer_errors"] == 0, f"{slug}_disk had pp errors")
        require(disk["axioms_json"]["skipped_axioms"] == [], f"{slug}_disk had skipped axioms")
        require(
            disk["axioms_json"]["exported_axioms"] == ["Classical.choice", "Quot.sound", "propext"],
            f"{slug}_disk unexpected axioms: {disk['axioms_json']['exported_axioms']}",
        )
        require(
            disk["axioms_json"]["exported_axiom_components"]
            == [[{"str": "Classical"}, {"str": "choice"}], [{"str": "Quot"}, {"str": "sound"}], [{"str": "propext"}]],
            f"{slug}_disk unexpected axiom components: {disk['axioms_json']['exported_axiom_components']}",
        )

        require(ram["exit_code"] == 0, f"{slug}_ram failed: {ram['stderr']}")
        require(ram["axioms_json"] is not None, f"{slug}_ram missing axioms_json")
        require(ram["axioms_json"]["disk_arena_enabled"] is False, f"{slug}_ram unexpectedly used disk arena")
        require(ram["axioms_json"]["pretty_printer_errors"] == 0, f"{slug}_ram had pp errors")
        require(ram["axioms_json"]["skipped_axioms"] == [], f"{slug}_ram had skipped axioms")
        for key in ("declarations_checked", "unique_exprs", "theorem_unfolds", "exported_axioms", "exported_axiom_components"):
            require(
                ram["axioms_json"][key] == disk["axioms_json"][key],
                f"{slug} RAM vs Disk mismatch on {key}: {ram['axioms_json'][key]} != {disk['axioms_json'][key]}",
            )
        entry["ram"] = ram
        entry["disk"] = disk
        results["exports"][slug] = entry

    # 4-control paired schema-valid axiom-policy test (fixes B5!)
    # Uses the EXACT SAME exporter-valid bytes (`"isUnsafe": false`) under RAM & Disk x Permitted & Forbidden.
    valid_sorry_fixture = (
        '{"meta":{"format":{"version":"3.1.0"},"exporter":{"name":"lean4export","version":"3.1.0"},'
        '"lean":{"version":"4.33.1","githash":"819816b2e0a3bf405af45ae5c7af2491d8f5bee6"}}}\n'
        '{"in":1,"str":{"pre":0,"str":"sorryAx"}}\n'
        '{"ie":0,"sort":0}\n'
        '{"axiom":{"name":1,"levelParams":[],"type":0,"isUnsafe":false}}\n'
    )
    with tempfile.TemporaryDirectory(prefix="nanoda_policy_") as td:
        fix_p = Path(td) / "schema_valid_sorryAx.export"
        fix_p.write_text(valid_sorry_fixture, encoding="utf-8")

        for mode_name, use_disk in (("ram", False), ("disk", True)):
            pos = run_nanoda_measure(
                args.nanoda,
                fix_p,
                use_disk,
                f"policy_{mode_name}_permitted_sorryAx",
                Path(td) / f"pos_{mode_name}.json",
                permitted=["sorryAx"],
                arena_base_dir=args.arena_base_dir if use_disk else None,
            )
            require(pos["exit_code"] == 0, f"Positive policy control ({mode_name}) failed: {pos['stderr']}")
            require(pos["axioms_json"]["exported_axioms"] == ["sorryAx"], f"Positive control missed sorryAx: {pos}")
            require(pos["axioms_json"]["disk_arena_enabled"] is use_disk, f"Backend mismatch on positive {mode_name}")

            neg = run_nanoda_measure(
                args.nanoda,
                fix_p,
                use_disk,
                f"policy_{mode_name}_forbidden_sorryAx",
                Path(td) / f"neg_{mode_name}.json",
                permitted=["propext", "Classical.choice", "Quot.sound"],
                arena_base_dir=args.arena_base_dir if use_disk else None,
            )
            require(neg["exit_code"] != 0, f"Negative policy control ({mode_name}) unexpectedly passed!")
            combined = neg["stdout"] + "\n" + neg["stderr"]
            require(
                'unpermitted axiom "sorryAx"' in combined,
                f"Negative policy control ({mode_name}) failed for wrong reason (not whitelist!): {combined!r}",
            )
            results["policy_controls"][f"{mode_name}_permitted"] = pos
            results["policy_controls"][f"{mode_name}_forbidden"] = neg

    out_master = args.receipts_dir / "nanoda_patches_ab_benchmark.json"
    tmp = out_master.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    tmp.replace(out_master)
    print(f"ALL UNPATCHED/RAM/DISK BENCHMARKS + 4 PAIRED POLICY CONTROLS PASSED -> {out_master}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
