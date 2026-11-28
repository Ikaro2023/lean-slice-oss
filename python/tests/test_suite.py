#!/usr/bin/env python3
"""Automated unit & negative test suite for lean-slice-oss Python CLI tools."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lean_dag_audit as lda
import scan_mathlib_candidates as smc
import stream_export_audit as sea


class TestLeanDagAudit(unittest.TestCase):
    def test_comment_string_and_char_literal_stripping(self) -> None:
        src = (
            "-- sorry in line comment\n"
            "/- nested /- native_decide -/ axiom fake : Prop -/\n"
            'def msg : String := "sorry admit unsafe"\n'
            "def quoteChar : Char := '\"'\n"
            "theorem caughtAfterQuote : True := sorry\n"
            "def quoteChar2 : Char := '\"'\n"
        )
        clean = lda.strip_lean_comments(src)
        self.assertNotIn("native_decide", clean)
        self.assertNotIn("fake", clean)
        self.assertIn("sorry", clean)

    def test_diamond_and_cycle_dominators(self) -> None:
        # Diamond: R -> A, R -> B, A -> D, B -> D, D -> E; plus cycle E -> A
        adj = {
            "R": ["A", "B"],
            "A": ["D"],
            "B": ["D"],
            "D": ["E"],
            "E": ["A"],
        }
        idom = lda.compute_dominators(adj, "R")
        self.assertIsNone(idom["R"])
        self.assertEqual(idom["A"], "R")
        self.assertEqual(idom["B"], "R")
        self.assertEqual(idom["D"], "R")  # exercises intersect(A, B) == R
        self.assertEqual(idom["E"], "D")

    def test_imports_hygiene_and_unknown_target_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "Lib").mkdir()
            (root / "App").mkdir()
            (root / "Lib" / "Base.lean").write_text("theorem t1 : True := trivial\n", encoding="utf-8")
            (root / "Lib" / "Helper.lean").write_text(
                "public meta import all Lib.Base\ndef h := 1\n", encoding="utf-8"
            )
            (root / "App" / "Dead.lean").write_text("theorem unused : True := trivial\n", encoding="utf-8")
            (root / "App" / "Main.lean").write_text(
                "import Lib.Helper\ntheorem mainThm : True := trivial\n", encoding="utf-8"
            )
            res = lda.analyze_tree("synth", root, target_roots=["App.Main"], prefix_depth=2)
            self.assertEqual(res["total_modules"], 4)
            self.assertEqual(res["forbidden_hits"], {})
            self.assertEqual(res["cones"]["App.Main"]["cone_modules"], 3)
            self.assertEqual(res["standalone_subgraphs"][0]["prefix"], "Lib")
            # Unknown target MUST fail with exit 2
            self.assertEqual(lda.main(["--root", str(root), "--target", "NoSuch.Mod"]), 2)

    def test_forbidden_token_variants(self) -> None:
        cases = [
            "theorem b1 : False := sorryAx _\n",
            "protected axiom b2 : False\n",
            "theorem b3 : True := by decide +native\n",
            "theorem b4 : True := by bv_decide\n",
        ]
        for idx, body in enumerate(cases):
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                (root / f"Bad{idx}.lean").write_text(body, encoding="utf-8")
                self.assertEqual(lda.main(["--root", str(root), "--fail-on-forbidden"]), 1, msg=body)

    def test_empty_root_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(lda.main(["--root", td, "--fail-on-forbidden"]), 2)


class TestStreamExportAudit(unittest.TestCase):
    def test_negative_suite_rejects_all_12_tampers_with_exact_reasons(self) -> None:
        neg = sea.run_negative_tests()
        self.assertTrue(neg["all_negative_tests_rejected"], msg=json.dumps(neg, indent=2))
        self.assertEqual(neg["cases_count"], 12)

    def test_positive_exporter_valid_stream_passes(self) -> None:
        sample = (
            '{"meta":{"format":{"version":"3.1.0"},"exporter":{"name":"lean4export","version":"3.1.0"},'
            '"lean":{"version":"4.33.1","githash":"819816b2e0a3bf405af45ae5c7af2491d8f5bee6"}}}\n'
            '{"in":1,"str":{"pre":0,"str":"propext"}}\n'
            '{"in":2,"str":{"pre":0,"str":"True"}}\n'
            '{"ie":0,"sort":0}\n'
            '{"axiom":{"name":1,"levelParams":[],"type":0,"isUnsafe":false}}\n'
            '{"thm":{"name":2,"levelParams":[],"type":0,"value":0,"all":[2]}}\n'
        )
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "ok.export"
            out = Path(td) / "out.json"
            p.write_text(sample, encoding="utf-8")
            rc = sea.main(["--export", str(p), "--self-test", "--out", str(out)])
            self.assertEqual(rc, 0)
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertTrue(data["positive_audit"]["passed"])
            self.assertEqual(data["positive_audit"]["axioms_found"], ["propext"])
            self.assertEqual(data["positive_audit"]["axioms_found_components"], [[["str", "propext"]]])


class TestScanMathlibCandidates(unittest.TestCase):
    def test_synthetic_csr_scan_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            # 30 nodes in Custom.ModA with dense internal edges, 0 external deps
            n = 30
            indptr = np.arange(n + 1, dtype=np.int64)
            indices = np.array([(i + 1) % n for i in range(n)], dtype=np.int64)
            dag_p = td_p / "dag.npz"
            names_p = td_p / "names.tsv"
            np.savez(dag_p, indptr=indptr, indices=indices)
            names_p.write_text(
                "\n".join(f"{i}\tCustom.ModA.thm_{i}" for i in range(n)) + "\n", encoding="utf-8"
            )
            res = smc.scan_dag(dag_p, names_p, min_size=10, max_size=100)
            self.assertEqual(res["total_dag_nodes"], n)
            self.assertEqual(len(res["top_candidates"]), 1)
            self.assertEqual(res["top_candidates"][0]["namespace"], "Custom.ModA")
            self.assertEqual(res["top_candidates"][0]["cohesion"], 1.0)
            # Negative CSR validation: out-of-range index rejected
            bad_p = td_p / "bad.npz"
            np.savez(bad_p, indptr=np.array([0, 1]), indices=np.array([-1]))
            bad_names = td_p / "bad.tsv"
            bad_names.write_text("0\tA.B\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                smc.scan_dag(bad_p, bad_names)


if __name__ == "__main__":
    unittest.main(verbosity=2)
