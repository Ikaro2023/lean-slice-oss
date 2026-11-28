#!/usr/bin/env python3
"""stream_export_audit.py — Bounded-DOM streaming lean4export 3.1.0 NDJSON structural,
contiguous-ID, back-reference & tagged-name axiom-whitelist pre-flight auditor.

Epistemic scope: Does NOT alter Lean kernel semantics and does NOT replace full dependent
typecheckers (lean, leanchecker, nanoda_bin, con-ron, con-leche). The axiom whitelist
checks exact tagged Lean Name components (preventing dotted-string collisions), NOT axiom
type signatures (which are checked by the dependent kernel).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
import tracemalloc
from collections import Counter
from pathlib import Path

# Canonical Lean 4 standard axioms as exact tagged hierarchical Name components:
#   ("str", seg) or ("num", int)
PERMITTED_AXIOM_COMPONENTS: frozenset[tuple[tuple[str, str | int], ...]] = frozenset(
    {
        (("str", "propext"),),
        (("str", "Classical"), ("str", "choice")),
        (("str", "Quot"), ("str", "sound")),
    }
)


def _format_components(comps: tuple[tuple[str, str | int], ...]) -> str:
    return ".".join(str(v) for _, v in comps)


def _is_strict_int(v: object) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _parse_json_no_dupes(raw: str) -> object:
    def hook(pairs: list[tuple[str, object]]) -> dict[str, object]:
        d: dict[str, object] = {}
        for k, v in pairs:
            if k in d:
                raise ValueError(f"duplicate JSON key '{k}'")
            d[k] = v
        return d

    return json.loads(raw, object_pairs_hook=hook)


def _script_sha256() -> str:
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def audit_stream(
    path: Path,
    permitted_components: frozenset[tuple[tuple[str, str | int], ...]] = PERMITTED_AXIOM_COMPONENTS,
    label: str | None = None,
) -> dict:
    tracemalloc.start()
    try:
        h = hashlib.sha256()
        # Parent-linked tagged Name table: names[id] = (parent_id, ("str"|"num", val))
        name_parent: list[int] = [0]
        name_comp: list[tuple[str, str | int] | None] = [None]
        levels_len = 1  # level 0 is implicit zero
        exprs_len = 0
        counts: Counter[str] = Counter()
        axioms_found: list[tuple[tuple[str, str | int], ...]] = []
        axioms_seen: set[tuple[tuple[str, str | int], ...]] = set()
        errors_sample: list[str] = []
        errors_count = 0
        meta: dict | None = None
        seen_nonempty = 0
        line_no = 0
        total_bytes = 0

        def add_err(msg: str) -> None:
            nonlocal errors_count
            errors_count += 1
            if len(errors_sample) < 20:
                errors_sample.append(msg)

        def get_name_components(nid: int) -> tuple[tuple[str, str | int], ...]:
            parts: list[tuple[str, str | int]] = []
            cur = nid
            while cur != 0:
                comp = name_comp[cur]
                if comp is not None:
                    parts.append(comp)
                cur = name_parent[cur]
            parts.reverse()
            return tuple(parts)

        def chk_name(nid: object, ctx: str) -> int | None:
            if not _is_strict_int(nid) or nid < 0 or nid >= len(name_parent):
                add_err(f"line {line_no}: dangling/invalid name ref {nid!r} in {ctx}")
                return None
            return int(nid)  # type: ignore[arg-type]

        def chk_level(lid: object, ctx: str) -> int | None:
            if not _is_strict_int(lid) or lid < 0 or lid >= levels_len:
                add_err(f"line {line_no}: dangling/invalid level ref {lid!r} in {ctx}")
                return None
            return int(lid)  # type: ignore[arg-type]

        def chk_expr(eid: object, ctx: str) -> int | None:
            if not _is_strict_int(eid) or eid < 0 or eid >= exprs_len:
                add_err(f"line {line_no}: dangling/forward expr ref {eid!r} (>= {exprs_len}) in {ctx}")
                return None
            return int(eid)  # type: ignore[arg-type]

        def chk_name_list(val: object, ctx: str) -> None:
            if not isinstance(val, list):
                add_err(f"line {line_no}: expected list in {ctx}")
                return
            for item in val:
                chk_name(item, ctx)

        def chk_level_list(val: object, ctx: str) -> None:
            if not isinstance(val, list):
                add_err(f"line {line_no}: expected list in {ctx}")
                return
            for item in val:
                chk_level(item, ctx)

        with path.open("rb") as f:
            for raw in f:
                line_no += 1
                total_bytes += len(raw)
                h.update(raw)
                s = raw.strip()
                if not s:
                    continue
                seen_nonempty += 1
                try:
                    obj = _parse_json_no_dupes(s.decode("utf-8"))
                except Exception as e:
                    add_err(f"line {line_no}: invalid JSON: {e}")
                    continue
                if not isinstance(obj, dict):
                    add_err(f"line {line_no}: non-object JSON record")
                    continue

                keys = set(obj.keys())
                if "meta" in keys:
                    if keys != {"meta"}:
                        add_err(f"line {line_no}: multi-key meta record {sorted(keys)}")
                        continue
                    if seen_nonempty != 1 or meta is not None:
                        add_err(f"line {line_no}: meta header must appear exactly once on first record")
                        continue
                    m = obj["meta"]
                    if not isinstance(m, dict):
                        add_err(f"line {line_no}: meta payload must be an object")
                        continue
                    fmt = m.get("format")
                    ver = fmt.get("version") if isinstance(fmt, dict) else None
                    if not isinstance(ver, str) or not ver.startswith("3.1."):
                        add_err(f"line {line_no}: unsupported format.version {ver!r} (expected 3.1.x)")
                        continue
                    meta = m
                    counts["meta"] += 1
                    continue

                if meta is None and seen_nonempty == 1:
                    add_err(f"line {line_no}: first record must be 'meta'")

                if "in" in keys:
                    counts["name_table"] += 1
                    rec = obj["in"]
                    if not _is_strict_int(rec) or rec != len(name_parent):
                        add_err(f"line {line_no}: non-contiguous/invalid name id {rec!r} (expected {len(name_parent)})")
                        continue
                    payload_keys = keys - {"in"}
                    if payload_keys == {"str"} and isinstance(obj["str"], dict):
                        st = obj["str"]
                        pre = chk_name(st.get("pre"), "in.str.pre")
                        sv = st.get("str")
                        if not isinstance(sv, str):
                            add_err(f"line {line_no}: in.str.str must be string")
                        if pre is not None and isinstance(sv, str):
                            name_parent.append(pre)
                            name_comp.append(("str", sv))
                    elif payload_keys == {"num"} and isinstance(obj["num"], dict):
                        nm = obj["num"]
                        pre = chk_name(nm.get("pre"), "in.num.pre")
                        iv = nm.get("i")
                        if not _is_strict_int(iv) or iv < 0:
                            add_err(f"line {line_no}: in.num.i must be non-negative int")
                        if pre is not None and _is_strict_int(iv) and iv >= 0:
                            name_parent.append(pre)
                            name_comp.append(("num", int(iv)))
                    else:
                        add_err(f"line {line_no}: invalid name record keys {sorted(keys)}")
                elif "il" in keys:
                    counts["level_table"] += 1
                    lid = obj["il"]
                    if not _is_strict_int(lid) or lid != levels_len:
                        add_err(f"line {line_no}: non-contiguous/invalid level id {lid!r} (expected {levels_len})")
                        continue
                    payload_keys = keys - {"il"}
                    ok_l = False
                    if payload_keys == {"succ"}:
                        ok_l = chk_level(obj["succ"], "il.succ") is not None
                    elif payload_keys == {"max"} and isinstance(obj["max"], list) and len(obj["max"]) == 2:
                        ok_l = all(chk_level(x, "il.max") is not None for x in obj["max"])
                    elif payload_keys == {"imax"} and isinstance(obj["imax"], list) and len(obj["imax"]) == 2:
                        ok_l = all(chk_level(x, "il.imax") is not None for x in obj["imax"])
                    elif payload_keys == {"param"}:
                        ok_l = chk_name(obj["param"], "il.param") is not None
                    else:
                        add_err(f"line {line_no}: invalid level record keys {sorted(keys)}")
                    if ok_l:
                        levels_len += 1
                elif "ie" in keys:
                    counts["expr_table"] += 1
                    eid = obj["ie"]
                    if not _is_strict_int(eid) or eid != exprs_len:
                        add_err(f"line {line_no}: non-contiguous/invalid expr id {eid!r} (expected {exprs_len})")
                        continue
                    payload_keys = keys - {"ie"}
                    ok_e = False
                    if payload_keys == {"bvar"}:
                        ok_e = _is_strict_int(obj["bvar"]) and obj["bvar"] >= 0
                        if not ok_e:
                            add_err(f"line {line_no}: invalid ie.bvar")
                    elif payload_keys == {"sort"}:
                        ok_e = chk_level(obj["sort"], "ie.sort") is not None
                    elif payload_keys == {"const"} and isinstance(obj["const"], dict):
                        c = obj["const"]
                        ok_n = chk_name(c.get("name"), "ie.const.name") is not None
                        us = c.get("us")
                        if not isinstance(us, list):
                            add_err(f"line {line_no}: ie.const.us must be list")
                            ok_u = False
                        else:
                            ok_u = all(chk_level(u, "ie.const.us") is not None for u in us)
                        ok_e = ok_n and ok_u
                    elif payload_keys == {"app"} and isinstance(obj["app"], dict):
                        a = obj["app"]
                        ok_e = (chk_expr(a.get("fn"), "ie.app.fn") is not None) and (
                            chk_expr(a.get("arg"), "ie.app.arg") is not None
                        )
                    elif payload_keys == {"lam"} and isinstance(obj["lam"], dict):
                        l = obj["lam"]
                        ok_e = (
                            chk_name(l.get("name"), "ie.lam.name") is not None
                            and chk_expr(l.get("type"), "ie.lam.type") is not None
                            and chk_expr(l.get("body"), "ie.lam.body") is not None
                        )
                    elif payload_keys == {"forallE"} and isinstance(obj["forallE"], dict):
                        fe = obj["forallE"]
                        ok_e = (
                            chk_name(fe.get("name"), "ie.forallE.name") is not None
                            and chk_expr(fe.get("type"), "ie.forallE.type") is not None
                            and chk_expr(fe.get("body"), "ie.forallE.body") is not None
                        )
                    elif payload_keys == {"letE"} and isinstance(obj["letE"], dict):
                        le = obj["letE"]
                        ok_e = (
                            chk_name(le.get("name"), "ie.letE.name") is not None
                            and chk_expr(le.get("type"), "ie.letE.type") is not None
                            and chk_expr(le.get("value"), "ie.letE.value") is not None
                            and chk_expr(le.get("body"), "ie.letE.body") is not None
                        )
                    elif payload_keys == {"proj"} and isinstance(obj["proj"], dict):
                        pr = obj["proj"]
                        ok_e = (
                            chk_name(pr.get("typeName"), "ie.proj.typeName") is not None
                            and _is_strict_int(pr.get("idx"))
                            and pr["idx"] >= 0
                            and chk_expr(pr.get("struct"), "ie.proj.struct") is not None
                        )
                        if not (_is_strict_int(pr.get("idx")) and pr["idx"] >= 0):
                            add_err(f"line {line_no}: invalid ie.proj.idx")
                    elif payload_keys == {"mdata"} and isinstance(obj["mdata"], dict):
                        ok_e = chk_expr(obj["mdata"].get("expr"), "ie.mdata.expr") is not None
                    elif payload_keys == {"natVal"}:
                        ok_e = isinstance(obj["natVal"], str) and obj["natVal"].isdigit()
                        if not ok_e:
                            add_err(f"line {line_no}: invalid ie.natVal")
                    elif payload_keys == {"strVal"}:
                        ok_e = isinstance(obj["strVal"], str)
                        if not ok_e:
                            add_err(f"line {line_no}: invalid ie.strVal")
                    else:
                        add_err(f"line {line_no}: invalid expr record keys {sorted(keys)}")
                    if ok_e:
                        exprs_len += 1
                elif keys == {"axiom"} and isinstance(obj["axiom"], dict):
                    counts["axiom"] += 1
                    ax = obj["axiom"]
                    nid = chk_name(ax.get("name"), "axiom.name")
                    chk_name_list(ax.get("levelParams"), "axiom.levelParams")
                    chk_expr(ax.get("type"), "axiom.type")
                    if not isinstance(ax.get("isUnsafe"), bool):
                        add_err(f"line {line_no}: axiom missing boolean isUnsafe")
                    if nid is not None:
                        comps = get_name_components(nid)
                        disp = _format_components(comps)
                        if comps in axioms_seen:
                            add_err(f"line {line_no}: duplicate axiom '{disp}'")
                        axioms_seen.add(comps)
                        axioms_found.append(comps)
                        if comps not in permitted_components:
                            add_err(f"line {line_no}: UNPERMITTED AXIOM '{disp}' (components={list(comps)})")
                elif keys == {"thm"} and isinstance(obj["thm"], dict):
                    counts["theorem"] += 1
                    t = obj["thm"]
                    chk_name(t.get("name"), "thm.name")
                    chk_name_list(t.get("levelParams"), "thm.levelParams")
                    chk_expr(t.get("type"), "thm.type")
                    chk_expr(t.get("value"), "thm.value")
                    if "all" in t:
                        chk_name_list(t.get("all"), "thm.all")
                elif keys == {"def"} and isinstance(obj["def"], dict):
                    counts["def"] += 1
                    d = obj["def"]
                    chk_name(d.get("name"), "def.name")
                    chk_name_list(d.get("levelParams"), "def.levelParams")
                    chk_expr(d.get("type"), "def.type")
                    chk_expr(d.get("value"), "def.value")
                elif keys == {"opaque"} and isinstance(obj["opaque"], dict):
                    counts["opaque"] += 1
                    o = obj["opaque"]
                    chk_name(o.get("name"), "opaque.name")
                    chk_name_list(o.get("levelParams"), "opaque.levelParams")
                    chk_expr(o.get("type"), "opaque.type")
                    chk_expr(o.get("value"), "opaque.value")
                elif keys == {"inductive"} and isinstance(obj["inductive"], dict):
                    counts["inductive"] += 1
                    ind = obj["inductive"]
                    for sec in ("types", "ctors", "recs"):
                        arr = ind.get(sec)
                        if not isinstance(arr, list):
                            add_err(f"line {line_no}: inductive.{sec} must be list")
                            continue
                        for item in arr:
                            if not isinstance(item, dict):
                                add_err(f"line {line_no}: inductive.{sec} element must be object")
                                continue
                            chk_name(item.get("name"), f"inductive.{sec}.name")
                            chk_name_list(item.get("levelParams"), f"inductive.{sec}.levelParams")
                            chk_expr(item.get("type"), f"inductive.{sec}.type")
                            if sec == "types":
                                chk_name_list(item.get("all"), "inductive.types.all")
                                chk_name_list(item.get("ctors"), "inductive.types.ctors")
                            elif sec == "ctors":
                                chk_name(item.get("induct"), "inductive.ctors.induct")
                            elif sec == "recs":
                                chk_name_list(item.get("all"), "inductive.recs.all")
                                rules = item.get("rules")
                                if not isinstance(rules, list):
                                    add_err(f"line {line_no}: inductive.recs.rules must be list")
                                else:
                                    for r in rules:
                                        if not isinstance(r, dict):
                                            add_err(f"line {line_no}: inductive.recs.rules element must be object")
                                            continue
                                        chk_name(r.get("ctor"), "inductive.recs.rules.ctor")
                                        chk_expr(r.get("rhs"), "inductive.recs.rules.rhs")
                elif keys == {"quot"} and isinstance(obj["quot"], dict):
                    counts["quotient"] += 1
                    q = obj["quot"]
                    chk_name(q.get("name"), "quot.name")
                    chk_name_list(q.get("levelParams"), "quot.levelParams")
                    chk_expr(q.get("type"), "quot.type")
                else:
                    add_err(f"line {line_no}: unrecognized or multi-key record {sorted(keys)}")

        _, peak_mem = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    unpermitted = [c for c in axioms_found if c not in permitted_components]
    return {
        "file": label if label is not None else path.name,
        "script_sha256": _script_sha256(),
        "bytes": total_bytes,
        "size_mib": round(total_bytes / 1048576, 3),
        "lines": line_no,
        "sha256": h.hexdigest(),
        "meta": meta,
        "counts": dict(sorted(counts.items())),
        "effective_permitted_axioms": sorted(_format_components(c) for c in permitted_components),
        "axioms_found": sorted(_format_components(c) for c in axioms_found),
        "axioms_found_components": sorted([list(c) for c in axioms_found]),
        "unpermitted_axioms": sorted(_format_components(c) for c in unpermitted),
        "errors_count": errors_count,
        "errors_sample": errors_sample,
        "peak_py_traced_heap_mib": round(peak_mem / 1048576, 3),
        "passed": (errors_count == 0 and len(unpermitted) == 0 and meta is not None),
    }


def run_negative_tests() -> dict:
    """Self-contained synthetic tamper tests verifying exact rejection reasons."""
    base = (
        '{"meta":{"format":{"version":"3.1.0"},"exporter":{"name":"lean4export","version":"3.1.0"},'
        '"lean":{"version":"4.33.1","githash":"819816b2e0a3bf405af45ae5c7af2491d8f5bee6"}}}\n'
        '{"ie":0,"sort":0}\n'
    )
    cases: dict[str, tuple[str, str]] = {
        "neg_sorryAx": (
            base + '{"in":1,"str":{"pre":0,"str":"sorryAx"}}\n{"axiom":{"name":1,"levelParams":[],"type":0,"isUnsafe":false}}\n',
            "UNPERMITTED AXIOM 'sorryAx'",
        ),
        "neg_custom_axiom": (
            base + '{"in":1,"str":{"pre":0,"str":"MyFakeRH"}}\n{"axiom":{"name":1,"levelParams":[],"type":0,"isUnsafe":false}}\n',
            "UNPERMITTED AXIOM 'MyFakeRH'",
        ),
        "neg_ofReduceBool": (
            base + '{"in":1,"str":{"pre":0,"str":"Lean"}}\n{"in":2,"str":{"pre":1,"str":"ofReduceBool"}}\n{"axiom":{"name":2,"levelParams":[],"type":0,"isUnsafe":false}}\n',
            "UNPERMITTED AXIOM 'Lean.ofReduceBool'",
        ),
        "neg_trustCompiler": (
            base + '{"in":1,"str":{"pre":0,"str":"Lean"}}\n{"in":2,"str":{"pre":1,"str":"trustCompiler"}}\n{"axiom":{"name":2,"levelParams":[],"type":0,"isUnsafe":false}}\n',
            "UNPERMITTED AXIOM 'Lean.trustCompiler'",
        ),
        "neg_dotted_name_collision": (
            base + '{"in":1,"str":{"pre":0,"str":"Quot.sound"}}\n{"axiom":{"name":1,"levelParams":[],"type":0,"isUnsafe":false}}\n',
            "UNPERMITTED AXIOM 'Quot.sound'",
        ),
        "neg_dangling_expr": (
            base + '{"in":1,"str":{"pre":0,"str":"BadThm"}}\n{"thm":{"name":1,"levelParams":[],"type":99999999,"value":0,"all":[1]}}\n',
            "dangling/forward expr ref",
        ),
        "neg_dangling_inductive_ref": (
            base + '{"in":1,"str":{"pre":0,"str":"T"}}\n{"inductive":{"types":[{"name":1,"levelParams":[],"type":9999,"all":[1],"ctors":[]}],"ctors":[],"recs":[]}}\n',
            "dangling/forward expr ref",
        ),
        "neg_duplicate_axiom": (
            base + '{"in":1,"str":{"pre":0,"str":"propext"}}\n{"axiom":{"name":1,"levelParams":[],"type":0,"isUnsafe":false}}\n{"axiom":{"name":1,"levelParams":[],"type":0,"isUnsafe":false}}\n',
            "duplicate axiom 'propext'",
        ),
        "neg_missing_meta": (
            '{"ie":0,"sort":0}\n',
            "first record must be 'meta'",
        ),
        "neg_unknown_record": (
            base + '{"unknown_tag":123}\n',
            "unrecognized or multi-key record",
        ),
        "neg_duplicate_json_key": (
            base + '{"in":1,"str":{"pre":0,"str":"a"},"str":{"pre":0,"str":"b"}}\n',
            "duplicate JSON key",
        ),
        "neg_bool_id": (
            base + '{"in":true,"str":{"pre":0,"str":"x"}}\n',
            "non-contiguous/invalid name id",
        ),
    }
    results = {}
    all_rejected = True
    with tempfile.TemporaryDirectory() as td:
        for cname, (content, expected_substr) in cases.items():
            p = Path(td) / f"{cname}.export"
            p.write_text(content, encoding="utf-8")
            r = audit_stream(p, label=f"{cname}.export")
            matched = (not r["passed"]) and any(expected_substr in e for e in r["errors_sample"])
            all_rejected = all_rejected and matched
            results[cname] = {
                "rejected_with_expected_reason": matched,
                "expected_substr": expected_substr,
                "errors_sample": r["errors_sample"],
            }
    return {"all_negative_tests_rejected": all_rejected, "cases_count": len(cases), "cases": results}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Bounded-DOM streaming lean4export 3.1.0 NDJSON auditor.")
    ap.add_argument("--export", type=Path, default=None, help="Path to lean4export 3.1.0 NDJSON file")
    ap.add_argument("--out", type=Path, default=None, help="Optional JSON receipt output path")
    ap.add_argument("--self-test", action="store_true", help="Run built-in negative tamper-rejection tests")
    args = ap.parse_args(argv)

    if args.export is None and not args.self_test:
        ap.error("Specify --export <file> and/or --self-test")

    report: dict = {}
    ok = True
    if args.export is not None:
        if not args.export.is_file():
            print(f"ERROR: export file not found: {args.export}", file=sys.stderr)
            return 2
        pos = audit_stream(args.export)
        report["positive_audit"] = pos
        ok = ok and pos["passed"]
        print(
            f"[stream_export_audit] passed={pos['passed']} size={pos['size_mib']:.2f}MiB "
            f"peak_traced_heap={pos['peak_py_traced_heap_mib']}MiB axioms={pos['axioms_found']} errors={pos['errors_count']}"
        )
    if args.self_test:
        neg = run_negative_tests()
        report["negative_tests"] = neg
        ok = ok and neg["all_negative_tests_rejected"]
        print(
            f"[stream_export_audit] negative_tests_all_rejected={neg['all_negative_tests_rejected']} "
            f"({neg['cases_count']} cases)"
        )

    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        tmp = args.out.with_suffix(args.out.suffix + ".tmp")
        tmp.write_bytes((json.dumps(report, indent=2) + "\n").encode("utf-8"))
        tmp.replace(args.out)
        print(f"Wrote: {args.out}")

    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
