/-!
Passing control (19 lines of Lean code; 28 lines including header):
Non-reflexive mutual indexed inductive pair (`CertTree` / `CertForest`).

Verified in `receipts/ConLecheMutualRepro_VERIFICATION.json`:
  - `lean` (4.33.1), `leanchecker` (4.33.1), `nanoda_bin`, `con-leche --verified` (v4.36.0),
    and `con-ron --verified` (v4.36.0) ALL exit 0 (accepted: 24 declarations).
Contrasts with `PrincipalizationCertRepro.lean`, which `con-leche --verified` (v4.36.0) declines.
-/
namespace ConLecheRepro

mutual
  inductive CertTree (α : Type u) : Nat → Type u where
    | leaf (a : α) : CertTree α 0
    | node (n : Nat) (children : CertForest α n) : CertTree α (n + 1)

  inductive CertForest (α : Type u) : Nat → Type u where
    | nil : CertForest α 0
    | cons (n : Nat) (head : CertTree α n) (tail : CertForest α n) : CertForest α n
end

def sampleTree : CertTree Nat 1 :=
  CertTree.node 0 (CertForest.cons 0 (CertTree.leaf 42) CertForest.nil)

theorem sampleTree_nonempty : Nonempty (CertTree Nat 1) :=
  ⟨sampleTree⟩

end ConLecheRepro
