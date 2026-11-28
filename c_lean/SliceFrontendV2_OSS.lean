module
import Lean
import all Lean.Environment
import Lean.Elab.Frontend

open Lean Elab

@[extern "alpoge_read_module"]
private unsafe opaque archiveRead (p : @& System.FilePath) (deps : @& Array CompactedRegion) :
    IO (ModuleData × CompactedRegion)

private abbrev Maps := Std.HashMap Name (ModuleData × CompactedRegion)

private unsafe def preload (arts : NameMap ImportArtifacts) (folder : String) (numThreads : Nat) : IO Maps := do
  let nT := max 1 numThreads
  let mut blocks : Array (Array (Name × System.FilePath)) := Array.replicate nT #[]
  let mut count := 0
  for (name, item) in arts do
    let some p := item.olean? | continue
    if p.toString.contains folder then
      blocks := blocks.modify (count % blocks.size) (·.push (name, p))
      count := count + 1
  if count == 0 then
    IO.println "Preload skipped (0 matching archive objects)"
    (← IO.getStdout).flush
    return {}
  let tasks ← blocks.mapM fun block => IO.asTask (prio := .dedicated) do
    block.mapM fun (n, p) => do
      let pair ← archiveRead p #[]
      unless !pair.1.isModule do throw <| IO.userError s!"Unexpected split archive object: {p}"
      return (n, pair)
  let mut result : Maps := {}
  for task in tasks do
    for (name, pair) in ← IO.ofExcept task.get do result := result.insert name pair
  IO.println s!"Mapped {result.size} original read-only archive objects"
  (← IO.getStdout).flush
  return result

private unsafe def visit (arts : NameMap ImportArtifacts) (mapsRef : IO.Ref Maps)
    (archiveFolder overlayFolder : String) (active : NameSet) (imports : Array Import) : ImportStateM Unit := do
  for entry in imports do
    let ⟨known, _⟩ ← get
    if known.contains entry.module then continue
    if active.contains entry.module then
      throw <| IO.userError s!"Circular module import detected involving: {entry.module}"
    let path? := (arts.find? entry.module).bind (·.olean?)
    let isStdOrPkg := match path? with
      | some p =>
        let s := p.toString
        s.contains "\\toolchains\\" || s.contains "/toolchains/" ||
        s.contains "\\.lake\\packages\\" || s.contains "/.lake/packages/"
      | none => true
    let cached := (← mapsRef.get)[entry.module]?
    if !isStdOrPkg || cached.isSome then
      let part ← match cached with
        | some v => pure v
        | none => do
          let some path := path? | throw <| IO.userError s!"Unresolved archive/overlay/project module: {entry.module}"
          let p ← archiveRead path #[]
          if !p.1.isModule then
            mapsRef.modify fun m => m.insert entry.module p
          pure p
      if part.1.isModule then
        importModulesCore #[entry] (arts := arts)
      else
        visit arts mapsRef archiveFolder overlayFolder (active.insert entry.module) part.1.imports
        modify fun ⟨seen, order⟩ =>
          ⟨seen.insert entry.module { entry with
              isExported := false
              importAll := true
              hasData := true
              irPhases := .all
              parts := #[part]
              irParts := #[]
              needsIRTrans := false },
           order.push entry.module⟩
    else
      importModulesCore #[entry] (arts := arts)

private def isStdOrMathlibMod (modName : Name) : Bool :=
  let s := modName.toString
  s.startsWith "Init" || s.startsWith "Std" || s.startsWith "Lean" ||
  s.startsWith "Mathlib" || s.startsWith "Batteries" || s.startsWith "Qq" ||
  s.startsWith "Aesop" || s.startsWith "ProofWidgets" || s.startsWith "Plausible" ||
  s.startsWith "ImportGraph" || s.startsWith "LeanSearchClient" || s.startsWith "Lake" ||
  s.startsWith "AlpogeSimplified"

private def isArchiveOrProjectMod (modName : Name) : Bool :=
  let s := modName.toString
  s.startsWith "Development." || s.startsWith "Formalism." || s.startsWith "GroundTheory." ||
  s.startsWith "ReciprocityTheory." || s.startsWith "CompanionTheory." || s.startsWith "PositivityTheory." ||
  s.startsWith "GlobalTheory." || s.startsWith "UpperTheory." ||
  s.startsWith "Principal" || s == "Reduction" || s == "ArchivePrincipal" ||
  s == "WindowTransport" || s == "WindowToSupply" || s == "SupplyCriterion" ||
  s == "ArchiveFixedStripLog" || s == "ContourUpgrade" || s == "AlpogeBridge"

private def collectExprConstsAndProjs (e : Expr) (acc : NameSet) : NameSet :=
  let rec go (e : Expr) (a : NameSet) (seen : Std.HashSet Expr) : NameSet × Std.HashSet Expr :=
    if seen.contains e then (a, seen)
    else
      let seen := seen.insert e
      match e with
      | .const n _ => (a.insert n, seen)
      | .app f x => let (a, seen) := go f a seen; go x a seen
      | .lam _ t b _ => let (a, seen) := go t a seen; go b a seen
      | .forallE _ t b _ => let (a, seen) := go t a seen; go b a seen
      | .letE _ t v b _ =>
        let (a, seen) := go t a seen
        let (a, seen) := go v a seen
        go b a seen
      | .mdata _ b => go b a seen
      | .proj sName _ b => go b (a.insert sName) seen
      | _ => (a, seen)
  (go e acc {}).1

private def runLiveAudit (env : Environment) (_source : String) (_fileMap : FileMap)
    (replayTargets : List Name) (checkLandmarks : List Name) (outJsonPath : System.FilePath) : IO Unit := do
  if replayTargets.isEmpty then
    throw <| IO.userError "Live audit requires at least one non-empty target theorem"
  let k := env.toKernelEnv
  let mut replayRows : Array Json := #[]
  let mut axiomRows : Array Json := #[]
  let mut bfsSummaries : Array Json := #[]
  for n in replayTargets do
    let some (.thmInfo info) := k.find? n | throw <| IO.userError s!"Theorem unavailable for replay: {n}"
    let testName := Name.str `AlpogeLiveCutKernelCheck n.toString
    let copy : TheoremVal := { info with name := testName, all := [testName] }
    match k.addDeclCore 0 0 (.thmDecl copy) (cancelTk? := none) with
    | .ok _ =>
      IO.println s!"Kernel addDeclCore accepted: {n}"
      (← IO.getStdout).flush
      replayRows := replayRows.push (Json.mkObj [("theorem", Json.str n.toString), ("accepted", Json.bool true)])
    | .error ex =>
      throw <| IO.userError s!"Kernel replay failed for {n}: {← ex.toMessageData {} |>.toString}"
    -- Reverse-topological per-module sweep over env.toKernelEnv:
    -- Touches each .olean file AT MOST ONCE in strict reverse topological order,
    -- rejecting missing constants or topological order violations (fail-closed).
    let tBfs ← IO.monoMsNow
    let numMods := env.header.moduleNames.size
    let mainBucket := numMods
    let mut buckets : Array (Array Name) := Array.replicate (numMods + 1) #[]
    let mut visited : Std.HashSet Name := Std.HashSet.emptyWithCapacity 1600000
    let mut axioms : Array Name := #[]
    let mut archProjCount : Nat := 0
    let mut nonStdCount : Nat := 0
    let mut totalProcessed : Nat := 0
    let mut modCount : Nat := 0
    let mut archModCount : Nat := 0
    let getBucket (nm : Name) : Nat :=
      match env.getModuleIdxFor? nm with
      | some modIdx => modIdx.toNat
      | none => mainBucket
    visited := visited.insert n
    let rootB := getBucket n
    buckets := buckets.set! rootB ((buckets[rootB]!).push n)
    for revIdx in [0 : numMods + 1] do
      let bIdx := numMods - revIdx
      let initQ := buckets[bIdx]!
      if !initQ.isEmpty then
        buckets := buckets.set! bIdx #[]
        let mName := if bIdx < numMods then env.header.moduleNames[bIdx]! else env.header.mainModule
        modCount := modCount + 1
        let isNonStd := !isStdOrMathlibMod mName
        let isArchProj := isArchiveOrProjectMod mName
        if isArchProj then archModCount := archModCount + 1
        let mut localQ : Array Name := initQ
        let mut lhead : Nat := 0
        while lhead < localQ.size do
          let u := localQ[lhead]!
          lhead := lhead + 1
          totalProcessed := totalProcessed + 1
          if totalProcessed % 50000 == 0 then
            IO.println s!"  [SWEEP progress] processed={totalProcessed} visited={visited.size} mods={modCount} bIdx={bIdx} elapsed={((← IO.monoMsNow) - tBfs).toFloat / 1000.0}s"
            (← IO.getStdout).flush
          if isNonStd then nonStdCount := nonStdCount + 1
          if isArchProj then archProjCount := archProjCount + 1
          let mut depSet : NameSet := {}
          match k.find? u with
          | some (.axiomInfo v) =>
            axioms := axioms.push u
            depSet := collectExprConstsAndProjs v.type depSet
          | some (.defnInfo v) =>
            depSet := collectExprConstsAndProjs v.type depSet
            depSet := collectExprConstsAndProjs v.value depSet
          | some (.thmInfo v) =>
            depSet := collectExprConstsAndProjs v.type depSet
            depSet := collectExprConstsAndProjs v.value depSet
          | some (.opaqueInfo v) =>
            depSet := collectExprConstsAndProjs v.type depSet
            depSet := collectExprConstsAndProjs v.value depSet
          | some (.ctorInfo v) =>
            depSet := collectExprConstsAndProjs v.type depSet
          | some (.recInfo v) =>
            depSet := collectExprConstsAndProjs v.type depSet
            depSet := v.rules.foldl (fun acc r => collectExprConstsAndProjs r.rhs (acc.insert r.ctor)) depSet
          | some (.inductInfo v) =>
            depSet := collectExprConstsAndProjs v.type depSet
            depSet := v.ctors.foldl (fun acc c => acc.insert c) depSet
          | some (.quotInfo v) =>
            depSet := collectExprConstsAndProjs v.type depSet
          | none =>
            throw <| IO.userError s!"Missing constant in kernel environment during live audit: {u}"
          for dep in depSet do
            if !visited.contains dep then
              visited := visited.insert dep
              let db := getBucket dep
              if db > bIdx then
                throw <| IO.userError s!"Topological order violation in live sweep: {u} (bucket {bIdx}) depends on {dep} (bucket {db})"
              if db == bIdx then
                localQ := localQ.push dep
              else
                buckets := buckets.modify db (·.push dep)
    if totalProcessed != visited.size then
      throw <| IO.userError s!"Live sweep accounting mismatch: processed={totalProcessed} != visited={visited.size}"
    let axSorted := axioms.qsort Name.lt
    let axStrs := axSorted.toList.map (·.toString)
    let dtBfs := ((← IO.monoMsNow) - tBfs).toFloat / 1000.0
    IO.println s!"Axioms {n}: {axStrs} (SWEEP {dtBfs}s)"
    IO.println s!"[LIVE BFS] root={n} total_reachable={visited.size} non_std={nonStdCount} arch_proj={archProjCount} arch_mods={archModCount}"
    (← IO.getStdout).flush
    axiomRows := axiomRows.push (Json.mkObj [
      ("theorem", Json.str n.toString),
      ("axioms", Json.arr (axStrs.map Json.str).toArray)
    ])
    let mut lmObj : List (String × Json) := []
    let mut absentCount : Nat := 0
    for lm in checkLandmarks do
      let present := visited.contains lm
      if !present then absentCount := absentCount + 1
      lmObj := lmObj ++ [(lm.toString, Json.bool present)]
    IO.println s!"[LIVE BFS] absent_landmarks={absentCount}/{checkLandmarks.length}"
    (← IO.getStdout).flush
    bfsSummaries := bfsSummaries.push (Json.mkObj [
      ("root", Json.str n.toString),
      ("total_reachable_constants", Json.num visited.size),
      ("non_std_mathlib_constants", Json.num nonStdCount),
      ("archive_and_project_constants", Json.num archProjCount),
      ("total_reachable_modules", Json.num modCount),
      ("archive_and_project_modules", Json.num archModCount),
      ("absent_landmarks_count", Json.num absentCount),
      ("checked_landmarks_count", Json.num checkLandmarks.length),
      ("landmark_present", Json.mkObj lmObj)
    ])

  let payload := Json.mkObj [
    ("main_module", Json.str env.header.mainModule.toString),
    ("kernel_addDeclCore", Json.arr replayRows),
    ("axioms", Json.arr axiomRows),
    ("live_bfs", Json.arr bfsSummaries)
  ]
  IO.FS.writeFile outJsonPath (payload.pretty ++ "\n")
  IO.println s!"Wrote live kernel audit JSON: {outJsonPath}"
  (← IO.getStdout).flush

private unsafe def compileOne (setup : ModuleSetup) (mapsRef : IO.Ref Maps)
    (archiveFolder overlayFolder : String) (forceRebuild : Bool)
    (modName : Name) (source output : String) : IO Bool := do
  let outPath : System.FilePath := ⟨output⟩
  let auditDir? ← IO.getEnv "ALPOGE_LIVE_AUDIT_DIR"
  -- Skip if output already exists AND we don't need to run live audit on this module,
  -- but STILL load the existing .olean into `mapsRef` so downstream modules in this batch
  -- resolve the reused artifact, and return `false` so receipts accurately distinguish
  -- reused outputs from freshly compiled modules.
  let needAudit ← match auditDir? with
    | some d => (System.FilePath.mk d / (modName.toString ++ ".targets.txt")).pathExists
    | none => pure false
  if !forceRebuild && !needAudit && (← outPath.pathExists) then
    let reusedPart ← archiveRead outPath #[]
    if reusedPart.1.isModule then
      throw <| IO.userError s!"Unexpected split reused module: {output}"
    mapsRef.modify fun m => m.insert modName reusedPart
    IO.println s!"[REUSED_EXISTING] {modName} (exists: {output}; not re-elaborated)"
    (← IO.getStdout).flush
    return false

  let t0 ← IO.monoMsNow
  let src ← IO.FS.readFile source
  let input := Parser.mkInputContext src source
  let (header, parser, messages) ← Parser.parseHeader input
  if HeaderSyntax.isModule header || setup.isModule then throw <| IO.userError "Expected a legacy archive import"
  let imports := HeaderSyntax.imports header
  let opts := ({} : Options).set `maxHeartbeats (4000000 : Nat)
    |>.set `autoImplicit false |>.set `relaxedAutoImplicit false |>.set `maxSynthPendingDepth (3 : Nat)
    |>.set `Elab.async false
  let opts := opts.mergeBy (fun _ _ h => h) setup.options.toOptions
  enableInitializersExecution
  let env ← withImporting do
    let (_, s) ← visit setup.importArts mapsRef archiveFolder overlayFolder {} imports |>.run default
    let ⟨_, order⟩ := s
    IO.println s!"[{modName}] Read import DAG ({order.size} modules)"
    (← IO.getStdout).flush
    finalizeImport s imports opts (trustLevel := 0) (leakEnv := false) (loadExts := true) (level := .private)
  let env := env.setMainModule modName |>.setModulePackage setup.package?
  let s ← IO.processCommands input parser (Command.mkState env messages opts)
  for m in s.commandState.messages.toList do IO.println (← m.toString)
  if s.commandState.messages.hasErrors then throw <| IO.userError s!"Elaboration failed: {modName} ({source})"
  writeModule s.commandState.env outPath
  -- Cache freshly compiled overlay .olean in RAM for downstream modules in this batch!
  let freshPart ← archiveRead outPath #[]
  mapsRef.modify fun m => m.insert modName freshPart
  let t1 ← IO.monoMsNow
  IO.println s!"[OK] {modName} -> {output} ({(t1 - t0).toFloat / 1000.0}s)"
  if let some auditDir := auditDir? then
    let tFile := System.FilePath.mk auditDir / (modName.toString ++ ".targets.txt")
    if ← tFile.pathExists then
      let targets := (← IO.FS.lines tFile).toList.filterMap fun l =>
        let t := l.trimAscii.toString
        if t.isEmpty then none else some t.toName
      let lmFile := System.FilePath.mk auditDir / "landmarks.txt"
      let landmarks ← if ← lmFile.pathExists then
        pure <| (← IO.FS.lines lmFile).toList.filterMap fun l =>
          let t := l.trimAscii.toString
          if t.isEmpty then none else some t.toName
      else pure []
      let outJson := System.FilePath.mk auditDir / (modName.toString ++ ".audit.json")
      runLiveAudit s.commandState.env source input.fileMap targets landmarks outJson
  (← IO.getStdout).flush
  return true

private unsafe def auditOnlyOlean (setup : ModuleSetup) (mapsRef : IO.Ref Maps)
    (archiveFolder overlayFolder : String) (rootMod : Name) (targets : List Name)
    (landmarks : List Name) (outJson : System.FilePath) : IO Unit := do
  let t0 ← IO.monoMsNow
  let imports := #[{ module := rootMod : Import }]
  let opts : Options := {}
  enableInitializersExecution
  let env ← withImporting do
    let (_, s) ← visit setup.importArts mapsRef archiveFolder overlayFolder {} imports |>.run default
    let ⟨_, order⟩ := s
    IO.println s!"[AUDIT-ONLY {rootMod}] Read import DAG ({order.size} modules) in {((← IO.monoMsNow) - t0).toFloat / 1000.0}s"
    (← IO.getStdout).flush
    finalizeImport s imports opts (trustLevel := 0) (leakEnv := false) (loadExts := false) (level := .private)
  IO.println s!"[AUDIT-ONLY {rootMod}] finalizeImport (loadExts:=false) finished in {((← IO.monoMsNow) - t0).toFloat / 1000.0}s"
  (← IO.getStdout).flush
  runLiveAudit env rootMod.toString (FileMap.ofString "") targets landmarks outJson
  IO.println s!"[AUDIT-ONLY {rootMod}] DONE in {((← IO.monoMsNow) - t0).toFloat / 1000.0}s"
  (← IO.getStdout).flush


private unsafe def runManifest (setupPath manifestPath : String) (receiptPath? : Option String) : IO UInt32 := do
  let tStart ← IO.monoMsNow
  initSearchPath (← findSysroot)
  enableInitializersExecution
  let archiveFolder := (← IO.getEnv "ALPOGE_READONLY_ARCHIVE").getD ""
  let overlayFolder := (← IO.getEnv "ALPOGE_OVERLAY_DIR").getD ""
  let forceRebuild := (← IO.getEnv "ALPOGE_FORCE_REBUILD").getD "0" == "1"
  let preloadEnabled := (← IO.getEnv "ALPOGE_PRELOAD").getD "1" == "1"
  let preloadThreads := ((← IO.getEnv "ALPOGE_PRELOAD_THREADS").bind (·.toNat?)).getD 8
  let setup ← ModuleSetup.load setupPath
  let initMaps ← if preloadEnabled && !archiveFolder.isEmpty then
    preload setup.importArts archiveFolder preloadThreads
  else
    pure {}
  let mapsRef ← IO.mkRef initMaps
  let mut records : Array Json := #[]
  let mut compiledCount : Nat := 0
  let mut reusedCount : Nat := 0
  for line in ← IO.FS.lines manifestPath do
    let trimmed := line.trimAscii.toString
    if trimmed.isEmpty then continue
    let parts := trimmed.splitOn "\t"
    let [modStr, source, output] := parts | throw <| IO.userError s!"Bad manifest line: {trimmed}"
    let tm0 ← IO.monoMsNow
    let didCompile ← compileOne setup mapsRef archiveFolder overlayFolder forceRebuild modStr.toName source output
    let tm1 ← IO.monoMsNow
    if didCompile then compiledCount := compiledCount + 1 else reusedCount := reusedCount + 1
    let outPath : System.FilePath := ⟨output⟩
    let sz : Nat ← if ← outPath.pathExists then
      pure (← outPath.metadata).byteSize.toNat
    else pure 0
    records := records.push <| Json.mkObj [
      ("module", Json.str modStr),
      ("source", Json.str source),
      ("output", Json.str output),
      ("action", Json.str (if didCompile then "compiled" else "reused_existing")),
      ("olean_bytes", Json.num sz),
      ("elapsed_ms", Json.num (tm1 - tm0))
    ]
  let tEnd ← IO.monoMsNow
  if let some rp := receiptPath? then
    let recJson := Json.mkObj [
      ("tool", Json.str "SliceFrontendV2_OSS"),
      ("lean_version", Json.str Lean.versionString),
      ("setup_path", Json.str setupPath),
      ("manifest_path", Json.str manifestPath),
      ("modules_total", Json.num records.size),
      ("modules_compiled", Json.num compiledCount),
      ("modules_reused_existing", Json.num reusedCount),
      ("total_elapsed_ms", Json.num (tEnd - tStart)),
      ("status", Json.str "OK"),
      ("modules", Json.arr records)
    ]
    IO.FS.writeFile rp (recJson.pretty ++ "\n")
    IO.println s!"[RECEIPT] Wrote direct JSON receipt -> {rp}"
  IO.println s!"MANIFEST COMPLETE (compiled={compiledCount}, reused_existing={reusedCount})"
  return 0

public unsafe def main (args : List String) : IO UInt32 := do
  match args with
  | ["--audit-only", setupPath, rootModStr, targetsPath, landmarksPath, outJsonPath] =>
    initSearchPath (← findSysroot)
    enableInitializersExecution
    let archiveFolder := (← IO.getEnv "ALPOGE_READONLY_ARCHIVE").getD ""
    let overlayFolder := (← IO.getEnv "ALPOGE_OVERLAY_DIR").getD ""
    let preloadEnabled := (← IO.getEnv "ALPOGE_PRELOAD").getD "1" == "1"
    let preloadThreads := ((← IO.getEnv "ALPOGE_PRELOAD_THREADS").bind (·.toNat?)).getD 8
    let setup ← ModuleSetup.load setupPath
    let initMaps ← if preloadEnabled && !archiveFolder.isEmpty then
      preload setup.importArts archiveFolder preloadThreads
    else
      pure {}
    let mapsRef ← IO.mkRef initMaps
    let targets := (← IO.FS.lines targetsPath).toList.filterMap fun l =>
      let t := l.trimAscii.toString; if t.isEmpty then none else some t.toName
    let landmarks := (← IO.FS.lines landmarksPath).toList.filterMap fun l =>
      let t := l.trimAscii.toString; if t.isEmpty then none else some t.toName
    auditOnlyOlean setup mapsRef archiveFolder overlayFolder rootModStr.toName targets landmarks ⟨outJsonPath⟩
    return 0
  | [setupPath, manifestPath] =>
    runManifest setupPath manifestPath none
  | [setupPath, manifestPath, "--receipt", receiptPath] =>
    runManifest setupPath manifestPath (some receiptPath)
  | _ =>
    throw <| IO.userError "Usage: SliceFrontendV2 <setup.json> <manifest.tsv> [--receipt <receipt.json>] | --audit-only <setup> <rootMod> <targets> <landmarks> <out.json>"

