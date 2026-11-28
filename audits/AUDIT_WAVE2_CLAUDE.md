# Wave 2 re-verification of `lean_slice_oss_20261128`: PASS_WITH_MINOR_NOTES

All four Wave 1 blockers are closed and all 21 moderate findings are resolved; the one stale item left (the three reproducer receipts) should be fixed before tagging.

**Limits.** This was static inspection only, per the brief:
- No test was run; the 8 Python tests pass by hand-trace.
- No SHA-256 was recomputed, so both `script_sha256` fields are unverified.
- The PDF could not be opened (`pdftoppm` missing), so it was not compared to the `.tex`.
- Rust and C internals were checked only by grep, and nothing was looked up online.

## B1–B4

| ID | Status | Evidence |
|---|---|---|
| B1 | CLOSED | The fixture now carries `"isUnsafe":false` (`rust/nanoda_patches/bench_nanoda_ab.py:259-265`). Positive controls are asserted at `:279-281`, and the exact `unpermitted axiom "sorryAx"` check is at `:291-296`. The receipt has all four controls: permitted exits 0 with `["sorryAx"]` (`receipts/nanoda_patches_ab_benchmark.json:409,428-430` and `:462,481-483`), forbidden exits 1 with the whitelist diagnostic (`:447,454` and `:500,507`). |
| B2 | CLOSED | `receipts/o02_python_benchmark_receipt.json:4` has `script_sha256`, `:22-33` and `:39-43` are sorted, `:75` is 6.738, `:79-80` is 12 of 12. Every error string and line number matches the shipped fixtures (`python/stream_export_audit.py:405-454`), and the reason check is at `:462`. Record counts sum to the 685,168 lines and agree with the Rust receipt. |
| B3 | CLOSED | `AI_DISCLOSURE_AND_PROVENANCE.md:13-15` now reports both Wave 1 verdicts as FAIL with the right finding counts; the Codex report is non-empty and ends in FAIL (`audits/AUDIT_CODEX_LEAN_SLICE_OSS.md:58`). Line `:17` still needs finalising (notes 1 and 2). |
| B4 | CLOSED, one count wrong | Both controls are now described as passing (`ConLecheNestedRepro.lean:2-8`, `ConLecheMutualRepro.lean:2-8`), matching their receipts. Counts 26/31 and 18/27 are exact. The issue report says "declines", "suffices" and states non-isolation (`CON_LECHE_ISSUE_REPORT.md:1,11`); versions are reconciled at `:45-52`. The Mutual total is wrong (note 1). |

## M1–M21

All 21 are closed.

- **M1–M4:** closed as in the B4 row; the unsourced "resolved upstream" attribution is gone.
- **M5–M6:** closed in Python. Tagged components are at `stream_export_audit.py:23-29`; meta must be first, once and 3.1.x (`:147-168`); unknown or multi-key records are rejected (`:371`); duplicate keys at `:40-49`; inductive and quot references at `:332-369`. The name-only limit is stated at `README.md:73`.
- **M7–M8:** closed. Char literals, `sorryAx`, unanchored `axiom`, `decide +native` and `bv_decide` are handled (`lean_dag_audit.py:20-23,78-86`); the import regex is fixed (`:35`); an unknown target or empty root exits 2 (`:197,209`).
- **M9:** closed. `test_suite.py` has 8 tests, including the diamond-plus-cycle graph (`:33-47`) and a CSR scan test (`:116-141`).
- **M10–M11:** closed. The bench takes `--export` arguments, and `o04` now comes from the shipped `--archive` mode with sorted keys. Table 1 and `tex:77` match it (976/969/225, 794, 803, 828 modules with 0 external imports).
- **M12–M13:** closed. Historical figures are labelled as companion-archive receipts with a DOI (`README.md:40`, `tex:40,87,90,154`). The OOM claim is gone.
- **M14–M16:** closed. The ratio is renamed "Modeled Ratio", all three working sets and timings are reported, "completeness" replaces "soundness", and an unpatched baseline is in the receipt. Every figure in the README table, paper Table 3 and `rust/nanoda_patches/README.md:60-62` matches the receipts.
- **M17–M20:** closed. CI now builds against real Lean 4.33.1 and the docs say it was not run locally. Copyright and authorship name Kadlec only (`NOTICE:2`, `tex:14`, `CITATION.cff:9-10`). Cooper–Harvey–Kennedy is cited, and all 11 bibliography entries are cited. No MB or GB remains outside `audits/`.
- **M21:** closed, and my Wave 1 doubt was wrong. In the 4.33.1 source found in a sibling scratch project (`…/leanprover--lean4---v4.33.1/src/lean/Lean/Declaration.lean:483-488`), `value?` returns `none` on both `.thmInfo` and `.opaqueInfo` unless `allowOpaque` is true. `tex:48` is correct as written.

## Remaining defects

No blocking defects. One moderate:

1. **The three reproducer receipts predate the header rewrite.**
   - `ConLecheMutualRepro.lean` has 28 lines (9 header, 19 code). "29" appears at its own `:2`, `CON_LECHE_ISSUE_REPORT.md:56`, `tex:147` and receipt `:44`.
   - The `*_VERIFICATION.json` files are the oldest in the tree by the Glob tool's modification-time ordering, older than the `.lean` files, so their `source_sha256` and `olean_sha256` cannot match the shipped sources. This is inferred, not recomputed.
   - `AI_DISCLOSURE…md:17` says receipts were "regenerated from the shipped CLIs", which is not true of these three; no driver for them is shipped.
   - Fix: regenerate the three receipts, or mark them historical and correct "29" to "28".

Minor notes:

2. **Wave 2 pointer.** `AI_DISCLOSURE…md:17` links `audits/AUDIT_WAVE2_REVERIFY.md`, which does not exist, and `audits/AUDIT_WAVE2_CODEX.md` is empty. Finalise both before tagging; an empty audit file was part of the original B3.
3. **">1 GiB" is contradicted by the receipt.** `tex:19` and `tex:34` say ">1 GiB"; the receipt shows 1,020.05 to 1,020.07 MiB, which is 0.996 GiB. Use "≈1 GiB".
4. **Citations.**
   - `tex:189` names "A. M. McKernan" as the nanoda author. Nothing in the tree supports that, and from memory the upstream author publishes as Chris Bailey. Verify, or cite by handle.
   - `tex:162` (Alpöge) and `tex:168` (con-leche) have no URL.
   - `CITATION.cff` has no `repository-code`.
5. **Rust receipts may predate the final `lib.rs`.** By the same modification-time ordering, `lib.rs` was touched after the three `rust_stream_*.json` receipts, which carry no binary hash. Their keys match the shipped code; I could not confirm more.
6. **Smaller items.**
   - The Codex report embeds `C:/Users/OFFICE3/…` paths (`:36`); receipts themselves have none.
   - No licence headers in source files.
   - The archive file counts 175,173, 175,180 and 175,187 are still unexplained (`tex:19,90`).
   - The `unsafe` regex is still line-anchored (`lean_dag_audit.py:24`).
   - `disk_forbidden` shows a 0 MiB arena, so it proves rejection with the disk option set, not with the disk store live.

**Verdict: PASS_WITH_MINOR_NOTES**
