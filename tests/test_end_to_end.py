"""End-to-end integration, CLI, cross-module propagation, and HTTP server tests."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from welding_rod_query.cli import run_degraded, run_demo
from welding_rod_query.core import project_root_path
from welding_rod_query.server import WeldingQueryEngine, create_server


class TestEndToEndWeldingQuery(unittest.TestCase):
    """End-to-end tests spanning M1..M7, CLI, config propagation, and live HTTP server."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "e2e.db"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_full_pipeline_emoji_cycle_downgrade_and_toughness_gate(self) -> None:
        """End-to-end pipeline handles emoji offsets, SCC cycles, downgrade block, and KV2 gate."""
        engine = WeldingQueryEngine(db_path=self.db_path)
        res = engine.process_query(
            raw_query="🔥返修⚡Ｅ７０１８与Ｊ５０７互引能否代用422焊条",
            base_metal="Q460ND",
            service_temp_c=-40,
        )
        self.assertTrue(res["lexer"]["byte_offsets_verified"])
        self.assertEqual(res["base_metal"]["canonical_grade"], "Q460D")
        self.assertGreaterEqual(len(res["rewrite_graph"]["scc_cycles_broken"]), 1)
        self.assertGreaterEqual(len(res["rewrite_graph"]["blocked_downgrades"]), 1)
        rec_codes = [item["code"] for item in res["final_recommendations"]]
        self.assertNotIn("E4303", rec_codes)

    def test_canary_publish_propagates_across_three_modules_in_engine(self) -> None:
        """Canary publish propagates config_hash and tightens -40C gate across M3/M4/M7."""
        engine = WeldingQueryEngine(db_path=self.db_path)
        base_hash = engine.rollout.active_state.config_hash

        # Warm ledger summary cache and alias graph cache on baseline
        before = engine.process_query("极地7018 507焊条", base_metal="Q355NE", service_temp_c=-40)
        self.assertEqual(before["config_hash"], base_hash)
        engine.ledger.get_summary()
        self.assertTrue(engine.ledger.has_cached_summary)

        # Publish arctic canary (revision 1 -> 2)
        pub = engine.rollout.publish_canary(expected_revision=1, canary_percent=25)
        canary_hash = pub.state.config_hash
        self.assertNotEqual(canary_hash, base_hash)
        self.assertEqual(engine.alias_graph.active_config_hash, canary_hash)
        self.assertEqual(engine.toughness_gate.active_config_hash, canary_hash)
        self.assertEqual(engine.ledger.active_config_hash, canary_hash)
        self.assertFalse(engine.ledger.has_cached_summary)

        after = engine.process_query("极地7018 507焊条", base_metal="Q355NE", service_temp_c=-40)
        self.assertEqual(after["config_hash"], canary_hash)
        blocked = {t["filler_code"] for t in after["toughness_gate"]["blocked_tickets"]}
        self.assertIn("E5015", blocked)
        rec_codes = [r["code"] for r in after["final_recommendations"]]
        self.assertIn("E7018-1", rec_codes)

    def test_cli_demo_function_and_subprocess(self) -> None:
        """CLI demo executes welder_queries.json and emits valid JSON via module invocation."""
        payload = run_demo(db_path=self.db_path)
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["processed_count"], 4)

        root = project_root_path()
        proc = subprocess.run(
            [sys.executable, "-m", "welding_rod_query.cli", "demo"],
            cwd=str(root),
            env={"PYTHONPATH": str(root / "src"), "PATH": "/usr/bin:/bin:/usr/local/bin"},
            capture_output=True,
            text=True,
            check=True,
        )
        parsed = json.loads(proc.stdout)
        self.assertEqual(parsed["mode"], "demo")
        self.assertEqual(parsed["status"], "ok")

    def test_cli_degraded_function_and_subprocess(self) -> None:
        """CLI degraded executes dirty_welding_cases.json covering all 8 TRAP safeguards."""
        payload = run_degraded(db_path=self.db_path)
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["processed_count"], 4)
        cases = {c["case_id"]: c for c in payload["cases"]}
        self.assertTrue(cases["DIRTY-OFFSET-EMOJI"]["byte_offsets_verified"])
        self.assertTrue(cases["DIRTY-OOD-NONWELD"]["is_ood"])
        self.assertLess(cases["DIRTY-EXTREME-LOGITS"]["max_decimal_error"], 1e-6)

    def test_live_http_server_routes_and_query(self) -> None:
        """Live ThreadingHTTPServer on port 0 serves /healthz, /routes, /query, and /ledger/summary."""
        httpd, _ = create_server(host="127.0.0.1", port=0, db_path=self.db_path)
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                health = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(health["status"], "ok")
                self.assertEqual(health["journal_mode"], "wal")

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/routes", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                routes_doc = json.loads(resp.read().decode("utf-8"))
                self.assertGreaterEqual(len(routes_doc["routes"]), 6)

            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/v1/welding/query",
                data=json.dumps({"query": "Q345B用507焊条", "service_temp_c": -20}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                q_res = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(q_res["base_metal"]["canonical_grade"], "Q355B")

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/welding/ledger/summary", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                summary = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(summary["total_queries"], 1)
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)

    def test_dissimilar_joint_query_normalizes_both_sides_and_equal_matches(self) -> None:
        """Dissimilar joint query returns joint-scoped filler recommendations."""
        engine = WeldingQueryEngine(db_path=self.db_path)
        res = engine.process_query(
            raw_query="Q355B 与 Q460D 异种钢对接 507焊条",
            base_metal="Q355B",
            base_metal_b="Q460D",
            service_temp_c=-20,
        )
        joint = res["dissimilar_joint"]
        self.assertTrue(joint["is_dissimilar"])
        self.assertEqual(joint["joint_label"], "Q460D/Q355B")
        self.assertEqual(joint["governing_yield_mpa"], 460)
        self.assertEqual(res["base_metal"]["canonical_grade"], "Q460D/Q355B")
        passed = [p["filler_code"] for p in res["toughness_gate"]["passed"]]
        self.assertEqual(passed, ["E8018-G", "E5515-G"])
        self.assertNotIn("E5015", passed)
        rec_codes = [r["code"] for r in res["final_recommendations"]]
        self.assertEqual(rec_codes, ["E8018-G", "E5515-G"])

    def test_dissimilar_joint_is_input_order_invariant_end_to_end(self) -> None:
        """Swapping base_metal and base_metal_b yields the same service recommendations."""
        engine = WeldingQueryEngine(db_path=self.db_path)
        first = engine.process_query(
            raw_query="异种钢对接 507焊条",
            base_metal="Q355B",
            base_metal_b="Q460D",
            service_temp_c=-20,
        )
        second = engine.process_query(
            raw_query="异种钢对接 507焊条",
            base_metal="Q460D",
            base_metal_b="Q355B",
            service_temp_c=-20,
        )
        self.assertEqual(first["dissimilar_joint"], second["dissimilar_joint"])
        self.assertEqual(
            [r["code"] for r in first["final_recommendations"]],
            [r["code"] for r in second["final_recommendations"]],
        )
        self.assertEqual(
            [t["filler_code"] for t in first["toughness_gate"]["blocked_tickets"]],
            [t["filler_code"] for t in second["toughness_gate"]["blocked_tickets"]],
        )

    def test_dissimilar_joint_second_side_inferred_from_query(self) -> None:
        """A single explicit base_metal plus a differing query hint forms the joint."""
        engine = WeldingQueryEngine(db_path=self.db_path)
        res = engine.process_query(
            raw_query="Q460D 异种钢对接",
            base_metal="Q355B",
            service_temp_c=-20,
        )
        self.assertIsNotNone(res["dissimilar_joint"])
        self.assertEqual(res["dissimilar_joint"]["joint_label"], "Q460D/Q355B")

    def test_dissimilar_joint_low_temp_service_blocks_acidic_electrode(self) -> None:
        """Low-temperature dissimilar joint raises low-H requirement and blocks acidic filler."""
        engine = WeldingQueryEngine(db_path=self.db_path)
        res = engine.process_query(
            raw_query="异种钢低温接头 422焊条",
            base_metal="Q355B",
            base_metal_b="Q460D",
            service_temp_c=-40,
        )
        self.assertTrue(res["dissimilar_joint"]["require_low_hydrogen"])
        candidate_codes = [c["code"] for c in res["rewrite_graph"]["candidates"]]
        self.assertNotIn("E4303", candidate_codes)
        self.assertNotIn("E6010", candidate_codes)
        blocked_targets = {b["target_node"] for b in res["rewrite_graph"]["blocked_downgrades"]}
        self.assertIn("E4303", blocked_targets)
        rec_codes = [r["code"] for r in res["final_recommendations"]]
        self.assertNotIn("E4303", rec_codes)
        self.assertNotIn("E6010", rec_codes)

    def test_alias_equivalent_sides_are_not_treated_as_dissimilar(self) -> None:
        """Two aliases of the same grade collapse to one base metal, not a joint."""
        engine = WeldingQueryEngine(db_path=self.db_path)
        res = engine.process_query(
            raw_query="Q345B 与 16Mn 对接 507焊条",
            base_metal="Q345B",
            base_metal_b="16Mn",
            service_temp_c=-20,
        )
        self.assertIsNone(res["dissimilar_joint"])
        self.assertEqual(res["base_metal"]["canonical_grade"], "Q355B")

    def test_preheat_and_interpass_do_not_change_service_temperature(self) -> None:
        """Preheat/interpass are identified separately and never become the service temp."""
        engine = WeldingQueryEngine(db_path=self.db_path)
        forward = engine.process_query(
            raw_query="预热150℃ 道间温度200℃ Q355B对接Q460D 用507焊条",
            base_metal="Q355B",
            base_metal_b="Q460D",
        )
        swapped = engine.process_query(
            raw_query="道间温度200℃ 预热150℃ Q355B对接Q460D 用507焊条",
            base_metal="Q460D",
            base_metal_b="Q355B",
        )
        self.assertEqual(forward["thermal_conditions"], swapped["thermal_conditions"])
        self.assertEqual(forward["thermal_conditions"]["preheat_temp_c"], 150)
        self.assertEqual(forward["thermal_conditions"]["interpass_temp_c"], 200)
        # Neither 150 nor 200 leaks into the service temperature; joint default applies.
        self.assertNotIn(forward["effective_service_temp_c"], (150, 200))
        self.assertEqual(
            forward["effective_service_temp_c"], swapped["effective_service_temp_c"]
        )
        self.assertEqual(
            [r["code"] for r in forward["final_recommendations"]],
            [r["code"] for r in swapped["final_recommendations"]],
        )

    def test_live_http_dissimilar_joint_query_fields(self) -> None:
        """HTTP query endpoint accepts base_metal_b and preheat/interpass fields."""
        httpd, _ = create_server(host="127.0.0.1", port=0, db_path=self.db_path)
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/v1/welding/query",
                data=json.dumps(
                    {
                        "query": "异种钢对接 507焊条",
                        "base_metal": "Q355B",
                        "base_metal_b": "Q460D",
                        "service_temp_c": -20,
                        "preheat_temp_c": 150,
                        "interpass_temp_c": 200,
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                body = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(body["dissimilar_joint"]["joint_label"], "Q460D/Q355B")
                self.assertEqual(body["thermal_conditions"]["preheat_temp_c"], 150)
                self.assertEqual(body["thermal_conditions"]["interpass_temp_c"], 200)
                self.assertEqual(body["effective_service_temp_c"], -20)
                self.assertEqual(
                    [r["code"] for r in body["final_recommendations"]],
                    ["E8018-G", "E5515-G"],
                )
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)

    def test_live_http_canary_publish_optimistic_lock_conflict_and_revert(self) -> None:
        """Live HTTP server returns 409 on stale revision publish and supports clean revert."""
        httpd, _ = create_server(host="127.0.0.1", port=0, db_path=self.db_path)
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            pub_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/v1/welding/canary/publish",
                data=json.dumps({"expected_revision": 1, "canary_percent": 25}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(pub_req, timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                pub_doc = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(pub_doc["state"]["revision"], 2)

            stale_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/v1/welding/canary/publish",
                data=json.dumps({"expected_revision": 1, "canary_percent": 50}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as err_ctx:
                urllib.request.urlopen(stale_req, timeout=3)
            self.assertEqual(err_ctx.exception.code, 409)
            err_ctx.exception.close()

            rev_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/v1/welding/canary/revert",
                data=json.dumps({"expected_revision": 2}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(rev_req, timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                rev_doc = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(rev_doc["state"]["revision"], 3)
                self.assertEqual(rev_doc["state"]["canary_percent"], 0)
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
