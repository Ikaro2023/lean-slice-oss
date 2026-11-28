# Audit of `lean_slice_oss_20261128`: verdict FAIL

Four findings block release: one negative test is vacuous, one receipt is stale and contradicts the "7/7" claim, the disclosure asserts a completed clean audit that the tree does not support, and two reproducer files state the opposite of their own receipts. The measured benchmark tables themselves are accurate against the receipts.

**Limits of this audit.** Shell and web access were denied, so this is static only:
- No test suite was executed; the Python tests pass by hand-trace only.
- No SHA-256 was recomputed, so `source_sha256` in the reproducer receipt is unverified.
- The PDF could not be opened and was not compared to the `.tex`.
- External citations and third-party licences (arXiv:2610.26539, `lsernau/grh-lean`, the Alpöge archive) were not checked online.

Nothing in the tree was modified.

## BLOCKING

**B1. The `sorryAx` rejection test for patched nanoda never reached the axiom whitelist.**
- Claim: `README.md:31` ("rejected injected `sorryAx` (`rc = 1`)") and `paper/leanxray_tool_paper.tex:128` ("`sorryAx` hard-rejected with exit code 1").
- Evidence: `receipts/nanoda_patches_ab_benchmark.json:163,169` shows exit 1 with ``Error: missing field `isUnsafe` at line 1 column 46``, a JSON schema failure.
- Cause: the fixture at `rust/nanoda_patches/bench_nanoda_ab.py:148` omits `isUnsafe` (column 46 is the end of that record), and `:154` asserts only `exit_code != 0`. The same fixture named `propext` would fail identically.
- Fix: add `"isUnsafe":false`, assert stderr names the unpermitted axiom, add a positive control with `propext` exiting 0, and regenerate the receipt. Delete both claims until then.

**B2. The Python benchmark receipt is stale and contradicts "7/7".**
- Claim: `README.md:14` and `tex:113` say 7/7 synthetic tampers rejected and 8.80 MiB peak.
- Evidence: `receipts/o02_python_benchmark_receipt.json:45-69` lists 4 cases; `trustCompiler`, duplicate-axiom and missing-meta are absent.
- The receipt was not produced by the shipped script:
  - Errors cite "line 82" and "line 83" (`:49,55,61,67`), but the shipped fixtures are 1 to 5 lines long (`python/stream_export_audit.py:207-220`).
  - The message "theorem dangling type expr" (`:67`) does not exist in the shipped code (compare `:52`).
  - `counts` and `axioms_found` are unsorted (`:20-36`), while the shipped code sorts them (`:195-196`).
- The 8.80 MiB figure therefore also belongs to a different code version.
- Fix: rerun the shipped script with `--self-test --out` and embed the script's SHA-256 in the receipt.

**B3. The cross-model audit statement is not true of this tree.**
- Claim: `AI_DISCLOSURE_AND_PROVENANCE.md:10` says Codex and Claude reviewed the release and "all blocking and moderate findings were remediated and re-tested."
- Evidence: `audits/AUDIT_CODEX_LEAN_SLICE_OSS.md` is empty, and `audits/AUDIT_CLAUDE_LEAN_SLICE_OSS.md:1-5` contains only CLI error text from a failed invocation. This audit finds open BLOCKING and MODERATE items.
- Fix: state only what happened, with dates and links to the actual reports; drop "all … remediated" until it is true.

**B4. Two "control" reproducers claim failures their receipts refute.**
- `c_lean/repros/ConLecheNestedRepro.lean:2-8` says con-leche v4.36.0 "rejects user-defined nested inductives". `receipts/ConLecheNestedRepro_VERIFICATION.json:27-31` shows exit 0, "accepted 16 declarations".
- `c_lean/repros/ConLecheMutualRepro.lean:2-9` says it "triggers mutual/nested inductive error". `receipts/ConLecheMutualRepro_VERIFICATION.json:26-30` shows exit 0, "accepted 24 declarations".
- `README.md:18` and `CON_LECHE_ISSUE_REPORT.md:52-55` describe the same files as passing controls. The header line counts are also stale ("24-line" for 27 lines, "~25-line" for 29).
- Fix: rewrite both headers as passing controls with the correct counts.

## MODERATE

### con-leche reproducer (item 3)

**M1. "Bug", "rejection" and "regression" overstate a decline.**
- `PrincipalizationCertRepro.lean:3` says "checker bug"; `README.md:18`, `tex:21,145` and the issue report title say "rejection" or "regression reproducer".
- `receipts/PrincipalizationCertRepro_VERIFICATION.json:26-31` shows exit 2, "declined … reflexive member … (--verified)". No receipt shows an earlier version accepting it.
- `CON_LECHE_ISSUE_REPORT.md:57` says upstream already resolved it, which the README and paper omit, and credits "A. Sutherland" with no link.
- Fix: say "declines (unsupported in `--verified` in v4.36.0; resolved upstream at <tag>)", and cite the commit or drop the name.

**M2. "26-line" disagrees with the receipt.**
- `README.md:18`, `tex:21,146`, issue report `:1,10,57` and `PrincipalizationCertRepro.lean:2` say 26 lines; receipt `:44` says `source_lines: 31`, and the file has 31.
- The 26 is lines 6 to 31, excluding the header.
- Fix: "26 lines of code (31 with header)".

**M3. Root cause and minimality are not isolated.**
- Issue report `:11` and `:57` name the "exact trigger" as reflexive plus mutual plus `Prop` plus a higher universe; `tex:146` repeats it.
- The controls change several factors at once, and con-leche's message says only "reflexive member".
- Fix: add one-factor controls with receipts (for example `inductive T : Prop | mk : (Nat → T) → T`), or weaken the claim to "a reflexive member suffices".

**M4. Checker versions are unrecorded and inconsistent.**
- The Version column at issue report `:45-50` has no backing fields in the receipt.
- It lists `lean4export.exe` as 4.33.1 (`:47`), while `README.md:23` and every receipt's `meta` say 3.1.0.
- It lists `nanoda_bin.exe` as 4.36.0 (`:8,48`), while `README.md:17` and `tex:120` say `nanoda_lib 0.4.32`.
- Row `:48` drops the receipt's "1 pretty printer errors: Unable to print axioms" (receipt `:41`).
- Fix: record `--version` output and binary hashes in the receipt and reconcile the names.

### Tamper escapes and correctness (item 1)

**M5. The axiom whitelist compares a dotted display string only (Python and Rust).**
- Name collision: `stream_export_audit.py:83-84,89-90` and `rust/lean-export-stream/src/lib.rs:218-231` join components with ".". A single-component name `"Quot.sound"` (Lean `«Quot.sound»`) passes: `{"in":1,"str":{"pre":0,"str":"Quot.sound"}}` followed by an axiom on name 1. Empty components (`«».propext`) collide the same way.
- No statement check: `:159` and `lib.rs:337` compare names only, so `axiom propext : False` passes.
- Fix: compare component tuples, pin each permitted axiom's type or document "name-only" under Epistemic Boundaries, and add both cases as negative tests.

**M6. Both stream auditors fail open on unrecognised or malformed records.**
- Unknown record kinds are counted as "other" and pass (`stream_export_audit.py:183-184`, `lib.rs:412-414`).
- `inductive` and `quot` references are not validated (`:179-182`; `lib.rs:381-404` reads them only under `--liveness` and silently skips bad ones). `tex:113` claims "strict back-references".
- Expression and level payload chains have no `else` (`:119-145`, `:99-108`), so `{"ie":N,"app":[0,1]}` passes.
- Dispatch takes the first matching key (`:71-183`), so `{"meta":{},"axiom":{…}}` is treated as meta. Duplicate JSON keys are last-wins.
- `meta` is accepted with any non-null value, anywhere, with no format-version check (`:71-73,201`). In Rust, `{"meta":null}` passes (`lib.rs:202-204,427`).
- Only expression IDs are checked for contiguity (`:116`), though `README.md:14` says "contiguous-ID".
- Fix: reject unknown kinds, multi-key records and duplicate keys; validate inductive and quot references; require `meta` first, once, with `format.version == "3.1.0"`.

**M7. The hygiene scan has easy false negatives and no stated boundary.**
- A char literal `'"'` opens string mode at `python/lean_dag_audit.py:76-78`. A `sorry` between two such literals is stripped and never seen.
- `\bsorry\b` (`:21`) does not match `sorryAx`.
- The `axiom` regex is line-anchored (`:24`) and misses `protected axiom`, `@[simp] axiom` and `set_option … in axiom`. `DECL_RE` (`:32-35`) does count the first two, so the tool can contradict itself.
- `native_decide` (`:23`) misses `decide +native` and `bv_decide`.
- Only files under `--root` are scanned, so dependencies are not covered.
- `tex:62` reports "0 forbidden tokens" for three third-party archives. `README.md:62-67` and `tex:150-153` give this scanner no boundary, and `tex:19` itself criticises regex heuristics.
- Fix: lex char and raw-string literals; use `\bsorry(Ax)?\b`, unanchored `\baxiom\b`, `decide\s*\+native` and `bv_decide`; state that this is not `#print axioms`.

**M8. The import regex and target handling can silently shrink cones.**
- `lean_dag_audit.py:36` does not match `public meta import X` and captures `all` from `import all X`. Missing edges inflate `unused_modules_outside_cone`.
- An unknown `--target` is skipped with exit 0 (`:226-228`).
- Fix: use `^\s*(?:(?:public|meta)\s+)*import\s+(?:all\s+)?…`, and exit 2 on an unknown target.

**M9. Test coverage is thinner than disclosed.**
- `AI_DISCLOSURE…md:8` says the Python tools are covered. `scan_mathlib_candidates.py` has no test and CI never imports it (`.github/workflows/ci.yml:20`).
- The dominator test is a 3-node chain (`python/tests/test_suite.py:35-49`), so `intersect` (`lean_dag_audit.py:114-125`) is never exercised.
- Negative tests assert only "not passed" (`stream_export_audit.py:228`, `test_suite.py:64`, `lib.rs:584`), the same pattern that hid B1.
- `AI_DISCLOSURE…md:9` claims "every tamper class".
- Fix: add diamond and cycle graphs, a scan test, reason assertions, and M5 to M7 as regression cases.

**M10. `bench_nanoda_ab.py` is not reproducible by third parties.**
- It has hardcoded `D:\master_upgrade_20261127\…` paths (`:128-130`) and is Windows-only (`:40-41`).
- Fix: take export paths as arguments.

### Receipts and provenance (item 2)

**M11. `o04_cross_archive_audit.json` was not produced by the shipped CLI.**
- `decl_kinds` is in first-seen order (`:8-16`), while the shipped code sorts (`lean_dag_audit.py:310`).
- The file merges three archives (`:2,587,1418`), which the CLI cannot emit (`:352-354`).
- Table 1 and the "0 forbidden tokens" result therefore come from an unshipped version or driver.
- Fix: regenerate with the shipped CLI and ship the driver.

**M12. Many quantitative claims have no receipt in `receipts/`.**
- All of Table 2 and the ZeroCommitSlice figures (`tex:87,90,101-105`; `README.md:11`), although `--receipt` exists (`c_lean/SliceFrontendV2_OSS.lean:374`).
- The OOM run (`README.md:31`; `tex:143`).
- The 0.84 s scan, 14 subgraphs and 806-byte dependency (`README.md:15`; `tex:58`). The scanner is a pure-Python per-line and per-edge loop (`python/scan_mathlib_candidates.py:32-39,54-61`), so sub-second on 1.265M names needs evidence.
- The §2.1 figures (`tex:40`), "56/56" (`tex:120`), and the archive statistics (`tex:19,30-33`).
- Fix: ship the receipts or mark each figure as not receipt-backed.

**M13. Abstract claims are contradicted or unsourced.**
- `tex:19` item (v) says in-RAM checkers exhaust commit above 400 MiB, and `tex:21` says the patch is "eliminating" OOM. The receipt shows RAM mode passing the 445 MiB export (`nanoda_patches_ab_benchmark.json:111-114`).
- `tex:19` attributes the 34 to 445 MiB exports to grh-lean and Chudnovsky. The receipts show local `work_p4`, `o03_kronecker_fp` and `p2_05_grh_closure` paths (`receipts/rust_stream_*.json:2`). Their source repository, commit and module are not documented anywhere.
- Fix: reword (v) as one observed OOM under concurrent load, and document the provenance of each export.

**M14. "Working-set reduction" and the eviction mechanism are overclaimed.**
- `tex:115` and `README.md:27-29` present 2.46× to 3.83× as "peak working-set reduction". It is `total_exprs / (retained + largest single proof)` (`lib.rs:510-512`), a simulated expression-count ratio for a scheme `tex:118` rules out.
- Measured working set in the receipt moved 51.19 to 41.83, 111.58 to 112.09 (worse) and 734.21 to 436.36 MiB (`:9,35,61,87,113,139`).
- `tex:120` and `README.md:33` say the OS evicts the 61 to 75% cold pages. That was not measured, and the commit drop (4.17× to 14.62×) exceeds what evicting the proof-only fraction alone could give (about 2.6× to 3.9×).
- `tex:143` reports only the PostRH speed-up; DVR and Kronecker ran 6.8% and 7.8% slower, each from a single run.
- `tex:115` calls three points a "striking empirical scaling law"; `tex:21` says "proving … cold".
- Fix: rename the ratio, report all three working sets, describe the mechanism as file-backed pages not being charged to commit, and drop "scaling law" and "proving".

**M15. "Soundness" is the wrong property.**
- `README.md:33` ("Key Soundness Finding … break Lean 4 soundness/completeness"), `tex:34` and the `tex:117` title use "soundness". Discarding proof bodies causes false rejections, which is incompleteness, as `tex:118` itself says.
- "Triggered by `Acc.rec`…" (`tex:118`) is not measured: the counter increments on every theorem hit with no cause breakdown (`rust/nanoda_patches/0002-…patch:40-42`).
- Fix: say "completeness", "we measured", and "e.g.".

**M16. "100% / 0 semantic changes" is empirical, not shown.**
- Claimed at `README.md:17`, `AI_DISCLOSURE…md:15` and `tex:123`.
- Evidence is three exports agreeing between two modes of the same patched binary, plus a unit test on an empty export (`0002-…patch:133-163`). There is no comparison against unpatched upstream, and the base commit is unstated.
- Fix: say "no intended semantic change; identical results on 3 exports", and add a non-empty test and an unpatched baseline.

**M17. The POSIX path is compile-checked against a stub and never run.**
- `tex:153` says "is verified via GitHub Actions", `AI_DISCLOSURE…md:16` says "tested", and `README.md:11,55` say cross-platform and macOS.
- `ci.yml:33-50` compiles with `-c` against a hand-written `lean.h`, with no link and no run. The tree has no CI run evidence, and macOS is in no matrix.
- Fix: state exactly that, and add a job using a real toolchain that loads one `.olean`.

**M18. Authorship and copyright are inconsistent.**
- `NOTICE:2` names "Three-AI Formal Verification Collaboration" as copyright holder, `tex:14` lists it as an author, and `CITATION.cff:8-11` lists Kadlec only.
- An unnamed AI collaboration is not an entity that can grant an Apache-2.0 licence, and the venues named at `README.md:19` do not accept AI authors. This is not legal advice.
- Fix: name the human or a legal entity, and keep AI involvement in the disclosure.

**M19. Algorithm misattribution and missing citations.**
- `CITATION.cff:16` says Lengauer–Tarjan; the code is Cooper–Harvey–Kennedy (`lean_dag_audit.py:85-141`, `README.md:13`), which the paper never cites.
- nanoda_lib (which the paper patches), lean4export and con-leche/con-ron are uncited.
- `Chudnovsky2026` and `Sernau2026` (`tex:160,172`) are never `\cite`d.
- `tex:158` titles the archive "Generalized Riemann Hypothesis" while `tex:19,90` and `NOTICE:11` say RH, with no URL anywhere.
- Fix: correct the `.cff`, add the citations and a URL.

**M20. MiB and MB are mixed.**
- README and paper use MiB consistently and correctly (36,050,250 B is 34.38 MiB).
- `AI_DISCLOSURE…md:9` ("`34 MB` to `445 MB`") and `rust/nanoda_patches/README.md:13,29` are off by 4.9% as written. `CITATION.cff:14` says "32 GB" against `README.md:5` "32 GiB". `tex:40` has a lone "76.5 MB".
- All receipt keys (`*_mb`, `throughput_mb_s`) and CLI labels hold MiB values.
- `stream_export_audit.py:251` prints size as decimal MB next to a MiB peak.
- Fix: use MiB throughout and rename the keys to `_mib`.

**M21. Proposition 2.1(1) looks misstated.**
- `tex:48` says `ConstantInfo.value?` returns `none` on `.thmInfo`. `c_lean/LeanXRayDump.lean:72-73` says something different ("hides opaque theorem proofs").
- In the Lean 4 sources I know, `value?` returns `some` for theorems and `none` only for opaques by default. I could not check 4.33.1.
- Fix: verify against `src/Lean/Declaration.lean` at that tag.

## MINOR

- **m1. Stream auditor robustness.**
  - JSON `true`/`false` are accepted as IDs (`stream_export_audit.py:43,77,113`).
  - Non-dict payloads and `"us":null` crash with a traceback instead of a rejection (`:121,151-152`); a missing `--export` file does the same (`:247`).
  - `errors` is unbounded (`:37`) and Rust `--liveness` is O(#exprs) (`lib.rs:162,453-474`), so "bounded-memory" (`tex:13`, `Cargo.toml:6`) means "no expression DOM".
  - `tracemalloc` is not stopped on exception (`:28,186`).
  - "8.80 MiB" is traced heap, not process memory.
- **m2. `lean_dag_audit.py`.**
  - An empty root exits 0, so `--fail-on-forbidden` passes vacuously.
  - Auto-roots are the first five alphabetically (`:223`).
  - `rglob` includes `.lake` and `lakefile.lean` (`:182`).
  - `DECL_RE` misses anonymous instances, `nonrec`/`public`/`meta` and non-ASCII names (`:32-35`), so Table 1 "Decls" (`tex:67`) should be labelled as regex counts.
  - Identical nested prefixes are triple-counted (`o04…json:555-584`).
- **m3. `scan_mathlib_candidates.py`.**
  - No CSR validation; negative indices wrap (`:55-61`).
  - The prefix fallback is inconsistent for depth 3 and above (`:36`).
  - The library filter applies module prefixes to declaration names (`:48`).
  - NumPy is undeclared (no requirements file).
- **m4. Release hygiene.**
  - Receipts embed local absolute paths (`o02…json:3`; `o04…json:4,589,1420`; `rust_stream_*.json:2`).
  - `audits/` holds a session log with local user paths; `.gitignore` covers only `*.log`.
  - `c_lean/build/` and `rust/…/target/` are in the tree and would ship in a zip.
- **m5. Paper details.**
  - `tex:70` labels the row "BlowupJetSurjectivity" but the target is `…Complete` (`o04…json:349`; a different module of the shorter name exists at `:374`).
  - `tex:87` sweeps "N … 0", which is N+1 values.
  - "1,850" decls/s is 1,843 from the stated figures.
  - "19 landmarks" (`tex:40`) against "21/21" (`tex:102`).
  - Five undefined archive file counts (`tex:19,32,87,90`).
  - Simulated cuts (`tex:40`) are not reconciled with measured ones.
- **m6. Metadata.**
  - `CITATION.cff:10` "Ondrej" against "Ondřej"; no repository URL or preferred-citation; version 2.0.0 against crate 0.2.0.
  - No licence headers in any source file.
  - Placeholder patch author `oss@lean-slice.local`.
  - `Makefile:2-5,16` takes `lean` from PATH but headers from `LEAN_SYSROOT`.
  - Python 3.10 is claimed but only 3.12 is tested (`ci.yml:18`).
  - `--permit` replaces the whitelist and the receipt does not record it (`rust/lean-export-stream/src/main.rs:56-60`).

## Checked and consistent

- Every figure in the README benchmark table and paper Table 3 matches `nanoda_patches_ab_benchmark.json` and the three `rust_stream_*.json` receipts, including the ratios, the 1.68× working-set figure and the 4.0% speed-up.
- Paper Table 1 and `tex:77` match `o04_cross_archive_audit.json`.
- Liveness sums and percentages are arithmetically correct, and the Rust receipts match the shipped Rust output format.
- The six per-run nanoda receipts agree with the master file.
- The four named Python files contain no hardcoded paths.
- The dominator algorithm is correct by inspection.
- The nine Rust tamper cases and three Lean selftests exist as described.
- `LICENSE` is the standard Apache-2.0 text.
- The issue report's code block matches the `.lean` file, and its timings and exit codes match the receipt.

**Verdict: FAIL**
