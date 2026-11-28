#!/usr/bin/env python3
"""Portable cross-platform builder for ZeroCommitSlice (SliceFrontendV2_OSS) and LeanXRayDump.

Resolves compiler, linker, and headers from ONE verified Lean 4.33.1 sysroot (`819816b2...`)
and enforces exact 2-argument C ABI compatibility between generated `SliceFrontendV2_OSS.c`
and `ReadonlyArchive_portable.c` (closing Codex audit findings B7 and B8).
"""
from __future__ import annotations

import argparse
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

PINNED_VERSION = "4.33.1"
PINNED_COMMIT = "819816b2e0a3bf405af45ae5c7af2491d8f5bee6"


def run(cmd: list[str], env: dict[str, str], cwd: Path) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, env=env, cwd=str(cwd), check=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build ReadonlyArchive_portable.c, SliceFrontendV2_OSS, and LeanXRayDump.")
    ap.add_argument("--lean-sysroot", type=Path, required=True, help="Path to pinned Lean 4.33.1 toolchain root")
    ap.add_argument("--cc", type=str, default="gcc" if platform.system() == "Windows" else "cc")
    ap.add_argument("--out-dir", type=Path, default=None, help="Output build directory (default: c_lean/build)")
    args = ap.parse_args(argv)

    script_dir = Path(__file__).resolve().parent
    sysroot = args.lean_sysroot.resolve()
    build_dir = (args.out_dir.resolve() if args.out_dir is not None else (script_dir / "build"))
    build_dir.mkdir(parents=True, exist_ok=True)

    is_win = platform.system() == "Windows"
    exe = ".exe" if is_win else ""
    lean_bin = sysroot / "bin" / f"lean{exe}"
    leanc_bin = sysroot / "bin" / f"leanc{exe}"
    inc_dir = sysroot / "include"

    # Verify exact pinned Lean 4.33.1 sysroot (B8)
    ver_out = subprocess.check_output([str(lean_bin), "--version"], text=True).strip()
    if PINNED_VERSION not in ver_out or PINNED_COMMIT not in ver_out:
        raise RuntimeError(
            f"Unsupported Lean sysroot for ZeroCommitSlice fast path: got '{ver_out}', "
            f"expected Lean {PINNED_VERSION} commit {PINNED_COMMIT}"
        )

    env = dict(os.environ)
    env["LEAN_NUM_THREADS"] = "1"
    # Resolve the caller's C compiler BEFORE prepending Lean's sysroot/bin to PATH (D3):
    # Lean 4.33.1 bundles a standalone clang that lacks system libc header paths outside `leanc`.
    sysroot_bin_resolved = (sysroot / "bin").resolve()
    orig_path_parts = [p for p in env.get("PATH", "").split(os.pathsep) if p]
    non_sysroot_path = os.pathsep.join(
        p for p in orig_path_parts if Path(p).resolve() != sysroot_bin_resolved
    )
    cc_candidate = Path(args.cc)
    if cc_candidate.is_file():
        resolved_cc = str(cc_candidate.resolve())
    else:
        found = shutil.which(args.cc, path=non_sysroot_path) or shutil.which(args.cc, path=env.get("PATH", ""))
        resolved_cc = found if found is not None else args.cc

    extra_paths = [str(sysroot / "bin")]
    if Path(resolved_cc).is_file():
        extra_paths.insert(0, str(Path(resolved_cc).resolve().parent))
    env["PATH"] = os.pathsep.join(extra_paths + [env.get("PATH", "")])

    obj = build_dir / "ReadonlyArchive_portable.o"
    slice_c = build_dir / "SliceFrontendV2_OSS.c"
    slice_exe = build_dir / f"SliceFrontendV2_OSS{exe}"
    xray_c = build_dir / "LeanXRayDump.c"
    xray_exe = build_dir / f"LeanXRayDump{exe}"

    run([str(lean_bin), "-j", "1", "-R", str(script_dir), "-c", str(slice_c), "SliceFrontendV2_OSS.lean"], env, script_dir)

    # Extract generated C prototype for alpoge_read_module and compile shim against it (B7 gate!)
    gen_src = slice_c.read_text(encoding="utf-8", errors="replace")
    m = re.search(r"^(lean_object\s*\*\s*alpoge_read_module\s*\([^;]*\);)", gen_src, re.MULTILINE)
    if not m:
        raise RuntimeError("Could not find generated prototype for alpoge_read_module in SliceFrontendV2_OSS.c")
    abi_hdr = build_dir / "generated_abi_check.h"
    abi_hdr.write_text(f"#include <lean/lean.h>\n{m.group(1)}\n", encoding="utf-8")

    run(
        [
            resolved_cc,
            "-O2",
            "-DALPOGE_EXPLICIT",
            "-Wall",
            "-Wextra",
            "-Werror",
            f"-I{inc_dir}",
            "-include",
            str(abi_hdr),
            "-c",
            "ReadonlyArchive_portable.c",
            "-o",
            str(obj),
        ],
        env,
        script_dir,
    )
    # On POSIX (Linux Lean 4.33.1), `leanc -leanshared` passes `--as-needed -lLake_shared` without
    # `-lleanshared`, leaving runtime/kernel symbols unresolved unless `-lleanshared` is added (D2).
    # `libleanshared.so` lives in <sysroot>/lib/lean, which is not on the default loader path, so without a
    # RUNPATH the binaries only start with LD_LIBRARY_PATH set (exit 127 otherwise, e.g. the CI smoke step) (D5).
    link_shared_flags = (
        ["-leanshared"] if is_win else ["-leanshared", "-lleanshared", f"-Wl,-rpath,{sysroot / 'lib' / 'lean'}"]
    )
    run([str(leanc_bin), *link_shared_flags, "-O2", "-o", str(slice_exe), str(slice_c), str(obj)], env, script_dir)
    run([str(lean_bin), "-j", "1", "-R", str(script_dir), "-c", str(xray_c), "LeanXRayDump.lean"], env, script_dir)
    run([str(leanc_bin), *link_shared_flags, "-O2", "-o", str(xray_exe), str(xray_c)], env, script_dir)

    print(f"BUILD OK (ABI-verified): {slice_exe.name} ({slice_exe.stat().st_size:,} B), {xray_exe.name} ({xray_exe.stat().st_size:,} B)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
