/-!
Passing control (18 lines of Lean code; 27 lines including header):
Simple `List`-nested inductive type (`PrincipalizationCert`).

Verified in `receipts/ConLecheNestedRepro_VERIFICATION.json`:
  - `lean` (4.33.1), `leanchecker` (4.33.1), `nanoda_bin`, `con-leche --verified` (v4.36.0),
    and `con-ron --verified` (v4.36.0) ALL exit 0 (accepted: 16 declarations).
Contrasts with `PrincipalizationCertRepro.lean`, which `con-leche --verified` (v4.36.0) declines.
-/
namespace ConLecheNestedRepro

inductive PrincipalizationCert where
  | trivial (dim : Nat) : PrincipalizationCert
  | blowup (dim : Nat) (charts : List PrincipalizationCert) : PrincipalizationCert

def sampleCert : PrincipalizationCert :=
  .blowup 2 [.trivial 1, .blowup 1 [.trivial 0]]

theorem sample_cert_nonempty : Nonempty PrincipalizationCert :=
  ⟨sampleCert⟩

theorem sample_cert_is_blowup :
    match sampleCert with
    | .blowup d _ => d = 2
    | .trivial _ => False := rfl

end ConLecheNestedRepro
