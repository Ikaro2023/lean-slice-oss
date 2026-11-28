# `lean-slice-oss` Linux testkit (2026-11-28): independent Linux verification

**Verdict:** every stage that is testable on Linux passes, once three runner/build defects are repaired. Stages 1–4 pass with the kit **as shipped**; their results are semantically identical to the bundled Windows receipts. Stage 5 needed a one-line runner fix (D1). Stage 6 needed fixes D2, D3 and D4. With these, every live POSIX `mmap` test passes; this is the first time the POSIX branch of `ReadonlyArchive_portable.c` has been built and run. Nothing was published.

- **Input:** `lean_slice_oss_linux_testkit_20261128.zip`, SHA-256 `dc3921a3c1d58bda03a06984a9a1b6def0c15ad1dd021f0015ab5cb78b8cf90b`.
  - 62 files; `lean_slice_oss/SHA256SUMS.txt` verified OK before and after each run.
- **Host:** Linux x86_64, Ubuntu 26.04.1, kernel 7.0.0-38-generic, AMD EPYC 7713P (64 threads), 62 GiB RAM, no swap, `vm.overcommit_memory=0`.
  - Toolchain: gcc 15.2.0, Ubuntu clang 21.1.8, GNU Make 4.4.1, rustc/cargo 1.96.0, git 2.53.0, CPython 3.14.4 with numpy 2.5.5, Lean 4.33.1 (`819816b2…`).
- **Isolation:** each run was a separate `systemd-run --user` unit with MemoryMax 24G, MemorySwapMax 0, CPUQuota 800%, Nice 10 and IOWeight 50.
  - Peak memory comes from cgroup `memory.peak` / `memory.events`, wall/CPU time from `/usr/bin/time -v`.
  - Every run used a fresh unzip of the kit on local tmpfs. Host and user names in this package are replaced by `<host>` / `<user>`.

## 1. Result per stage

| Stage | What | Result | Run |
|---|---|---|---|
| 1 | Environment & preflight, `SHA256SUMS.txt` | **PASS** (`lean` not on PATH, see DEVIATIONS) | R1–R3 |
| 2 | Python `unittest` 8/8 + `stream_export_audit --self-test` (12/12 tampers) on DVR | **PASS**, 8/8 OK, 12/12 rejected with exact reasons | R1–R3 |
| 3 | Rust `lean-export-stream`, `-D warnings`, `cargo test` (2 tests: valid stream + 16 tampers) + `--liveness` on 3 exports | **PASS**; all semantic fields = receipts (3/3) | R1–R3 |
| 4 | Pristine nanoda 0.4.32 `0da9f98f`, strict `git apply --check --whitespace=error` of 0001–0003, `cargo test` 58/58, A/B (unpatched / RAM / Disk) × 3 exports, 4 `sorryAx` controls | **PASS**; 6/6 nanoda summaries byte-identical to receipts; 9/9 stdout = Windows | R1–R3 |
| 5 | Ablation `NANODA_DISABLE_THEOREM_UNFOLD=1` | **FAIL as shipped** (D1, runner); **PASS with D1**, see §3 | R1 ✗ / R3 ✓ |
| 6a | `build.py` + gcc, `-Wall -Wextra -Werror` + generated ABI header | **FAIL as shipped** (D2, link); **PASS with D2** | R2 ✗ / S6a–c ✓ |
| 6b | `build.py` + clang | **FAIL as shipped** (D3: bundled clang has no libc headers); **PASS with D2+D3** (Ubuntu clang 21.1.8) | S6a ✗ / S6c ✓ |
| 6c | `Makefile` `all` + `clean` cannot escape `BUILD_DIR` | **FAIL as shipped** (D4, header); **PASS with D2+D4**, clean protection OK | S6b ✗ / S6c ✓ |
| 6d | Live LeanXRayDump + POSIX `mmap` fast path + reuse accounting + symlink escape | **PASS 4/4** (with D2) | S6c |
| 7 | `LINUX_TEST_SUMMARY.json` + bundle | **PASS** (R3, `stage6 = SKIPPED` because R3 ran `--skip-lean`; Stage 6 results are in S6c) | R3 |

### Runs

| Run | Kit | Args | Edits | Start → end (UTC) | Wall | CPU (user+sys) | cgroup peak | OOM | rc |
|---|---|---|---|---|---|---|---|---|---|
| R1 | as shipped | – | – | 11:35:23 → 11:41:35 | 6:12 | 429 s | 1.28 GiB | 0 | 1 (Stage 5, D1) |
| R2 | as shipped | `--skip-ablation` | – | 11:42:21 → 11:48:38 | 6:18 | 428 s | 1.25 GiB | 0 | 1 (Stage 6a, D2) |
| R3 | D1 | `--skip-lean` | runner +1 line | 11:50:21 → 11:57:49 | 7:28 | 510 s | 1.25 GiB | 0 | **0**, "ALL COMPLETED STAGES PASSED!" |
| S6a | D2, clang on PATH | Stage-6 block only | build.py/Makefile link | 11:58:20 → 11:58:50 | 0:29 | 13 s | 1.03 GiB | 0 | 1 (6b, D3) |
| S6b | D2, no clang | Stage-6 block only | as S6a | 11:59:19 → 11:59:43 | 0:24 | 13 s | 0.76 GiB | 0 | 2 (6c, D4) |
| S6c | D2+D3+D4, clang 21 | Stage-6 block only | + clang path, Makefile header | 12:01:14 → 12:02:39 | 1:25 | 44 s | 0.76 GiB | 0 | **0**, `STAGE6_STATUS=PASSED` |
| X1 | – (extra) | patched nanoda, PostRH disk mode | – | 12:05:03 → 12:07:30 | 2:27 | – | 0.96 GiB | 0 | 0 |

S6a/b/c run the kit's own Stage-6 block (`run_linux_tests.sh` lines 242–282) **verbatim**. The wrapper defines only the variables that block expects, and the edits applied are those listed under "Edits". The block is saved as `stage6_block_verbatim.sh` in each run directory.

## 2. Stages 3–4 against the Windows receipts

**Stage 3, `lean-export-stream`.** SHA-256, bytes, line counts, per-kind counts, axioms, unpermitted axioms, error counts and the full `liveness` block are identical to `receipts/rust_stream_*.json` for 3/3 exports.

| Export | MiB | proof-only % | modeled ratio | Linux ms (MiB/s) | Windows ms (MiB/s) |
|---|---:|---:|---:|---:|---:|
| DVRConductorNoGoingUp | 34.38 | 60.95 | 2.46× | 530 (64.9) | 368 (93.4) |
| KroneckerFpCert | 96.98 | 66.00 | 2.88× | 1,471 (65.9) | 1,010 (95.9) |
| PostRHAbelianClosure | 445.01 | 74.65 | 3.83× | 6,364 (69.9) | 5,004 (88.9) |

**Stage 4, nanoda.** `linux_nanoda_{dvr,kronecker,postrh}_{ram,disk}.json` are identical to `receipts/nanoda_*_{ram,disk}.json` in every key (6/6). Identical keys include declarations, `unique_exprs`, `theorem_unfolds` (94 / 258 / 1,211), `exported_axioms` = {Classical.choice, Quot.sound, propext}, and `disk_arena_bytes` (32 / 88 / 384 MiB). The stdout of all 9 A/B runs equals the Windows stdout, including the unpatched W2-1 message `1 pretty printer errors: ["Unable to print axioms"]`.

| Export / variant | Linux s | Windows s | `ru_maxrss` MiB | `RssAnon` MiB | `VmData` MiB | minflt | majflt |
|---|---:|---:|---:|---:|---:|---:|---:|
| dvr unpatched / RAM / Disk | 2.10 / 2.26 / 2.50 | 1.37 / 1.39 / 1.51 | 46.6 / 46.6 / 40.0 | 44.8 / 44.8 / 10.9 | 90.3 / 90.4 / 45.6 | 13.8k / 13.8k / 15.7k | 0 |
| kronecker | 8.24 / 8.98 / 9.51 | 5.62 / 6.32 / 6.47 | 112.3 / 112.8 / 106.5 | 111.2 / 111.1 / 17.7 | 154.0 / 154.0 / 54.9 | 33.3k / 33.1k / 38.6k | 0 |
| postrh | 60.2 / 65.2 / 71.9 | 47.6 / 44.3 / 47.0 | 532.2 / 532.3 / 443.4 | 526.9 / 526.7 / 61.9 | 812.5 / 812.6 / 102.8 | 171.9k / 172.0k / 208.7k | 0 |

These figures are from R3; R1 and R2 are within a few %.
- **Disk mode:** `max_visible_arena_files_during_run = 0` and no arena directory or files left after exit, in all 3 exports. This confirms the POSIX immediate-`unlink`.
- **Policy controls:** permitted `sorryAx` gives rc 0 in RAM and Disk. Forbidden `sorryAx` gives rc 1 with `unpermitted axiom "sorryAx"` in RAM and Disk.

**Stage 2.** `linux_python_o02_receipt.json` equals `receipts/o02_python_benchmark_receipt.json` except `peak_py_traced_heap_mib`, which is 6.750 on Linux and 6.738 in the receipt (CPython 3.14.4 vs. Windows Python). The 12-case negative suite is identical.

## 3. Stage 5: theorem-unfold ablation (with D1)

| Export | declarations | failed | blocked unfold attempts | rc | time |
|---|---:|---:|---:|---:|---:|
| DVRConductorNoGoingUp | 8,410 | **0** | 34 | 0 | 2.2 s |
| KroneckerFpCert | 20,441 | **0** | 136 | 0 | 8.7 s |
| PostRHAbelianClosure | 63,537 | **2** | 473 | 101 | 63.3 s |

- **Failing declarations (PostRH):** `Rat.instEncodable._proof_3` and `Rat.instEncodable`. Both fail with `assertion failed: self.def_eq(u, v)` at `src/tc.rs:1036`.
- **rc 101 is the patch's intended behaviour** (`panic!` after counting when `failed > 0`). The harness records it without asserting on it.
- **Reading:** with unfolding of earlier theorem bodies disabled, the patched kernel still checks 92,386 of 92,388 declarations across the three exports. Exactly one Mathlib instance (`Rat.instEncodable`, plus its auxiliary proof) depends on δ-unfolding a previously checked theorem.

## 4. Stage 6: Lean 4.33.1 build and live POSIX tests (with D2, D3, D4)

- **6a (gcc 15.2.0)** and **6b (Ubuntu clang 21.1.8):** `ReadonlyArchive_portable.c` compiles with `-O2 -DALPOGE_EXPLICIT -Wall -Wextra -Werror -include generated_abi_check.h`, with zero warnings. The header holds the Lean-generated 2-argument prototype `lean_object* alpoge_read_module(lean_object*, lean_object*);`.
  - `SliceFrontendV2_OSS` (338,968 B with gcc; 337,472 B with clang) and `LeanXRayDump` (116,744 B) both link.
- **6c:** `make all` succeeds. `make BUILD_DIR=<sentinel> clean` leaves the sentinel intact ("Makefile override BUILD_DIR protection: OK").
- **6d, `scripts/test_linux_posix_mmap.py`: 4/4 PASS.**
  1. LeanXRayDump on a freshly compiled `.olean` reports `DemoPair.unusedField` as unprojected, with 1 kernel `Expr.proj` pair.
  2. `ZeroCommitSlice [POSIX]: mapped=1 bytes=6848 fallbacks=0`, then at exit `ZeroCommitSlice [POSIX MAP_PRIVATE]: mapped=1 bytes=6848 fallbacks=0`. The receipt shows `modules_compiled = 1` and `reused_existing = 0`.
  3. Second run: `modules_reused_existing = 1`, `modules_compiled = 0`.
  4. Symlink in the archive root pointing outside it: no fast path, and the module still compiles through the stock `lean_compacted_region_read` (rc 0).

     The shim's `stderr` is empty here. That matches the code: when `in_root_posix()` fails, the shim returns to the stock reader *before* registering its `atexit` counter. The test therefore proves only the absence of `mapped=1`. A positive assertion, such as a fallback counter or a debug line, would make it stronger.

## 5. Defects found in the kit

The fixes are detailed in `DEVIATIONS.md`.

1. **D1 – Stage 5 runner:** after `cp -a`, `git apply --index` fails with "does not match index" because of stale index stat data. This affects every Linux run.
   - Minimal repro on this host: create a repo, commit, `cp -a` it, run `git apply --index` → `error: f.txt: does not match index`. After `git update-index -q --refresh` the same apply succeeds.
2. **D2 – `build.py` and `Makefile` link line:** on Lean 4.33.1 Linux, `leanc -leanshared` links only `-lLake_shared` (with `--as-needed`), not `libleanshared.so`, so linking ends in undefined symbols. A trivial `IO.println` program fails the same way. The CI job `posix-lean-4331-build` would fail on this as well.
3. **D3 – `build.py` with `--cc clang`:** prepending `<sysroot>/bin` to PATH makes `clang` resolve to Lean's bundled clang 22.1.4. That clang cannot find `stddef.h` without leanc's sysroot flags. Stage 6b, and the CI `clang` leg, cannot pass as shipped.
4. **D4 – `Makefile` ABI header:** the header lacks `#include <lean/lean.h>`, giving `unknown type name 'lean_object'`. `build.py` does include it. This one is platform-independent.
5. **Kit claim versus measured value:** the README puts Stages 3–5 at "~3 min" for the full set of 3 exports (`--quick` "~15 s"). Here, in R3, Stages 3–5 took 6:47: Stage 4 took 4:50 and Stage 5 took 1:30.
   - That time includes 4 cargo release builds with `lto = true` (14–23 s each).
   - The PostRH nanoda runs took 60–72 s each, against 44–48 s on Windows.
   - The whole kit, Stages 1–7, took 6–7.5 min.
6. **Measurement caveat for "Disk arena" RSS, from run X1.** The arena is a `MAP_SHARED` (`MmapMut`) mapping of an unlinked file, so where its pages are accounted depends on the filesystem of `disk_arena_dir`:

   | arena on | `RssAnon` | `RssFile` | `RssShmem` | `VmHWM` | wall |
   |---|---:|---:|---:|---:|---:|
   | tmpfs (`/tmp`) | 59.9 MiB | 2.1 MiB | **380.4 MiB** | 443.2 MiB | 1:13 |
   | ext4 (`/var/tmp`) | 60.5 MiB | **381.2 MiB** | 1.1 MiB | 443.2 MiB | 1:15 |

   - The benchmark samples `RssAnon` and `RssFile` but not `RssShmem`. On a tmpfs `TMPDIR`, the default on many distributions, about 380 MiB of arena therefore appears in neither column, yet it is resident and unswappable (no swap here). On ext4 the same pages are reclaimable page cache.
   - The `RssAnon` reduction (527 → 62 MiB) is real in both cases. The claim "lower memory" holds only when the arena lives on a disk-backed filesystem.
   - Suggestions: record `RssShmem` and the arena filesystem type in the receipt, and default `disk_arena_dir` to a non-tmpfs location.

## 6. Reproducing

The `harness/` directory holds the exact scripts used:
- `prep.sh`: private `make`, `clang` and `numpy`.
- `run.sh <name> <with_clang> [kit args]`: R1–R3; R3 adds `FIX_STAGE5_REFRESH=1`.
- `run_s6.sh`: S6a/b/c; S6b adds `WITH_CLANG=0`, S6c adds `FIX_D3=1 FIX_D4=1`.
- `apply_dev.py`: exact-string D3/D4 edits, each pattern must occur exactly once.
- `compare.py`: comparison against the receipts.
- `arena_fs.sh`: X1.

The `runs/` directory holds the full logs, `linux_results/`, `time.txt` and the comparison TSVs of every run. The kit's own `linux_results_bundle.tar.gz` is **not** included, because it contains the host's `uname` unredacted. Its contents are included, anonymized, as `runs/R3_*/linux_results/`.
