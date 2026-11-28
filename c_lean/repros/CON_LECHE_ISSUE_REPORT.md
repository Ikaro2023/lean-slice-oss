# Zero-Mathlib Reproducer for `con-leche` / `con-ron` (v4.36.0) `--verified` Decline on Reflexive Mutual Inductives

## Summary
When checking exports containing `FunctorialResolution.EmbeddedResolution.PrincipalizationCertificate` (from the Alpöge archive, Lean 4.33.1), `con-leche --verified` and `con-ron --verified` (v4.36.0) decline the export with exit code `2` (unsupported in `--verified` mode):
```
con-leche: declined: in-process model of <Name>: reflexive member <Name> (--verified)
```
whereas `lean` (4.33.1), `leanchecker` (4.33.1), and `nanoda_bin` (`nanoda_lib 0.4.32`) accept the exact same declaration and `.export` file.

## Zero-Mathlib Reproducer (`PrincipalizationCertRepro.lean`: 26 lines of Lean code, 31 lines with header)
In this reproducer, a reflexive mutual inductive predicate in `Prop` (whose constructors take function-typed recursive hypotheses `h : ∀ (z : W) (hz : Z z), PCert k ...` over a higher-universe index `W : Type (u + 1)`) suffices to trigger the `reflexive member` decline. Minimality over each individual feature (single vs. mutual, `Prop` vs. `Type`, universe shift) is not isolated by the two passing controls below.

```lean
universe u

namespace PrincipalizationRepro

mutual
  inductive PCert (k : Type u) : ∀ (W : Type (u + 1)), (W → Prop) → Prop
    | base {W : Type (u + 1)} {Z : W → Prop} : PCert k W Z
    | toOrd {W : Type (u + 1)} {Z : W → Prop}
        (h : OCert k W Z) : PCert k W Z
    | loc {W : Type (u + 1)} {Z : W → Prop}
        (U : ∀ z : W, Z z → Type (u + 1))
        (h : ∀ (z : W) (hz : Z z), PCert k (U z hz) (fun _ => True)) :
        PCert k W Z

  inductive OCert (k : Type u) : ∀ (W : Type (u + 1)), (W → Prop) → Prop
    | base {W : Type (u + 1)} {Z : W → Prop} : OCert k W Z
    | desc {W : Type (u + 1)} {Z : W → Prop}
        (H : ∀ z : W, Z z → Type (u + 1))
        (h : ∀ (z : W) (hz : Z z), PCert k (H z hz) (fun _ => True)) :
        OCert k W Z
end

theorem witness (k : Type u) : PCert k PUnit (fun _ => True) :=
  PCert.toOrd OCert.base

end PrincipalizationRepro
```

## Live Verification Receipt (`receipts/PrincipalizationCertRepro_VERIFICATION.json`)
| Tool | Toolchain / Crate | Exit Code | Runtime | Recorded Output |
|---|---|---:|---:|---|
| `lean.exe` | Lean 4.33.1 | **0** | 0.51 s | Accepted |
| `leanchecker.exe` | Lean 4.33.1 | **0** | 1.09 s | Accepted |
| `lean4export.exe` | `lean4export` 3.1.0 (for Lean 4.33.1) | **0** | 0.65 s | `22,669 B` export (`sha256: c658c059...`) |
| `nanoda_bin.exe` | `nanoda_lib` 0.4.32 (unpatched) | **0** | 0.01 s | `Checked 16 declarations with no typechecker errors, 1 pretty printer errors: ["Unable to print axioms"]` (fixed by Patch `0002` in `rust/nanoda_patches/`) |
| `con-leche.exe --verified` | `con-leche` v4.36.0 | **2** | 0.02 s | `declined: in-process model of PrincipalizationRepro.PCert: reflexive member PrincipalizationRepro.PCert (--verified)` |
| `con-ron.exe --verified` | `con-ron` v4.36.0 | **2** | 0.01 s | `declined: in-process model of PrincipalizationRepro.PCert: reflexive member PrincipalizationRepro.PCert (--verified)` |

*(All three `receipts/*Repro_VERIFICATION.json` files were freshly generated directly on the shipped `.lean` files in `c_lean/repros/` under Lean 4.33.1 and external checkers v4.36.0, with exact `source_sha256` and `source_lines` matches.)*

## Passing Control Tests (All 5 Checkers Exit 0)
- `ConLecheNestedRepro.lean` (18 lines of Lean code / 27 lines with header; simple `List`-nested inductive) → all 5 checkers exit `0` (`16` declarations accepted; see `receipts/ConLecheNestedRepro_VERIFICATION.json`).
- `ConLecheMutualRepro.lean` (19 lines of Lean code / 28 lines with header; non-reflexive mutual indexed inductive `CertTree`/`CertForest`) → all 5 checkers exit `0` (`24` declarations accepted; see `receipts/ConLecheMutualRepro_VERIFICATION.json`).
