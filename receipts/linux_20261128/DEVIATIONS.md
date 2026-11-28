# Deviations from the testkit as shipped

Testkit: `lean_slice_oss_linux_testkit_20261128.zip`, SHA-256 `dc3921a3c1d58bda03a06984a9a1b6def0c15ad1dd021f0015ab5cb78b8cf90b`. `lean_slice_oss/SHA256SUMS.txt` verified OK before and after every run.

The kit was first run **unchanged** (runs R1 and R2). Each failure was reproduced in isolation, and its root cause was identified before any edit. Every edit below is the smallest one that lets the stage run what it was meant to test. None of them touches what is being checked: the C shim, the Lean sources, the nanoda patches, the exports, or the assertions in the Python test scripts. Every edit was made on a fresh unzip of the kit in a scratch directory. Diffs and SHA-256 values are in the run directories named.

## Environment additions (not kit edits)

The host had no `make`, no system `clang` and no `numpy`. All three were supplied **privately**, with nothing installed system-wide:

| Tool | How it was supplied | Version | `.deb` SHA-256 |
|---|---|---|---|
| `make` | `apt-get download make` + `dpkg -x` into a scratch dir | GNU Make 4.4.1 | `a86f39d5…` |
| `clang` | `apt-get download clang-21 libclang-common-21-dev` + `dpkg -x`; runtime libs `libllvm21`/`libclang-cpp21` were already present | Ubuntu clang 21.1.8 | `792701d9…` / `c7188f59…` |
| `numpy` | `uv venv` + `uv pip install numpy` | numpy 2.5.5 (CPython 3.14.4) | – |

`lean` was not on PATH: elan has no default toolchain on this host. Stage 1 therefore records `lean: ERR …`. Stage 6 finds Lean 4.33.1 itself through `$HOME/.elan/toolchains/leanprover--lean4---v4.33.1`. `--install-elan` was **not** used.

The work and temporary directories (`TMPDIR`) were on a local tmpfs. The home directory on this host is NFS: an unlinked-but-open file there leaves a `.nfs*` entry, which would falsely fail the "0 visible arena files" assertion.

## D1 – Stage 5: `git apply --index` after `cp -a` ("does not match index")

- **Symptom (R1, kit as shipped):** `error: src/parser.rs: does not match index` (also `tc.rs`, `util.rs`). The run stopped at rc 1 at the start of Stage 5.
- **Cause:** `cp -a "$NANODA_PATCHED_SRC" "$NANODA_ABL_SRC"` copies `.git/index`, but the copied files get new inode numbers and ctimes. Git's index stat data therefore no longer matches, and `git apply --index` refuses until the index is refreshed. Windows Git does not compare inode or ctime, which is why this does not appear there.
- **Minimal repro on the same host:** see `REPORT_EN.md` §D1. It shows the failure after `cp -a`, and success after `git update-index --refresh`.
- **Edit (run R3):** one line added to `run_linux_tests.sh` (`runs/R3_*/DEVIATION_D1_runner.diff`). It refreshes stat data only and changes no content or patch.
  ```diff
       cd "$NANODA_ABL_SRC"
  +    git update-index -q --refresh
       git -c core.autocrlf=false apply --cached --check --whitespace=error \
  ```
- **Suggested fix for the kit:** the same line, or `cp -r` plus a fresh `git init`/`add`/`commit`, as Stage 4 does.

## D2 – Stage 6a: `leanc -leanshared` does not link the Lean runtime on Linux (undefined symbols)

- **Symptom (R2, kit as shipped):** linking `SliceFrontendV2_OSS` fails with `ld.lld: error: undefined symbol: lean_compacted_region_read`, `lean_notify_assert`, `lean_nat_big_add`, `mi_malloc_small`, … The run stopped at rc 1.
- **Cause:** on Lean 4.33.1 for x86_64 Linux, `leanc -leanshared` expands to `--as-needed -lLake_shared` only, as `leanc -###` shows. The runtime and kernel symbols live in `libleanshared.so`: all four sampled missing symbols resolve there, checked with `nm -D`. The linker therefore cannot resolve symbols referenced directly from the object files.
- **Reproduced independently of the kit:** a one-line `def main : IO Unit := IO.println "hi"` fails identically with `leanc -leanshared`. Plain `leanc`, and `leanc … -lleanshared`, both link and run.
- **Edit (runs S6a/S6b/S6c):** `-lleanshared` was added after `-leanshared` on the 2 link lines in `c_lean/build.py` and the 2 in `c_lean/Makefile` (`DEVIATION_D2_link.diff`). The binaries are dynamically linked against the toolchain's `lib/lean`. The kit's own runtime test sets `LD_LIBRARY_PATH` to that directory.
- **Affects CI too:** the `posix-lean-4331-build` job in `.github/workflows/ci.yml` calls the same `build.py`.

## D3 – Stage 6b: `--cc clang` silently resolves to Lean's bundled clang 22, which lacks libc headers

- **Symptom (S6a, with system clang 21 on PATH):** `lean/lean.h:8:10: fatal error: 'stddef.h' file not found`, and `build.py` raises `CalledProcessError`.
- **Cause:** `build.py` prepends `<lean-sysroot>/bin` to `PATH` and calls `args.cc` (`clang`) by bare name, so it gets the toolchain's own clang 22.1.4. That clang only works through `leanc`, which passes `--sysroot`, `-nostdsysteminc` and the bundled glibc. On its own it finds no libc headers at all: a plain `#include <stddef.h>` fails. Verified with `command -v clang` under the same PATH that `build.py` constructs.
- **Consequence:** Stage 6b cannot pass on any Linux host with the kit as shipped, whether or not a system clang is installed. The CI matrix `cc: [gcc, clang]` would fail in the `clang` leg.
- **Edit (run S6c):** in the Stage-6 block of `run_linux_tests.sh`, `--cc clang` was changed to `--cc "$(command -v clang)"` (`DEVIATION_D3_clang_path.diff`). The absolute path then reaches `build.py`, and the edit applies only to the S6c copy of that block.
- **Suggested fix for the kit:** in `build.py`, resolve `args.cc` with `shutil.which` before modifying `PATH`, or append rather than prepend the sysroot `bin`.

## D4 – Stage 6c: `Makefile` writes `generated_abi_check.h` without `#include <lean/lean.h>`

- **Symptom (S6b, gcc, with D2):** `generated_abi_check.h:1:1: error: unknown type name 'lean_object'`, and `make` exits with rc 2.
- **Cause:** the Makefile rule writes only the grepped prototype `lean_object* alpoge_read_module(lean_object*, lean_object*);` into the header. That header is injected with `-include` before `ReadonlyArchive_portable.c` includes `lean.h`. `build.py` prepends `#include <lean/lean.h>`; the Makefile does not. This defect is platform-independent.
- **Edit (run S6c):** the recipe was changed to `{ echo "#include <lean/lean.h>"; grep … | head -n 1; } > "$@"` (`DEVIATION_D4_makefile_abi_header.diff`).

## Supplementary measurement X1 (not part of the kit)

One extra run of patched `nanoda_bin` on `PostRHAbelianClosure.export` in disk-arena mode, with the arena on tmpfs (`/tmp`) and then on ext4 (`/var/tmp`). It sampled `RssAnon`, `RssFile`, `RssShmem` and `VmHWM` of its own PID only. Script: `harness/arena_fs.sh`; results: `runs/X1_arena_tmpfs_vs_ext4/run.log`. See `REPORT_EN.md` §4.
