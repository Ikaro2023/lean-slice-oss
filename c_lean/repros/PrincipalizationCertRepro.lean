/-!
Zero-Mathlib reproducer (26 lines of Lean code; 31 lines including header) for the
`con-leche --verified` / `con-ron --verified` (v4.36.0) unsupported reflexive mutual
inductive decline observed on `PrincipalizationCertificate` in the Alpöge RH archive.
-/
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
