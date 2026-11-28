import Lean

/-!
# LeanXRayDump — Native `.olean` Structure Projection & Eliminator Auditor (Lean 4.33.1)

Replaces fragile source-regex scanning (`phase1c_global_dead_scan.py`) by querying compiled
Lean 4 `Environment` metadata (`Lean.getStructureInfo?`, `info.fieldNames` in exact kernel
projection index order) and performing a complete `Expr` walk that records:
1. Direct constant references (`Expr.const c _`), capturing named projection applications
   `S.field`, constructor references `S.mk`, and eliminators (`S.rec`, `S.casesOn`, `S.recOn`,
   `S.ndrec`, `S.ndrecOn`, `S.below`, `S.brecOn`, `S.noConfusion`).
2. Primitive kernel projection expressions (`Expr.proj S idx e`), which Lean 4 emits for field
   access `b.field` in compiled proof terms and which `Expr.getUsedConstantsAsSet` alone misses.
3. Missing declarations in the environment (reported explicitly and failing CLI exit rather than
   silently truncating the dependency cone).

## Advisory Scope Disclaimer (Addressing M5 Audit)
Absence of projection references and listed eliminators in the reachable cone is a **syntactic
advisory candidate flag** (`advisoryNoProjOrListedElimInCone`), NOT a semantic proof that
deleting fields is safe without code changes: constructor sites (`S.mk`), dependent field types,
defeq checks, and re-elaboration can still fail or require call-site rewrites. Every candidate
cut MUST be validated by recompiling and kernel-checking the affected transitive closure.
-/

open Lean

namespace LeanXRay

structure StructureAudit where
  structName : Name
  isProp : Bool
  totalFields : Nat
  unprojectedFields : List Name
  projectedFields : List Name
  projectedByConst : List Name
  projectedByKernelProj : List Name
  ctorUsedInCone : Bool
  eliminatorsUsedInCone : List Name
  advisoryNoProjOrListedElimInCone : Bool
  deriving Repr

/-- Walk an `Expr` DAG (with visited-node memoization to avoid exponential blowup on shared proofs)
    collecting BOTH all referenced constants (`Expr.const`) AND all primitive kernel structure
    projections `(structName, fieldIdx)` (`Expr.proj`). -/
def walkExpr (e : Expr) (consts : NameSet) (projs : Std.HashSet (Name × Nat)) :
    NameSet × Std.HashSet (Name × Nat) :=
  let rec go (e : Expr) (c : NameSet) (p : Std.HashSet (Name × Nat))
      (seen : Std.HashSet Expr) :
      NameSet × Std.HashSet (Name × Nat) × Std.HashSet Expr :=
    if seen.contains e then
      (c, p, seen)
    else
      let seen := seen.insert e
      match e with
      | .const n _ => (c.insert n, p, seen)
      | .app f a =>
        let (c, p, seen) := go f c p seen
        go a c p seen
      | .lam _ t b _ =>
        let (c, p, seen) := go t c p seen
        go b c p seen
      | .forallE _ t b _ =>
        let (c, p, seen) := go t c p seen
        go b c p seen
      | .letE _ t v b _ =>
        let (c, p, seen) := go t c p seen
        let (c, p, seen) := go v c p seen
        go b c p seen
      | .mdata _ b => go b c p seen
      | .proj sName idx b =>
        let c := c.insert sName
        let p := p.insert (sName, idx)
        go b c p seen
      | _ => (c, p, seen)
  let (c, p, _) := go e consts projs {}
  (c, p)

/-- Collect direct constant dependencies and kernel `.proj` pairs from a `ConstantInfo`
    (explicitly unpacking `.thmInfo`, `.defnInfo`, `.opaqueInfo`, and `.recInfo` recursor rule
    bodies; does NOT inject constructors from `.inductInfo` so `ctorUsedInCone` reflects actual
    constructor references in types/terms). -/
def getDirectDepsAndProjs (ci : ConstantInfo) : NameSet × Std.HashSet (Name × Nat) :=
  let (c, p) := walkExpr ci.type {} {}
  match ci with
  | .defnInfo v => walkExpr v.value c p
  | .thmInfo v => walkExpr v.value c p
  | .opaqueInfo v => walkExpr v.value c p
  | .recInfo v =>
    v.rules.foldl (init := (c, p)) fun (accC, accP) r =>
      walkExpr r.rhs (accC.insert r.ctor) accP
  | _ => (c, p)

/-- BFS over the `Environment` starting from `roots`, returning `(cone, projs, missingDecls)`.
    Any referenced constant absent from `env` is recorded in `missingDecls` (never silently dropped). -/
partial def reachableFrom (env : Environment) (roots : List Name) :
    NameSet × Std.HashSet (Name × Nat) × Array Name :=
  let rec loop (queue : Array Name) (idx : Nat) (visited : NameSet)
      (allProjs : Std.HashSet (Name × Nat)) (missing : Array Name) :
      NameSet × Std.HashSet (Name × Nat) × Array Name :=
    if h : idx < queue.size then
      let curr := queue[idx]
      match env.find? curr with
      | none => loop queue (idx + 1) visited allProjs (missing.push curr)
      | some ci =>
        let (deps, projs) := getDirectDepsAndProjs ci
        let (queue', visited') := deps.foldl (init := (queue, visited)) fun (q, v) d =>
          if v.contains d then (q, v)
          else (q.push d, v.insert d)
        let allProjs' := projs.fold (init := allProjs) fun acc pair => acc.insert pair
        loop queue' (idx + 1) visited' allProjs' missing
    else
      (visited, allProjs, missing)
  let initVisited := roots.foldl (fun acc r => acc.insert r) {}
  loop roots.toArray 0 initVisited {} #[]

/-- Check whether a structure `structName` lives in `Prop`. -/
def isPropStructure (env : Environment) (structName : Name) : Bool :=
  match env.find? structName with
  | some (.inductInfo ind) =>
    let rec endsInProp : Expr → Bool
      | .sort u => u.isZero
      | .forallE _ _ b _ => endsInProp b
      | _ => false
    endsInProp ind.type
  | _ => false

/-- Audit a single `StructureInfo` against a reachable `(cone, projs)` pair.
    CRITICAL: `info.fieldNames` is in exact kernel projection index order `0, 1, ...`,
    whereas `info.fieldInfo` is sorted by `Name.quickLt` for binary search. -/
def auditStructure (env : Environment) (cone : NameSet) (projs : Std.HashSet (Name × Nat))
    (info : StructureInfo) : StructureAudit :=
  let sName := info.structName
  let fieldsIdx : List (Name × Option Name × Nat) :=
    info.fieldNames.toList.zipIdx.map fun (fn, idx) =>
      (fn, getProjFnForField? env sName fn, idx)
  let isConstLive (proj? : Option Name) : Bool :=
    match proj? with
    | some p => cone.contains p
    | none => false
  let byConst := fieldsIdx.filter (fun (_, p?, _) => isConstLive p?) |>.map (·.1)
  let byProj := fieldsIdx.filter (fun (_, _, idx) => projs.contains (sName, idx)) |>.map (·.1)
  let projected := fieldsIdx.filter (fun (_, p?, idx) =>
      isConstLive p? || projs.contains (sName, idx)) |>.map (·.1)
  let unprojected := fieldsIdx.filter (fun (_, p?, idx) =>
      !(isConstLive p?) && !(projs.contains (sName, idx))) |>.map (·.1)
  let ctorUsed :=
    match env.find? sName with
    | some (.inductInfo ind) => ind.ctors.any fun c => cone.contains c
    | _ => false
  let elimSuffixes := [`rec, `casesOn, `recOn, `ndrec, `ndrecOn, `below, `brecOn, `noConfusion]
  let elimsUsed := elimSuffixes.filterMap fun suf =>
    let en := sName ++ suf
    if cone.contains en then some en else none
  { structName := sName
    isProp := isPropStructure env sName
    totalFields := info.fieldNames.size
    unprojectedFields := unprojected
    projectedFields := projected
    projectedByConst := byConst
    projectedByKernelProj := byProj
    ctorUsedInCone := ctorUsed
    eliminatorsUsedInCone := elimsUsed
    advisoryNoProjOrListedElimInCone := (!unprojected.isEmpty) && elimsUsed.isEmpty && (!ctorUsed) }

/-- Audit every structure present inside the reachable cone (optionally filtered by prefix). -/
def auditConeStructures (env : Environment) (cone : NameSet) (projs : Std.HashSet (Name × Nat))
    (prefixFilter : Option String := none) : Array StructureAudit := Id.run do
  let mut out : Array StructureAudit := #[]
  for name in cone do
    let keep := match prefixFilter with
      | none => true
      | some pfx => name.toString.startsWith pfx
    if keep then
      if let some info := getStructureInfo? env name then
        out := out.push (auditStructure env cone projs info)
  return out

/-- Minimal JSON serializer for `StructureAudit`. -/
def auditToJson (a : StructureAudit) : Json :=
  Json.mkObj [
    ("structName", Json.str a.structName.toString),
    ("isProp", Json.bool a.isProp),
    ("totalFields", Json.num a.totalFields),
    ("unprojectedCount", Json.num a.unprojectedFields.length),
    ("projectedCount", Json.num a.projectedFields.length),
    ("projectedFields", Json.arr (a.projectedFields.toArray.map (fun n => Json.str n.toString))),
    ("unprojectedFields", Json.arr (a.unprojectedFields.toArray.map (fun n => Json.str n.toString))),
    ("projectedByConst", Json.arr (a.projectedByConst.toArray.map (fun n => Json.str n.toString))),
    ("projectedByKernelProj", Json.arr (a.projectedByKernelProj.toArray.map (fun n => Json.str n.toString))),
    ("ctorUsedInCone", Json.bool a.ctorUsedInCone),
    ("eliminatorsUsedInCone", Json.arr (a.eliminatorsUsedInCone.toArray.map (fun n => Json.str n.toString))),
    ("advisoryNoProjOrListedElimInCone", Json.bool a.advisoryNoProjOrListedElimInCone)
  ]

/-! ## Compile-Time Soundness Selftests (3 Cases: Projection, Eliminator, Constructor Hazard) -/

structure DemoFatBundle : Prop where
  live1 : True
  dead1 : 1 + 1 = 2
  live2 : 0 ≤ (1 : Nat)
  dead2 : ∀ n : Nat, n = n

theorem demo_consumer_proj (b : DemoFatBundle) : True ∧ 0 ≤ (1 : Nat) :=
  ⟨b.live1, b.live2⟩

theorem demo_consumer_elim (b : DemoFatBundle) : True := by
  cases b with
  | mk h1 _ _ _ => exact h1

theorem demo_constructor_only : DemoFatBundle :=
  ⟨trivial, rfl, Nat.zero_le 1, fun _ => rfl⟩

elab "#leanxray_selftest" : command => do
  let env ← getEnv
  -- Test 1: projection-only consumer (2 projected, 2 unprojected, 0 elims, 0 ctors -> advisory true)
  let (cone1, projs1, miss1) := reachableFrom env [``demo_consumer_proj]
  if !miss1.isEmpty then throwError m!"Selftest 1 missing decls: {miss1}"
  let audits1 := auditConeStructures env cone1 projs1 (some "LeanXRay.DemoFatBundle")
  logInfo m!"[LeanXRay selftest 1 (proj)] cone={cone1.size} audits={(Json.arr (audits1.map auditToJson)).compress}"
  match audits1.toList with
  | [a] =>
    if a.projectedFields != [`live1, `live2] || a.unprojectedFields != [`dead1, `dead2] ||
        a.ctorUsedInCone || !a.advisoryNoProjOrListedElimInCone then
      throwError m!"Selftest 1 mismatch: {repr a}"
  | _ => throwError m!"Selftest 1 expected 1 audit, got {audits1.size}"
  -- Test 2: casesOn eliminator consumer (eliminators non-empty -> advisory false)
  let (cone2, projs2, miss2) := reachableFrom env [``demo_consumer_elim]
  if !miss2.isEmpty then throwError m!"Selftest 2 missing decls: {miss2}"
  let audits2 := auditConeStructures env cone2 projs2 (some "LeanXRay.DemoFatBundle")
  logInfo m!"[LeanXRay selftest 2 (elim)] cone={cone2.size} audits={(Json.arr (audits2.map auditToJson)).compress}"
  match audits2.toList with
  | [a] =>
    if a.eliminatorsUsedInCone.isEmpty || a.advisoryNoProjOrListedElimInCone then
      throwError m!"Selftest 2 mismatch (expected eliminator hazard): {repr a}"
  | _ => throwError m!"Selftest 2 expected 1 audit, got {audits2.size}"
  -- Test 3: constructor-only consumer (M5 hazard: ctorUsedInCone = true -> advisory false!)
  let (cone3, projs3, miss3) := reachableFrom env [``demo_constructor_only]
  if !miss3.isEmpty then throwError m!"Selftest 3 missing decls: {miss3}"
  let audits3 := auditConeStructures env cone3 projs3 (some "LeanXRay.DemoFatBundle")
  logInfo m!"[LeanXRay selftest 3 (ctor)] cone={cone3.size} audits={(Json.arr (audits3.map auditToJson)).compress}"
  match audits3.toList with
  | [a] =>
    if !a.ctorUsedInCone || a.advisoryNoProjOrListedElimInCone then
      throwError m!"Selftest 3 mismatch (expected constructor-arity hazard): {repr a}"
  | _ => throwError m!"Selftest 3 expected 1 audit, got {audits3.size}"

#leanxray_selftest

end LeanXRay

/-- CLI entry point: `LeanXRayDump <ModuleName> <RootDecl> [PrefixFilter|*] [OutJsonPath]`. -/
def main (args : List String) : IO UInt32 := do
  match args with
  | modStr :: rootStr :: rest =>
    initSearchPath (← findSysroot)
    let modName := modStr.toName
    let rootName := rootStr.toName
    let pfx : Option String := match rest with
      | p :: _ => if p == "*" then none else some p
      | [] => none
    let outPath? : Option System.FilePath := match rest with
      | _ :: fp :: _ => some fp
      | _ => none
    let env ← importModules #[{ module := modName }] {}
    if !env.contains rootName then
      IO.eprintln s!"Error: root declaration '{rootName}' not found in module '{modName}'"
      return 1
    let (cone, projs, missing) := LeanXRay.reachableFrom env [rootName]
    if !missing.isEmpty then
      IO.eprintln s!"Error: {missing.size} referenced declarations missing from environment (first 5: {missing.toList.take 5})"
      return 3
    let audits := LeanXRay.auditConeStructures env cone projs pfx
    let unprojCandidates := audits.filter (fun a => !a.unprojectedFields.isEmpty)
    let advisoryCandidates := audits.filter (·.advisoryNoProjOrListedElimInCone)
    let report := Json.mkObj [
      ("module", Json.str modStr),
      ("root", Json.str rootStr),
      ("cone_size", Json.num cone.size),
      ("missing_decls_count", Json.num missing.size),
      ("kernel_proj_pairs_seen", Json.num projs.size),
      ("structures_scanned", Json.num audits.size),
      ("structures_with_unprojected_fields", Json.num unprojCandidates.size),
      ("advisory_no_proj_elim_ctor_count", Json.num advisoryCandidates.size),
      ("scope_note", Json.str "Advisory syntactic projection/eliminator/constructor audit only; every candidate slimming still requires recompiling and kernel-checking the affected closure."),
      ("audits", Json.arr (unprojCandidates.map LeanXRay.auditToJson))
    ]
    match outPath? with
    | some fp =>
      IO.FS.writeFile fp report.pretty
      IO.println s!"[LeanXRayDump] Wrote {fp} (cone={cone.size}, missing={missing.size}, projs={projs.size}, structs={audits.size}, unproj={unprojCandidates.size}, advisory={advisoryCandidates.size})"
    | none =>
      IO.println report.pretty
    return 0
  | _ =>
    IO.eprintln "Usage: LeanXRayDump <ModuleName> <RootDecl> [PrefixFilter|*] [OutJsonPath]"
    return 2
