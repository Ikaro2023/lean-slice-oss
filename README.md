# `lean-slice-oss` — ZeroCommitSlice, LeanXRay, DAG Auditing & Bounded-Memory Streaming Verification for Million-Declaration Lean 4 Proofs

[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)

`lean-slice-oss` is a unified Apache-2.0 open-source engineering suite for auditing, slicing, extracting, and verifying large-scale Lean 4 formal proofs on commodity 32 GiB workstations.

## Suite Components

| Component | Location | Language | Purpose & Local Verification Status |
|---|---|---|---|
| **ZeroCommitSlice** | [`c_lean/ReadonlyArchive_portable.c`](c_lean/ReadonlyArchive_portable.c), [`c_lean/SliceFrontendV2_OSS.lean`](c_lean/SliceFrontendV2_OSS.lean), [`c_lean/build.py`](c_lean/build.py), [`c_lean/Makefile`](c_lean/Makefile) | C + Lean 4.33.1 | Zero-commit `.olean` loader (Windows `PAGE_READONLY` + `MapViewOfFileEx`; POSIX `mmap` with `MAP_PRIVATE \| MAP_NORESERVE \| MAP_FIXED_NOREPLACE` + `realpath`/`S_ISREG` containment), reverse-topological per-module BFS sweep, cycle detection, separate `compiled`/`reused_existing` manifest accounting, and `--receipt <json>` export. Compiled & live-verified on **Windows** (`gcc -Wall -Wextra -Werror`) and **Linux x86_64** (`gcc 15.2.0` & Ubuntu `clang 21.1.8`, `0` warnings, `4/4` live POSIX `mmap` runtime tests passing, `Makefile` + `BUILD_DIR` protection verified). |
| **LeanXRayDump** | [`c_lean/LeanXRayDump.lean`](c_lean/LeanXRayDump.lean) | Lean 4.33.1 | Native `.olean` structure projection (`Expr.proj` + named projections in `info.fieldNames` order), recursor-rule, eliminator, and constructor auditor with memoized expression-DAG walking. Includes `3/3` compile-time selftests (PASS on Windows & Linux x86_64). |
| **`lean_dag_audit.py`** | [`python/lean_dag_audit.py`](python/lean_dag_audit.py) | Python 3.10+ | Source-level Lean 4 import-DAG (`public`/`meta`/`all` imports), exact Cooper–Harvey–Kennedy immediate dominators, zero-/near-zero-external-dep subgraph census, and lexer-aware forbidden-token scan (no `.olean` required; regex decl counts). Benchmarked on Chudnovsky `arXiv:2610.26539` (`976` mods) and `lsernau/grh-lean` (`grh-compact` `794` mods, `grh` `803` mods). |
| **`stream_export_audit.py`** | [`python/stream_export_audit.py`](python/stream_export_audit.py) | Python 3.10+ | Single-pass streaming `lean4export 3.1.0` NDJSON structural, strict duplicate-key, full back-reference, SHA-256, and tagged-component axiom-whitelist pre-flight auditor (`6.738 MiB` peak traced Python heap on Windows / `6.750 MiB` on Linux CPython 3.14.4 on `34.38 MiB` export; `12/12` reason-checked tamper tests rejected on both OSes). |
| **`scan_mathlib_candidates.py`** | [`python/scan_mathlib_candidates.py`](python/scan_mathlib_candidates.py) | Python 3.10+ / NumPy | Validated CSR declaration-DAG scanner for zero-/low-external-dependency Mathlib extraction candidates (unit-tested on synthetic CSR graphs including bounds/negative-index rejection). |
| **`lean-export-stream`** | [`rust/lean-export-stream/`](rust/lean-export-stream/) | Rust (Edition 2021) | Native compiled streaming `lean4export 3.1.0` auditor (**`88.9–95.9 MiB/s`** Windows, **`64.9–69.9 MiB/s`** Linux EPYC, `3/3` exports semantically identical across OSes; custom strict duplicate-key JSON parser, full `meta`/binderInfo/`opaque.all` checks, tagged `NameComp` table, `64 MiB` line cap, `--expect-sha256`, exclusive atomic output) + budgeted $O(\#\text{exprs})$ `--liveness` proof-body structural modeler (2 Rust unit tests (`cargo test` reports 2 passed, verifying 32 reason-checked tamper assertions across both modes plus a positive fixture), `-D warnings` clean). |
| **`nanoda_lib` Patches (3-Patch Series)** | [`rust/nanoda_patches/`](rust/nanoda_patches/) | Rust patches | Complete self-contained 3-patch series against pinned upstream `ammkrn/nanoda_lib 0.4.32` commit `0da9f98feadd3a0a2ef4b3dbcf52a298a6fef929` (`git apply --check --whitespace=error` verified, `58/58` `cargo test --release` PASS on both Windows and Linux x86_64): (1) private file-backed `mmap` `ExprStore::File` arena (`0700`/`0600` + verified `0`-visible-file immediate POSIX unlink; Windows `share_mode(0)`); (2) `W2-1` fix + `write_all`/`flush` + tagged-component axiom whitelist & atomic `axioms_json_path`; (3) single-file `disk_arena_dir` + per-`ExportFile` `theorem_unfolds` telemetry (**`4.16×–14.64×`** lower Windows peak commit; **`4.10×–8.51×`** lower Linux `RssAnon`). |
| **`con-leche` Reproducer & Controls** | [`c_lean/repros/`](c_lean/repros/) | Lean 4.33.1 | Minimal 26-line (31 with header) zero-Mathlib reproducer (`PrincipalizationCertRepro.lean`) where `con-leche`/`con-ron` v4.36.0 `--verified` declines (`exit 2`, `reflexive member`), plus two passing controls (`ConLecheNestedRepro.lean`, `ConLecheMutualRepro.lean`). |
| **Tool Paper & Upstream Drafts** | [`paper/leanxray_tool_paper.tex`](paper/leanxray_tool_paper.tex) / [`paper/leanxray_tool_paper.pdf`](paper/leanxray_tool_paper.pdf), [`docs/UPSTREAM_NANODA_PR_DRAFT.md`](docs/UPSTREAM_NANODA_PR_DRAFT.md), [`docs/ZULIP_POST_DRAFT.md`](docs/ZULIP_POST_DRAFT.md) | LaTeX / PDF / Markdown | Self-contained tool paper (*ITP / CPP* style) documenting the architecture, Lean 4 kernel requirements, receipt-reconciled benchmarks, and theorem-unfold ablation, plus ready-to-submit upstream `nanoda_lib` PR and Lean Zulip announcement drafts. |

## Measured Streaming & Upstream `nanoda_lib` Disk-Arena Benchmarks

All runs below use real Lean 4.33.1 (`819816b2...`) `lean4export 3.1.0` streams generated from our companion formalization suites:
- **`DVRConductorNoGoingUp.export`** (`34.38 MiB`): companion Paper 4 (`simultaneous-reality-genus-bounds`) DVR conductor-descent module;
- **`KroneckerFpCert.export`** (`96.98 MiB`): general $\mathbb{F}_p[x]$ kernel polynomial certification module;
- **`PostRHAbelianClosure.export`** (`445.01 MiB`): companion Paper 2 (`v2.1.0-pre`) abelian window-criterion module.

Single-threaded Windows runs (`pp_to_stdout: false`, `print_axioms: true`, strict `{propext, Classical.choice, Quot.sound}` whitelist; full receipts in [`receipts/`](receipts/)):

| Export (`lean4export 3.1.0`) | Size (MiB) | Decls (`nanoda`) | Unique Exprs | `lean-export-stream` Time / Speed | Proof-Only % (`shared≥2`) / Modeled Ratio\* | Unpatched `0da9f98f` Commit / Time | Patched RAM Commit / WS / Time | Patched Disk Commit / WS / Time | Commit Ratio | Theorem Unfolds |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `DVRConductorNoGoingUp` | 34.38 | 8,410 | 629,021 | 368 ms (93.4 MiB/s) | 60.95% (`31,280`) / 2.46× | 66.49 MiB / 1.37 s (1 pp err) | 66.08 / 51.29 MiB / 1.39 s | **13.79** / 41.76 MiB / 1.51 s | **4.79×** | 94 (identical) |
| `KroneckerFpCert` | 96.98 | 20,441 | 1,769,373 | 1,010 ms (95.9 MiB/s) | 66.00% (`94,907`) / 2.88× | 131.88 MiB / 5.62 s (1 pp err) | 131.21 / 111.51 MiB / 6.32 s | **31.52** / 111.91 MiB / 6.47 s | **4.16×** | 258 (identical) |
| `PostRHAbelianClosure` | 445.01 | 63,537 | 8,233,903 | 5,004 ms (88.9 MiB/s) | 74.65% (`746,406`) / 3.83× | 1,020.05 MiB / 47.60 s (1 pp err) | 1,020.07 / 734.19 MiB / 44.32 s | **69.70** / **436.25** MiB / 46.98 s | **14.64×** | 1,211 (identical) |

\* `Modeled Ratio` (`modeled_serialized_expr_ratio`) is a **serialized structural expression-count model** (`total_exprs / (retained_non_proof + largest_single_theorem_proof_only)`), ignoring execution order, byte sizes, and OS paging; `shared≥2` reports how many proof-only expression IDs are shared across at least two theorem closures. All three patched runs recorded `0` pretty-printer errors (`W2-1` resolved; unpatched `0da9f98f` emitted `"Unable to print axioms"` on all three), `0` leftover arena files, and identical declaration/expression/axiom/unfold counts across RAM and Disk. A **4-control paired schema-valid `sorryAx` policy suite** passed on both backends (`ram_permitted` & `disk_permitted` exited `0` reporting `["sorryAx"]`; `ram_forbidden` & `disk_forbidden` exited `1` with exact diagnostic `unpermitted axiom "sorryAx"`).

> **Key Completeness Finding (`O-02` + Causal Ablation, Windows & Linux x86_64):** Across these three Lean 4.33.1 exports, `TypeChecker::unfold_def` performed **`94`**, **`258`**, and **`1,211`** universe-arity-matched theorem proof-body unfolds. To test whether those unfolds are genuinely required for kernel completeness (rather than benign alternate reduction paths), we ran a dedicated test-only causal ablation ([`receipts/theorem_unfold_ablation_windows.json`](receipts/theorem_unfold_ablation_windows.json) and reproduced on a clean Linux x86_64 machine in [`receipts/linux_20261128/linux_theorem_unfold_ablation.json`](receipts/linux_20261128/linux_theorem_unfold_ablation.json)) disabling `Declar::Theorem` unfolding in `get_applied_def` and `unfold_def` (treating previously checked theorems as body-less opaques): while `DVRConductorNoGoingUp` (`34` blocked attempts) and `KroneckerFpCert` (`136` blocked attempts) still passed (`0` failures), `PostRHAbelianClosure` (`473` blocked attempts) suffered **`2` hard kernel typechecking failures** (`assertion failed: self.def_eq(u, v)` at `src/tc.rs:1036`) on real Mathlib declarations **`Rat.instEncodable._proof_3`** and **`Rat.instEncodable`** (`exit 101`) on **both** Windows and Linux. Permanently discarding theorem proof terms after checking is therefore **provably incomplete** on real Mathlib proofs.

### Clean-Machine Linux x86_64 Replay & `MAP_SHARED` Filesystem Accounting

Clean-machine Linux x86_64 replay (Ubuntu 26.04.1 LTS, kernel `7.0.0-38-generic`, AMD EPYC 7713P, 62 GiB RAM, no swap, `rustc 1.96.0`, `gcc 15.2.0`, Ubuntu `clang 21.1.8`, Lean `4.33.1`; full anonymized receipts in [`receipts/linux_20261128/`](receipts/linux_20261128/)) reproduced **100%** of semantic results (`3/3` `lean-export-stream` receipts semantically identical, `6/6` patched `nanoda` summary JSONs byte-identical to Windows, `9/9` stdouts identical, `0` visible arena files during run confirming immediate POSIX `unlink`, `0` leftovers, `majflt = 0` with the arena on `tmpfs` (on `ext4` `/var/tmp` the Disk runs show `7`/`20`/`81` major faults, i.e. arena pages served from page cache), `4/4` `sorryAx` controls PASS):

| Export (`lean4export 3.1.0`) | Linux `lean-export-stream` | Unpatched / RAM / Disk Wall (s) | Unpatched / RAM / Disk `ru_maxrss` (MiB) | RAM → Disk `RssAnon` (MiB) | `RssAnon` Drop | RAM → Disk `VmData` (MiB) | Visible Arena Files During Run |
|---|---:|---:|---:|---:|---:|---:|---:|
| `DVRConductorNoGoingUp` | 530 ms (64.9 MiB/s) | 2.10 / 2.26 / 2.50 | 46.6 / 46.6 / 40.0 | 44.8 → **10.9** | **4.10×** | 90.4 → 45.6 | **0** |
| `KroneckerFpCert` | 1,471 ms (65.9 MiB/s) | 8.24 / 8.98 / 9.51 | 112.3 / 112.8 / 106.5 | 111.1 → **17.7** | **6.27×** | 154.0 → 54.9 | **0** |
| `PostRHAbelianClosure` | 6,364 ms (69.9 MiB/s) | 60.2 / 65.2 / 71.9 | 532.2 / 532.3 / 443.4 | 526.7 → **61.9** | **8.51×** | 812.6 → **102.8** (`7.90×`) | **0** |

> **Important Linux `MAP_SHARED` Filesystem Caveat (`X1`, [`receipts/linux_20261128/x1_arena_tmpfs_vs_ext4.log`](receipts/linux_20261128/x1_arena_tmpfs_vs_ext4.log)):** Because `ExprStore::File` maps unlinked files with `MAP_SHARED`, Linux accounting of the `384 MiB` PostRH arena depends on the filesystem hosting `disk_arena_dir`:
> - On **`ext4` (`/var/tmp`, recommended):** `RssAnon = 60.5 MiB`, **`RssFile = 381.2 MiB`**, `RssShmem = 1.1 MiB`, `VmHWM = 443.2 MiB` (`74.7 s`) — the arena lives in **kernel-reclaimable page cache**, so cold proof pages can be evicted cleanly under RAM pressure (at a large speed cost once the working set no longer fits, see `X2` below).
> - On **`tmpfs` (`/tmp` on many distros, avoid when RAM-constrained):** `RssAnon = 59.9 MiB`, `RssFile = 2.1 MiB`, **`RssShmem = 380.4 MiB`**, `VmHWM = 443.2 MiB` (`73.1 s`) — `RssAnon` drops identically, but without swap the arena remains resident and non-reclaimable in `RssShmem`.
> - Avoid **NFS**, where unlinked open files create `.nfs*` silly-rename entries.
>
> A hard-limit check (`X2`, PostRH, cgroup `MemoryMax` = 320 MiB / 160 MiB < `VmHWM`, no swap) confirmed the difference: RAM mode and a `tmpfs` arena are OOM-killed within ~5 s, while an `ext4` arena is not OOM-killed (`oom_kill = 0`, ~140k major faults) but thrashes (~92 % system time) and did not finish within 480 s versus 74–76 s unconstrained — reclaimability protects against OOM, it does not make a too-small RAM budget fast.

The Linux verification rounds also surfaced four real Linux build defects (`D2`: Linux Lean 4.33.1 `leanc -leanshared` omitting `-lleanshared`; `D3`: `build.py` prepending `<sysroot>/bin` to `PATH` causing `--cc clang` to hit Lean's headerless bundled `clang`; `D4`: `c_lean/Makefile` omitting `#include <lean/lean.h>` from `generated_abi_check.h`; `D5`: missing `-Wl,-rpath,<sysroot>/lib/lean` RUNPATH needed to execute without `LD_LIBRARY_PATH` as in CI), all of which are **now fixed in `c_lean/build.py` and `c_lean/Makefile`**. With those fixes applied on Linux, both `gcc 15.2.0` and Ubuntu `clang 21.1.8` compiled `ReadonlyArchive_portable.c` with `-Wall -Wextra -Werror` (`0` warnings), `Makefile` + `BUILD_DIR` clean-protection passed, and **all `5/5` live POSIX `mmap` + RUNPATH runtime tests passed** (`ZeroCommitSlice [POSIX]: mapped=1 bytes=6848 fallbacks=0`, reuse accounting `compiled=0, reused_existing=1`, positive-control symlink escape rejecting outside target while mapping in-archive `ArchBase`, and `LeanXRayDump` starting without `LD_LIBRARY_PATH`).

*(Historical Alpöge RH live-cut figures cited in the bundled tool paper — `897`-module Stage 2/3 cones, `1,843–2,256` decls/s sweep, and `0.84 s` CSR scan — are companion-archive receipts from Paper 2 `zenodo_release_v2.0.0`, DOI `10.5281/zenodo.24584643`, rather than regenerated inside `receipts/` here.)*

## Quick Start

### 1. Python CLI & Tests (`Python 3.10+`)
```bash
python -m pip install -r python/requirements.txt
python -m unittest discover -s python/tests -p "test_*.py" -v
python python/lean_dag_audit.py --root /path/to/lean/src --target Main --out audit.json
python python/stream_export_audit.py --export /path/to/file.export --self-test --out stream.json
```

### 2. Rust Streaming Auditor (`lean-export-stream`)
```bash
cd rust/lean-export-stream
RUSTFLAGS="-D warnings" cargo test --release
cargo run --release -- --export /path/to/file.export --liveness --out liveness.json
# Note: passing --permit replaces the default {propext, Classical.choice, Quot.sound} whitelist.
```

### 3. C / Lean 4.33.1 Tools (`ZeroCommitSlice` & `LeanXRayDump`)
```bash
# Cross-platform Python builder (validates pinned Lean 4.33.1 / 819816b2 sysroot & 2-arg C ABI):
python c_lean/build.py --lean-sysroot /path/to/lean-4.33.1 --cc gcc
# Or on Linux/POSIX via Makefile:
make -C c_lean LEAN_SYSROOT=/path/to/lean-4.33.1
```

### 4. Upstream `nanoda_lib` 3-Patch Series (`0da9f98f`)
See [`rust/nanoda_patches/README.md`](rust/nanoda_patches/README.md).

## Epistemic Boundaries

1. **Pre-flight structural auditing vs. full typechecking:** `lean-export-stream` and `stream_export_audit.py` check NDJSON 3.1.0 grammar, duplicate JSON keys, contiguous IDs, back-references across all record kinds, SHA-256 digests, and exact tagged-component axiom **names** (they do **not** verify axiom types/universe signatures and do **not** perform dependent typechecking). Single-pass mode avoids an expression DOM; `--liveness` stores the expression DAG in $O(\#\text{exprs})$ memory.
2. **Source-level hygiene scope (`lean_dag_audit.py`):** Scans `.lean` files under `--root` with lexer-aware comment/string stripping and regex heuristics (`decls_regex`); it does not inspect external Lake dependencies and is not a substitute for `#print axioms`.
3. **Advisory structure auditing & batch reuse (`LeanXRayDump.lean`, `SliceFrontendV2_OSS.lean`):** `advisoryNoProjOrListedElimInCone` is strictly syntactic; any candidate field deletion still requires recompiling and kernel-checking the transitive import closure. In `SliceFrontendV2_OSS.lean`, reusing pre-existing `.olean` files in `--out-dir` (`reused_existing`) skips source-hash invalidation and is intended for resuming interrupted runs into a dedicated output directory (start from a fresh output directory for clean builds); on POSIX, read-only archive `.olean` files and `disk_arena_dir` parent directories must remain under trusted, non-concurrently-mutated storage with adequate disk space.
4. **Platform test coverage:** All Python (`8/8` + `12/12` tampers), Rust (`lean-export-stream`: 2 Rust unit tests (`cargo test` reports 2 passed, verifying 32 assertions) + `3/3` real exports), upstream `nanoda_lib` 3-patch (`58/58` + A/B benchmarks + `4/4` `sorryAx` controls + theorem-unfold ablation), and C/Lean 4.33.1 (`ReadonlyArchive_portable.c` `-Wall -Wextra -Werror` with generated 2-arg ABI check, `LeanXRayDump` `3/3` compile-time selftests, and live `SliceFrontendV2_OSS` runtime tests) suites have been executed and verified on **both Windows x86_64 and Linux x86_64** (Ubuntu 26.04.1, `gcc 15.2.0`, Ubuntu `clang 21.1.8`; receipts in `receipts/` and `receipts/linux_20261128/`). Three Linux build defects exposed during initial Linux testing (`D2` `-lleanshared`, `D3` system `clang` resolution before `<sysroot>/bin`, `D4` `Makefile` `#include <lean/lean.h>`) have been fixed directly in `c_lean/build.py` and `c_lean/Makefile`. On Linux, `disk_arena_dir` should be placed on a disk-backed filesystem (e.g., `/var/tmp` on `ext4`/`XFS`), not `tmpfs` or NFS. macOS has not been tested locally.
5. **Provenance & License:** Copyright 2026 **Robert Kadlec** (Masaryk University, Brno, Czech Republic; `kadlecr@mail.muni.cz`; ORCID `0009-0003-9245-8130`), licensed under [`LICENSE`](LICENSE) (Apache-2.0); see [`NOTICE`](NOTICE) and [`AI_DISCLOSURE_AND_PROVENANCE.md`](AI_DISCLOSURE_AND_PROVENANCE.md).


## Permanent Zenodo Archive

- **Zenodo Record (v2.1.0):** [https://zenodo.org/records/24637931](https://zenodo.org/records/24637931) (Version DOI: `10.5281/zenodo.24637931`)
- **Concept DOI (All versions):** `https://doi.org/10.5281/zenodo.24637930`
