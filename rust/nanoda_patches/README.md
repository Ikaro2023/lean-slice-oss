# Upstream Patches for `nanoda_lib` (`0.4.32`, commit `0da9f98feadd3a0a2ef4b3dbcf52a298a6fef929`)

This self-contained 3-patch series targets **pristine upstream `ammkrn/nanoda_lib` v`0.4.32`** at pinned commit:
- **Upstream repository:** `https://github.com/ammkrn/nanoda_lib` (Apache-2.0)
- **Pinned base commit:** `0da9f98feadd3a0a2ef4b3dbcf52a298a6fef929`

No Lean 4 kernel typechecking rules are modified (no intended semantic change; verified by identical verdicts across unpatched `0da9f98f`, patched RAM, and patched Disk modes on three Lean 4.33.1 exports plus `58/58` unit tests).

## Patch Series

1. **`0001-Add-file-backed-mmap-ExprStore-arena-with-private-st.patch`** (Prerequisite file-backed arena):
   - Adds `memmap2 = "=0.9.9"` and `crate::disk_expr::{Disk, ExprStore}` behind `LeanDag::exprs` (defaulting to `ExprStore::Mem` for all existing callers).
   - **Storage-integrity boundary:**
     - **Windows:** creates each backing file exclusively (`create_new(true)`) with `share_mode(0)`, denying concurrent external opens/truncations while mapped.
     - **Unix/POSIX:** creates the arena directory exclusively with mode `0700`, creates each backing file exclusively (`O_CREAT | O_EXCL`) with mode `0600`, and immediately unlinks the path after `mmap` succeeds while holding the open `File` descriptor so no external process can open or truncate the backing inode.
   - **Error propagation & cleanup:** `Parser::go1` uses `ExprStore::try_insert_full` so disk-full and 31-bit index-capacity (`MAX_DISK_EXPRS = 2^31`) errors return `Err(...)` instead of panicking; lifetime-free `DiskBacking::drop` unmaps/closes handles before removing created backing files and the empty arena directory (never recursive deletion).

2. **`0002-Fix-W2-1-axiom-reporting-tagged-axiom-whitelist-rece.patch`** (`W2-1` + tagged identity + flushed atomic receipts):
   - Fixes `ExportFile::pp_selected_declars(None)` emitting `"1 pretty printer errors: [Unable to print axioms]"` when `print_axioms: true` and `pp_to_stdout: false` without `pp_output_path`.
   - Switches `PpDestination::write_line` to `write_all` and calls `flush()` before counting/returning `pp_errs`.
   - Compares `permitted_axioms` against exact Lean `Name::Str` component sequences (defeating single-component `«Quot.sound»` and empty-component `«».propext` dotted-string collisions) and exports `NameComponent` (`{"str": ...}` / `{"num": ...}`) via `exported_axiom_components()`.
   - Adds optional `"axioms_json_path"` to `Config`, written atomically via sibling temp file + `sync_all` + `rename` with anti-aliasing guards against `config_path`, `export_file_path`, and `pp_output_path`.
   - Adds 3 unit regression tests: `w2_1_no_unable_to_print_axioms_when_pp_disabled`, `w2_1_pp_to_file_flushes_nonempty_axioms`, and `b3_single_component_dotted_axiom_rejected`.

3. **`0003-O-02-expose-disk_arena_dir-for-single-file-exports-a.patch`** (`O-02` single-file `disk_arena_dir` + per-check unfold telemetry):
   - Adds optional `"disk_arena_dir": "<fresh-dir>"` to `Config` so single-file `nanoda_bin` checks can back `LeanDag::exprs` with `ExprStore::File`.
   - Adds per-`ExportFile` atomic telemetry `theorem_unfolds` incremented in `TypeChecker::unfold_def` **only after** universe-arity matching succeeds on a `Declar::Theorem`.
   - Reports actual `ExportFile::is_disk_arena()` and `ExportFile::disk_arena_bytes()` in `axioms_json_path` and `NANODA_REPORT_STATS=1`.
   - Adds `o02_disk_arena_dir_matches_ram_on_nonempty_export` (non-empty valid NDJSON 3.1.0 with axiom + def + theorem checked identically on RAM and Disk with RAII temp cleanup and verified zero leftover arena files).

## Applying & Testing from Clean Upstream

```bash
git clone https://github.com/ammkrn/nanoda_lib.git nanoda_upstream
cd nanoda_upstream
git checkout 0da9f98feadd3a0a2ef4b3dbcf52a298a6fef929

for p in /path/to/lean-slice-oss/rust/nanoda_patches/000*.patch; do
  git apply --check --whitespace=error "$p"
  git apply "$p"
done

cargo test --release
cargo build --release --bin nanoda_bin
```

## Operational Note for Linux (`disk_arena_dir` Filesystem Choice)

Because `ExprStore::File` maps unlinked backing files with `MAP_SHARED` (`MmapMut`), Linux kernel memory accounting and reclaimability depend directly on the filesystem backing `disk_arena_dir` (measured in `receipts/linux_20261128/x1_arena_tmpfs_vs_ext4.log` on `PostRHAbelianClosure.export`, `384 MiB` arena):
- **Disk-backed filesystem (recommended, e.g., `/var/tmp` on `ext4` / `XFS`):** `RssAnon = 60.5 MiB`, **`RssFile = 381.2 MiB`**, `RssShmem = 1.1 MiB`, `VmHWM = 443.2 MiB` — the 381 MiB expression arena lives in **kernel-reclaimable page cache** (`RssFile`), so under memory pressure Linux can evict cold proof-body pages cleanly to disk (at a large speed cost once the working set no longer fits, see `X2` below).
- **`tmpfs` (e.g., `/tmp` on many distros, avoid when RAM-constrained):** `RssAnon = 59.9 MiB`, `RssFile = 2.1 MiB`, **`RssShmem = 380.4 MiB`**, `VmHWM = 443.2 MiB` — `RssAnon` drops identically, but without swap the 380 MiB arena stays resident in non-reclaimable `RssShmem`.
- **NFS (avoid):** immediately unlinked open files on NFS generate `.nfs*` silly-rename entries while mapped.

A hard-limit check (`X2`, PostRH, cgroup `MemoryMax` = 320 MiB / 160 MiB < `VmHWM`, no swap) confirmed the difference: RAM mode and a `tmpfs` arena are OOM-killed within ~5 s, while an `ext4` arena is not OOM-killed (`oom_kill = 0`, ~140k major faults) but thrashes (~92 % system time) and did not finish within 480 s versus 74–76 s unconstrained — reclaimability protects against OOM, it does not make a too-small RAM budget fast.

Pass `--arena-base-dir /var/tmp` to `bench_nanoda_ab.py` on Linux to place `disk_arena_dir` on disk-backed storage and sample `RssAnon`, `RssFile`, `RssShmem`, `VmHWM`, `VmData`, and mount `fstype`.

## Reproducing the A/B Benchmark & 4-Control Policy Suite

```bash
python rust/nanoda_patches/bench_nanoda_ab.py \
  --nanoda /path/to/patched/nanoda_bin \
  --unpatched-nanoda /path/to/unpatched_0da9f98f/nanoda_bin \
  --export dvr=/path/to/DVRConductorNoGoingUp.export \
  --export kronecker=/path/to/KroneckerFpCert.export \
  --export postrh=/path/to/PostRHAbelianClosure.export \
  --receipts-dir receipts
  # On Linux, add: --arena-base-dir /var/tmp
```

Measured single-threaded **Windows** results (`receipts/nanoda_patches_ab_benchmark.json`, `0` pretty-printer errors on all patched runs, `0` leftover arena files, `4/4` paired schema-valid `sorryAx` controls passed on RAM and Disk):
- `DVRConductorNoGoingUp.export` (`34.38 MiB`): RAM commit `66.08 MiB` → Disk **`13.79 MiB`** (`4.79×`), WS `51.29 → 41.76 MiB`, time `1.39 → 1.51 s`, `94` theorem unfolds.
- `KroneckerFpCert.export` (`96.98 MiB`): RAM commit `131.21 MiB` → Disk **`31.52 MiB`** (`4.16×`), WS `111.51 → 111.91 MiB`, time `6.32 → 6.47 s`, `258` theorem unfolds.
- `PostRHAbelianClosure.export` (`445.01 MiB`): RAM commit `1,020.07 MiB` → Disk **`69.70 MiB`** (`14.64×`), WS `734.19 → 436.25 MiB` (`1.68×`), time `44.32 → 46.98 s` (unpatched `47.60 s`), `1,211` theorem unfolds.

Measured single-threaded **Linux x86_64** results (`receipts/linux_20261128/linux_nanoda_ab_benchmark.json`, Ubuntu 26.04.1 / kernel `7.0.0-38-generic` / AMD EPYC 7713P; `6/6` summary JSONs byte-identical to Windows, `0` visible arena files during run confirming immediate POSIX `unlink`, `0` leftovers, `majflt = 0` with the arena on `tmpfs` (on `ext4` `/var/tmp` the Disk runs show `7`/`20`/`81` major faults, i.e. arena pages served from page cache), `4/4` `sorryAx` controls PASS):
- `DVRConductorNoGoingUp.export`: RAM `RssAnon 44.76 → 10.91 MiB` (**`4.10×`**), `VmData 90.35 → 45.63 MiB`, `ru_maxrss 46.58 → 40.01 MiB`, time `2.26 → 2.50 s`, `94` unfolds.
- `KroneckerFpCert.export`: RAM `RssAnon 111.11 → 17.73 MiB` (**`6.27×`**), `VmData 153.95 → 54.92 MiB`, `ru_maxrss 112.82 → 106.45 MiB`, time `8.98 → 9.51 s`, `258` unfolds.
- `PostRHAbelianClosure.export`: RAM `RssAnon 526.72 → 61.86 MiB` (**`8.51×`**), `VmData 812.61 → 102.81 MiB` (**`7.90×`**), `ru_maxrss 532.28 → 443.44 MiB`, time `65.24 → 71.87 s` (unpatched `60.20 s`), `1,211` unfolds (`X1` on `ext4` `/var/tmp` confirms `381.2 MiB` moves into kernel-reclaimable `RssFile`, whereas `tmpfs` `/tmp` accounts `380.4 MiB` in `RssShmem`).
