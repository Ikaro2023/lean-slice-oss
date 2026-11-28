#!/usr/bin/env python3
"""lean_dag_audit.py — General-purpose Lean 4 source-tree import-DAG, Cooper-Harvey-Kennedy
dominator, subgraph extraction, and static regex hygiene scanner (no .olean required).

Epistemic boundary: The static hygiene scan is a fast source-level regex filter over files
under `--root` only (not external dependencies); it does NOT replace Lean's `#print axioms`
or kernel verification. Declaration counts are regex estimates over comment/string-stripped text.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict, deque
from pathlib import Path

FORBIDDEN_RE = {
    "sorry": re.compile(r"\bsorry(?:Ax)?\b"),
    "admit": re.compile(r"\badmit\b"),
    "native_decide": re.compile(r"\bnative_decide\b|\bdecide\s*\+native\b|\bbv_decide\b"),
    "axiom": re.compile(r"\baxiom\b"),
    "unsafe": re.compile(r"(?m)^\s*(?:(?:private|protected|local|scoped)\s+)*unsafe\b"),
    "implemented_by": re.compile(r"\bimplemented_by\b"),
    "extern": re.compile(r"@\[[^\]]*\bextern\b"),
    "ofReduceBool": re.compile(r"\bofReduceBool\b"),
    "trustCompiler": re.compile(r"\btrustCompiler\b"),
}

DECL_RE = re.compile(
    r"(?m)^\s*(?:@\[[^\]]*\]\s*)*(?:(?:private|protected|noncomputable|unsafe|partial|local|scoped|nonrec|public|meta)\s+)*"
    r"(theorem|lemma|def|abbrev|structure|class|inductive|instance|axiom|opaque)\b(?:\s+([^\s:({\[=]+))?"
)
IMPORT_RE = re.compile(r"(?m)^\s*(?:(?:public|meta)\s+)*import\s+(?:all\s+)?([A-Za-z0-9_.]+)")


def strip_lean_comments(text: str) -> str:
    """Remove nested `/- ... -/` block comments, `-- ...` line comments, string literals,
    and single-quoted char literals (`'\"'`, `'\\n'`) while preserving line breaks."""
    out: list[str] = []
    i, n = 0, len(text)
    depth = 0
    in_str = False
    while i < n:
        ch = text[i]
        if depth > 0:
            if ch == "/" and i + 1 < n and text[i + 1] == "-":
                depth += 1
                i += 2
            elif ch == "-" and i + 1 < n and text[i + 1] == "/":
                depth -= 1
                i += 2
            else:
                if ch == "\n":
                    out.append("\n")
                i += 1
        elif in_str:
            if ch == "\\" and i + 1 < n:
                i += 2
            elif ch == '"':
                in_str = False
                i += 1
            else:
                if ch == "\n":
                    out.append("\n")
                i += 1
        else:
            if ch == "/" and i + 1 < n and text[i + 1] == "-":
                depth = 1
                i += 2
            elif ch == "-" and i + 1 < n and text[i + 1] == "-":
                while i < n and text[i] != "\n":
                    i += 1
            elif ch == '"':
                in_str = True
                i += 1
            elif ch == "'" and i + 2 < n:
                # Lean char literal: 'c' or '\x' (avoid matching prime identifier suffix like foo')
                prev_ok = (i == 0) or not (text[i - 1].isalnum() or text[i - 1] in "_'")
                if prev_ok and text[i + 1] == "\\" and i + 3 < n and text[i + 3] == "'":
                    i += 4
                    continue
                if prev_ok and text[i + 1] != "\n" and text[i + 2] == "'":
                    i += 3
                    continue
                out.append(ch)
                i += 1
            else:
                out.append(ch)
                i += 1
    return "".join(out)


def compute_dominators(adj: dict[str, list[str]], root: str) -> dict[str, str | None]:
    """Exact immediate dominators on directed graph reachable from `root` (Cooper-Harvey-Kennedy)."""
    order: list[str] = []
    visited: set[str] = set()
    stack: list[tuple[str, int]] = [(root, 0)]
    visited.add(root)
    while stack:
        node, idx = stack[-1]
        nbrs = adj.get(node, [])
        if idx < len(nbrs):
            stack[-1] = (node, idx + 1)
            v = nbrs[idx]
            if v not in visited:
                visited.add(v)
                stack.append((v, 0))
        else:
            stack.pop()
            order.append(node)

    rpo = list(reversed(order))
    rpo_idx = {u: i for i, u in enumerate(rpo)}
    preds: dict[str, list[str]] = defaultdict(list)
    for u in rpo:
        for v in adj.get(u, []):
            if v in rpo_idx:
                preds[v].append(u)

    idom: dict[str, str | None] = {root: root}

    def intersect(b1: str, b2: str) -> str:
        f1, f2 = b1, b2
        while f1 != f2:
            while rpo_idx[f1] > rpo_idx[f2]:
                nxt = idom[f1]
                assert nxt is not None
                f1 = nxt
            while rpo_idx[f2] > rpo_idx[f1]:
                nxt = idom[f2]
                assert nxt is not None
                f2 = nxt
        return f1

    changed = True
    while changed:
        changed = False
        for b in rpo[1:]:
            processed = [p for p in preds[b] if p in idom]
            if not processed:
                continue
            new_idom = processed[0]
            for p in processed[1:]:
                new_idom = intersect(p, new_idom)
            if idom.get(b) != new_idom:
                idom[b] = new_idom
                changed = True
    idom[root] = None
    return idom


def dominator_subtree_sizes(idom: dict[str, str | None], weights: dict[str, int]) -> dict[str, tuple[int, int]]:
    children: dict[str, list[str]] = defaultdict(list)
    root: str | None = None
    for u, p in idom.items():
        if p is None:
            root = u
        else:
            children[p].append(u)
    res: dict[str, tuple[int, int]] = {}
    if root is None:
        return res
    post: list[str] = []
    st = [root]
    while st:
        u = st.pop()
        post.append(u)
        for c in children[u]:
            st.append(c)
    for u in reversed(post):
        m_cnt = 1
        d_cnt = weights.get(u, 0)
        for c in children[u]:
            cm, cd = res[c]
            m_cnt += cm
            d_cnt += cd
        res[u] = (m_cnt, d_cnt)
    return res


def analyze_tree(
    name: str,
    root_dir: Path,
    target_roots: list[str] | None = None,
    prefix_depth: int = 3,
    top_k: int = 20,
) -> dict:
    root_dir = root_dir.resolve()
    lean_files = sorted(
        p
        for p in root_dir.rglob("*.lean")
        if ".lake" not in p.relative_to(root_dir).parts and p.name != "lakefile.lean"
    )
    if not lean_files:
        raise ValueError(f"No .lean source files found under {root_dir}")

    mod_to_path: dict[str, Path] = {}
    for p in lean_files:
        rel = p.relative_to(root_dir).with_suffix("")
        mod = ".".join(rel.parts)
        mod_to_path[mod] = p

    all_mods = set(mod_to_path.keys())
    if target_roots:
        missing_targets = [t for t in target_roots if t not in all_mods]
        if missing_targets:
            raise ValueError(f"Unknown target module(s): {missing_targets}")

    imports_local: dict[str, list[str]] = {}
    imports_ext: dict[str, list[str]] = {}
    lines_by_mod: dict[str, int] = {}
    decls_by_mod: dict[str, int] = {}
    decl_kinds: dict[str, int] = defaultdict(int)
    forbidden_hits: dict[str, list[str]] = defaultdict(list)

    for mod, p in mod_to_path.items():
        raw = p.read_text(encoding="utf-8", errors="replace")
        lines_by_mod[mod] = raw.count("\n") + (1 if raw and not raw.endswith("\n") else 0)
        clean = strip_lean_comments(raw)
        loc, ext = [], []
        for imp in IMPORT_RE.findall(clean):
            if imp in all_mods:
                loc.append(imp)
            else:
                ext.append(imp)
        imports_local[mod] = sorted(set(loc))
        imports_ext[mod] = sorted(set(ext))
        decls = DECL_RE.findall(clean)
        decls_by_mod[mod] = len(decls)
        for k, _ in decls:
            decl_kinds[k] += 1
        for fk, fre in FORBIDDEN_RE.items():
            if fre.search(clean):
                forbidden_hits[fk].append(mod)

    rev: dict[str, list[str]] = defaultdict(list)
    for m, imps in imports_local.items():
        for i in imps:
            rev[i].append(m)

    roots = list(target_roots) if target_roots else sorted(m for m in all_mods if len(rev[m]) == 0)[:5]

    cones: dict[str, dict] = {}
    for tr in roots:
        q = deque([tr])
        seen = {tr}
        while q:
            u = q.popleft()
            for v in imports_local.get(u, []):
                if v not in seen:
                    seen.add(v)
                    q.append(v)
        idom = compute_dominators(imports_local, tr)
        sub = dominator_subtree_sizes(idom, decls_by_mod)
        top_doms = sorted(
            [(m, sub[m][0], sub[m][1], lines_by_mod[m]) for m in seen if m != tr],
            key=lambda x: (-x[1], -x[2], x[0]),
        )[:top_k]
        in_deg = sorted(
            [(m, sum(1 for d in rev[m] if d in seen), decls_by_mod[m]) for m in seen],
            key=lambda x: (-x[1], -x[2], x[0]),
        )[:top_k]
        cones[tr] = {
            "cone_modules": len(seen),
            "cone_lines": sum(lines_by_mod[m] for m in seen),
            "cone_decls_regex": sum(decls_by_mod[m] for m in seen),
            "unused_modules_outside_cone": len(all_mods) - len(seen),
            "top_dominators": [
                {"module": m, "dom_modules": dm, "dom_decls_regex": dd, "self_lines": sl}
                for m, dm, dd, sl in top_doms
            ],
            "most_imported": [
                {"module": m, "dependents_in_cone": deg, "decls_regex": dc}
                for m, deg, dc in in_deg
            ],
        }

    prefix_groups: dict[str, set[str]] = defaultdict(set)
    for m in all_mods:
        parts = m.split(".")
        for d in range(1, min(prefix_depth + 1, len(parts))):
            prefix_groups[".".join(parts[:d])].add(m)

    standalone = []
    near_standalone = []
    for pref, mods in sorted(prefix_groups.items()):
        if len(mods) < 2:
            continue
        ext_local = set()
        for m in mods:
            for imp in imports_local[m]:
                if imp not in mods:
                    ext_local.add(imp)
        rec = {
            "prefix": pref,
            "modules": len(mods),
            "lines": sum(lines_by_mod[m] for m in mods),
            "decls_regex": sum(decls_by_mod[m] for m in mods),
            "ext_local_imports": sorted(ext_local),
            "ext_local_count": len(ext_local),
            "uses_mathlib": any(any(e.startswith("Mathlib") for e in imports_ext[m]) for m in mods),
        }
        if len(ext_local) == 0:
            standalone.append(rec)
        elif len(ext_local) <= 3:
            near_standalone.append(rec)

    standalone.sort(key=lambda r: (-r["modules"], -r["decls_regex"], r["prefix"]))
    near_standalone.sort(key=lambda r: (r["ext_local_count"], -r["modules"], r["prefix"]))

    pure_leaves = sorted(
        [
            {"module": m, "lines": lines_by_mod[m], "decls_regex": decls_by_mod[m], "dependents": len(rev[m])}
            for m in all_mods
            if len(imports_local[m]) == 0
        ],
        key=lambda r: (-r["dependents"], -r["decls_regex"], r["module"]),
    )

    return {
        "archive": name,
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "total_modules": len(all_mods),
        "total_lines": sum(lines_by_mod.values()),
        "total_decls_regex": sum(decls_by_mod.values()),
        "decl_kinds_regex": dict(sorted(decl_kinds.items())),
        "total_local_edges": sum(len(v) for v in imports_local.values()),
        "pure_leaf_modules_count": len(pure_leaves),
        "top_pure_leaves": pure_leaves[:top_k],
        "forbidden_hits": {k: len(v) for k, v in sorted(forbidden_hits.items())},
        "forbidden_sample_mods": {k: sorted(v)[:5] for k, v in sorted(forbidden_hits.items())},
        "cones": cones,
        "standalone_subgraphs_count": len(standalone),
        "standalone_subgraphs": standalone[:30],
        "near_standalone_subgraphs_le3_ext": near_standalone[:30],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="General-purpose Lean 4 source-tree DAG, dominator & hygiene auditor.")
    ap.add_argument("--root", type=Path, default=None, help="Root directory containing .lean source files")
    ap.add_argument("--name", type=str, default=None, help="Archive label (defaults to root directory name)")
    ap.add_argument("--target", action="append", default=[], help="Target root module(s) for cone/dominator analysis")
    ap.add_argument("--prefix-depth", type=int, default=3, help="Max dot-separated namespace prefix depth")
    ap.add_argument(
        "--archive",
        action="append",
        default=[],
        help="Multi-archive batch spec: label|root_dir|depth|target1,target2 (repeatable)",
    )
    ap.add_argument("--out", type=Path, default=None, help="Optional JSON output path")
    ap.add_argument("--fail-on-forbidden", action="store_true", help="Exit non-zero if any forbidden token is detected")
    args = ap.parse_args(argv)

    if args.archive:
        results: dict[str, dict] = {}
        any_forbidden = False
        for spec in args.archive:
            parts = spec.split("|")
            if len(parts) < 2:
                print(f"ERROR: invalid --archive spec '{spec}'", file=sys.stderr)
                return 2
            label, rdir_s = parts[0], parts[1]
            depth = int(parts[2]) if len(parts) >= 3 and parts[2] else args.prefix_depth
            targets = [t for t in parts[3].split(",") if t] if len(parts) >= 4 and parts[3] else None
            rdir = Path(rdir_s)
            if not rdir.is_dir():
                print(f"ERROR: archive dir does not exist: {rdir}", file=sys.stderr)
                return 2
            try:
                res = analyze_tree(label, rdir, targets, prefix_depth=depth)
            except ValueError as e:
                print(f"ERROR: {e}", file=sys.stderr)
                return 2
            results[label] = res
            any_forbidden = any_forbidden or bool(res["forbidden_hits"])
            print(
                f"[{res['archive']}] mods={res['total_modules']} lines={res['total_lines']} "
                f"decls_regex={res['total_decls_regex']} edges={res['total_local_edges']} "
                f"forbidden={res['forbidden_hits']}"
            )
        if args.out is not None:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            tmp = args.out.with_suffix(args.out.suffix + ".tmp")
            tmp.write_bytes((json.dumps(results, indent=2) + "\n").encode("utf-8"))
            tmp.replace(args.out)
            print(f"Wrote: {args.out}")
        return 1 if (args.fail_on_forbidden and any_forbidden) else 0

    if args.root is None or not args.root.is_dir():
        print(f"ERROR: root directory does not exist: {args.root}", file=sys.stderr)
        return 2

    label = args.name or args.root.resolve().name
    try:
        res = analyze_tree(label, args.root, args.target or None, prefix_depth=args.prefix_depth)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    print(
        f"[{res['archive']}] mods={res['total_modules']} lines={res['total_lines']} decls_regex={res['total_decls_regex']} "
        f"edges={res['total_local_edges']} pure_leaves={res['pure_leaf_modules_count']} "
        f"standalone={res['standalone_subgraphs_count']} near<=3={len(res['near_standalone_subgraphs_le3_ext'])} "
        f"forbidden={res['forbidden_hits']}"
    )
    for tr, c in res["cones"].items():
        print(
            f"  cone({tr}): {c['cone_modules']} mods, {c['cone_lines']} lines, "
            f"{c['cone_decls_regex']} decls_regex, unused={c['unused_modules_outside_cone']}"
        )

    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        tmp = args.out.with_suffix(args.out.suffix + ".tmp")
        tmp.write_bytes((json.dumps(res, indent=2) + "\n").encode("utf-8"))
        tmp.replace(args.out)
        print(f"Wrote: {args.out}")

    if args.fail_on_forbidden and res["forbidden_hits"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
