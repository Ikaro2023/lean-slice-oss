#!/usr/bin/env python3
"""scan_mathlib_candidates.py — Mathlib-candidate textbook subgraph scanner
over a cached CSR declaration DAG (`dag_cache.npz` with `indptr`, `indices` + `dag_names.tsv`).
"""
from __future__ import annotations

import argparse
import json
import time
from collections import defaultdict
from pathlib import Path
import numpy as np


def scan_dag(
    dag_npz: Path,
    names_tsv: Path,
    min_size: int = 25,
    max_size: int = 3500,
    prefix_depth: int = 2,
    top_k: int = 30,
) -> dict:
    t0 = time.time()
    dag = np.load(dag_npz)
    indptr = dag["indptr"]
    indices = dag["indices"]
    if indptr.ndim != 1 or indices.ndim != 1 or len(indptr) < 1:
        raise ValueError("Invalid CSR arrays in dag_cache.npz")
    n_nodes = int(len(indptr) - 1)
    if int(indptr[0]) != 0 or int(indptr[-1]) != len(indices):
        raise ValueError(f"CSR indptr endpoints invalid: start={indptr[0]}, end={indptr[-1]}, edges={len(indices)}")
    if n_nodes > 0 and bool(np.any(indptr[1:] < indptr[:-1])):
        raise ValueError("CSR indptr is not monotonically non-decreasing")
    if len(indices) > 0 and (int(indices.min()) < 0 or int(indices.max()) >= n_nodes):
        raise ValueError(f"CSR indices out of bounds [0, {n_nodes})")

    ns_nodes: dict[str, list[int]] = defaultdict(list)
    node_ns: list[str] = []
    with names_tsv.open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            parts = line.rstrip("\n").split("\t")
            name = parts[1] if len(parts) >= 2 else parts[0]
            toks = name.split(".")
            ns = ".".join(toks[:prefix_depth])
            idx = len(node_ns)
            ns_nodes[ns].append(idx)
            node_ns.append(ns)
    if len(node_ns) != n_nodes:
        raise ValueError(f"Node count mismatch: {len(node_ns)} names vs {n_nodes} CSR nodes")

    candidates = []
    for ns, nodes in ns_nodes.items():
        sz = len(nodes)
        if sz < min_size or sz > max_size:
            continue
        if ns in ("Mathlib", "Std", "Init", "Lean", "Batteries") or ns.startswith(
            ("Mathlib.", "Std.", "Init.", "Lean.", "Batteries.")
        ):
            continue
        node_set = set(nodes)
        internal = 0
        external = 0
        ext_targets: set[str] = set()
        for u in nodes:
            for v in indices[indptr[u] : indptr[u + 1]]:
                vi = int(v)
                if vi in node_set:
                    internal += 1
                else:
                    external += 1
                    ext_targets.add(node_ns[vi])
        tot = internal + external
        if tot == 0:
            continue
        cohesion = internal / tot
        score = cohesion * (1.0 / (1.0 + len(ext_targets) / 10.0)) * (min(sz, 400) / 400.0)
        candidates.append(
            {
                "namespace": ns,
                "declarations": sz,
                "internal_edges": internal,
                "external_edges": external,
                "external_namespaces": len(ext_targets),
                "cohesion": round(cohesion, 4),
                "mathlib_pr_score": round(score, 4),
                "sample_external_deps": sorted(ext_targets)[:6],
            }
        )

    candidates.sort(key=lambda x: (-x["mathlib_pr_score"], -x["cohesion"], x["external_namespaces"], x["namespace"]))
    return {
        "total_dag_nodes": int(n_nodes),
        "total_dag_edges": int(len(indices)),
        "namespaces_evaluated": len(candidates),
        "elapsed_sec": round(time.time() - t0, 3),
        "top_candidates": candidates[:top_k],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Scan CSR declaration DAG for self-contained Mathlib PR subgraphs.")
    ap.add_argument("--dag", type=Path, required=True, help="Path to dag_cache.npz")
    ap.add_argument("--names", type=Path, required=True, help="Path to dag_names.tsv")
    ap.add_argument("--out", type=Path, required=True, help="Output JSON path")
    ap.add_argument("--min-size", type=int, default=25)
    ap.add_argument("--max-size", type=int, default=3500)
    ap.add_argument("--prefix-depth", type=int, default=2)
    args = ap.parse_args(argv)

    res = scan_dag(args.dag, args.names, args.min_size, args.max_size, args.prefix_depth)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    tmp = args.out.with_suffix(args.out.suffix + ".tmp")
    tmp.write_bytes((json.dumps(res, indent=2) + "\n").encode("utf-8"))
    tmp.replace(args.out)
    print(
        f"Scanned {res['total_dag_nodes']:,} nodes, {res['total_dag_edges']:,} edges "
        f"({res['namespaces_evaluated']} namespaces) in {res['elapsed_sec']}s -> {args.out}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
