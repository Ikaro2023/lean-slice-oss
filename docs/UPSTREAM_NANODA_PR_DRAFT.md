# Upstream PR Draft for `ammkrn/nanoda_lib`

**Target repository:** `https://github.com/ammkrn/nanoda_lib`  
**Author:** Robert Kadlec (Masaryk University, Brno, Czech Republic; `kadlecr@mail.muni.cz`; ORCID `0009-0003-9245-8130`), November 28, 2026  
**Base commit:** `0da9f98feadd3a0a2ef4b3dbcf52a298a6fef929` (`v0.4.32`)  
**Patch series:** `rust/nanoda_patches/0001..0003*.patch` (pure LF, `git -c core.autocrlf=false apply --cached --check --whitespace=error` verified, `58/58` `cargo test --release` passing on both Windows and Linux x86_64)

---

## Suggested PR Title
`Fix W2-1 axiom reporting without pp output, harden axiom whitelist matching, and add optional file-backed mmap ExprStore (disk_arena_dir)`

## Suggested PR Description

### Summary
While running `nanoda_bin` on large single-file Lean 4.33.1 `lean4export 3.1.0` exports (up to `445 MiB` / `8.23M` unique expressions) on 32 GiB workstations, we ran into three practical issues that this minimal 3-commit series resolves with **no intended change to kernel typechecking semantics**:

1. **Commit 1 (`0001`): Optional file-backed `mmap` expression interning (`crate::disk_expr::{Disk, ExprStore}`)**
   - Adds `ExprStore::File(Box<Disk>)` behind `LeanDag::exprs` while keeping `ExprStore::Mem` as the unchanged default.
   - Enforces a private backing-storage boundary: on Windows, `create_new(true)` + `share_mode(0)`; on Unix/POSIX, exclusive `0700` directory + `0600` `O_CREAT|O_EXCL` backing files immediately unlinked after `mmap` while open file descriptors keep the inodes alive.
   - Uses a lifetime-free `DiskBacking` drop guard for clean handle/file teardown and propagates I/O and 31-bit index-limit (`2^31`) errors through `try_insert_full` in `Parser::go1`.

2. **Commit 2 (`0002`): Fix `Unable to print axioms` when `pp_to_stdout: false`, harden axiom whitelist matching, and add atomic `axioms_json_path`**
   - Fixes `ExportFile::pp_selected_declars(None)` emitting `"1 pretty printer errors: [Unable to print axioms]"` when `print_axioms: true` and `pp_to_stdout: false` without `pp_output_path`.
   - Switches `PpDestination::write_line` to `write_all` and calls `flush()` before counting/returning `pp_errs`.
   - Hardens `Parser::axiom_permitted` to match exact Lean `Name::Str` component sequences rather than flattened dotted display strings (rejecting spoofed single-component names like `«Quot.sound»` when `"Quot.sound"` is permitted), and exposes `ExportFile::exported_axiom_components()`.
   - Adds optional `axioms_json_path` written atomically (`create_new` sibling temp + `sync_all` + `rename`) with anti-aliasing checks against `config_path`, `export_file_path`, and `pp_output_path`.
   - Adds 3 unit regression tests (`w2_1_no_unable_to_print_axioms_when_pp_disabled`, `w2_1_pp_to_file_flushes_nonempty_axioms`, `b3_single_component_dotted_axiom_rejected`).

3. **Commit 3 (`0003`): Expose `disk_arena_dir` in `Config` + per-`ExportFile` `theorem_unfolds` telemetry**
   - Adds optional `"disk_arena_dir"` to `Config` so single-file `nanoda_bin` runs can opt into `ExprStore::File`.
   - Adds per-`ExportFile` atomic counter `theorem_unfolds` incremented in `TypeChecker::unfold_def` only after universe-arity matching succeeds on a `Declar::Theorem`.
   - Adds non-empty RAM-vs-Disk equivalence and clean-drop unit test (`o02_disk_arena_dir_matches_ram_on_nonempty_export`).

### Measured Results (Lean 4.33.1 Exports, Single-Threaded Windows & Linux x86_64)
- **Windows:**
  - `DVRConductorNoGoingUp.export` (`34.38 MiB`, `8,410` decls): peak commit `66.08 → 13.79 MiB` (**4.79×**), peak WS `51.29 → 41.76 MiB`, `0` pp errors, `94` theorem unfolds.
  - `KroneckerFpCert.export` (`96.98 MiB`, `20,441` decls): peak commit `131.21 → 31.52 MiB` (**4.16×**), peak WS `111.51 → 111.91 MiB`, `0` pp errors, `258` theorem unfolds.
  - `PostRHAbelianClosure.export` (`445.01 MiB`, `63,537` decls): peak commit `1,020.07 → 69.70 MiB` (**14.64×**), peak WS `734.19 → 436.25 MiB` (**1.68×**), `0` pp errors, `1,211` theorem unfolds.
- **Linux x86_64 (Ubuntu 26.04.1, kernel `7.0.0-38-generic`, AMD EPYC 7713P, `rustc 1.96.0`):**
  - `DVRConductorNoGoingUp.export`: `RssAnon 44.76 → 10.91 MiB` (**4.10×**), `VmData 90.35 → 45.63 MiB`, `ru_maxrss 46.58 → 40.01 MiB`, `0` visible arena files during run, `0` leftovers.
  - `KroneckerFpCert.export`: `RssAnon 111.11 → 17.73 MiB` (**6.27×**), `VmData 153.95 → 54.92 MiB`, `ru_maxrss 112.82 → 106.45 MiB`, `0` visible arena files during run, `0` leftovers.
  - `PostRHAbelianClosure.export`: `RssAnon 526.72 → 61.86 MiB` (**8.51×**), `VmData 812.61 → 102.81 MiB` (**7.90×**), `ru_maxrss 532.28 → 443.44 MiB`, `majflt = 0` (arena on `tmpfs`; `81` on `ext4`), `0` visible arena files during run (confirming immediate POSIX `unlink`), `6/6` summary JSONs byte-identical to Windows.
  - **Filesystem accounting note (Linux `MAP_SHARED`):** On `ext4` (`/var/tmp`), the `384 MiB` arena resides in kernel-reclaimable page cache (`RssFile = 381.2 MiB`, `RssAnon = 60.5 MiB`, `RssShmem = 1.1 MiB`, `VmHWM = 443.2 MiB`), whereas on RAM-backed `tmpfs` (`/tmp` without swap) it stays in `RssShmem = 380.4 MiB` (`RssAnon = 59.9 MiB`, `RssFile = 2.1 MiB`, `VmHWM = 443.2 MiB`). For real memory-pressure relief on Linux, `disk_arena_dir` should be placed on a disk-backed filesystem (e.g., `/var/tmp` on ext4/XFS, avoiding `tmpfs` and NFS). Under a hard cgroup limit below `VmHWM` (320 / 160 MiB, no swap) the `ext4` arena avoided the OOM kill that hit RAM mode and `tmpfs` within ~5 s, but thrashed (~92 % system time) and did not finish within 480 s (vs. 74–76 s unconstrained).
- All verdicts match unpatched `0da9f98f` identically on both OSes; a 4-control paired schema-valid `sorryAx` policy suite passed on both RAM and Disk on both Windows and Linux.
- In a separate ablation experiment disabling theorem-body unfolding (`NANODA_DISABLE_THEOREM_UNFOLD=1`), `PostRHAbelianClosure.export` identically hard-failed typechecking on **2 Mathlib declarations (`Rat.instEncodable._proof_3` and `Rat.instEncodable`, `self.def_eq(u, v)`)** on both Windows and Linux, demonstrating why file-backed `mmap` paging is needed instead of permanent theorem-body deletion.

*(Happy to split Commit 2 and Commits 1+3 into two separate PRs if preferred!)*
