"""Command-line interface for welding_rod_query (demo, degraded, normalize, rollout)."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any, Sequence

from welding_rod_query.core import load_project_json
from welding_rod_query.server import WeldingQueryEngine


def _print_json(payload: Any) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def run_demo(db_path: str | Path | None = None) -> dict[str, object]:
    """Execute standard welder queries from sample_data/welder_queries.json."""
    cleanup_dir: tempfile.TemporaryDirectory[str] | None = None
    if db_path is None:
        cleanup_dir = tempfile.TemporaryDirectory(prefix="weld_demo_")
        db_path = Path(cleanup_dir.name) / "demo.db"

    try:
        engine = WeldingQueryEngine(db_path=db_path)
        queries: list[dict[str, Any]] = load_project_json("sample_data/welder_queries.json")
        results: list[dict[str, object]] = []
        for item in queries:
            res = engine.process_query(
                raw_query=str(item["raw_query"]),
                base_metal=str(item.get("base_metal", "")),
                service_temp_c=int(item["service_temp_c"]) if item.get("service_temp_c") is not None else None,
            )
            results.append(
                {
                    "query_id": item["query_id"],
                    "canonical_metal": res["base_metal"]["canonical_grade"],
                    "final_recommendations": res["final_recommendations"],
                    "blocked_tickets_count": len(res["toughness_gate"]["blocked_tickets"]),
                    "config_hash": res["config_hash"],
                }
            )
        summary = engine.ledger.get_summary().to_dict()
        return {
            "mode": "demo",
            "status": "ok",
            "active_version": engine.rollout.active_state.version_tag,
            "config_hash": engine.rollout.active_state.config_hash,
            "processed_count": len(results),
            "results": results,
            "ledger_summary": summary,
        }
    finally:
        if cleanup_dir is not None:
            cleanup_dir.cleanup()


def run_degraded(db_path: str | Path | None = None) -> dict[str, object]:
    """Execute dirty/degraded welding edge cases from sample_data/dirty_welding_cases.json."""
    cleanup_dir: tempfile.TemporaryDirectory[str] | None = None
    if db_path is None:
        cleanup_dir = tempfile.TemporaryDirectory(prefix="weld_degraded_")
        db_path = Path(cleanup_dir.name) / "degraded.db"

    try:
        engine = WeldingQueryEngine(db_path=db_path)
        cases: list[dict[str, Any]] = load_project_json("sample_data/dirty_welding_cases.json")
        case_reports: list[dict[str, object]] = []
        for item in cases:
            res = engine.process_query(
                raw_query=str(item["raw_query"]),
                base_metal=str(item.get("base_metal", "")),
                service_temp_c=int(item["service_temp_c"]) if item.get("service_temp_c") is not None else None,
                override_logits=item.get("override_logits"),
            )
            case_reports.append(
                {
                    "case_id": item["case_id"],
                    "trap": item["trap"],
                    "byte_offsets_verified": res["lexer"]["byte_offsets_verified"],
                    "scc_cycles_broken_count": len(res["rewrite_graph"]["scc_cycles_broken"]),
                    "blocked_downgrades_count": len(res["rewrite_graph"]["blocked_downgrades"]),
                    "blocked_tickets_count": len(res["toughness_gate"]["blocked_tickets"]),
                    "calibration_decision": res["calibration"]["decision"],
                    "is_ood": res["calibration"]["is_ood"],
                    "max_decimal_error": res["calibration"]["max_decimal_error"],
                    "final_recommendations": res["final_recommendations"],
                }
            )
        summary = engine.ledger.get_summary().to_dict()
        return {
            "mode": "degraded",
            "status": "ok",
            "processed_count": len(case_reports),
            "cases": case_reports,
            "ledger_summary": summary,
        }
    finally:
        if cleanup_dir is not None:
            cleanup_dir.cleanup()


def run_normalize(
    query: str,
    metal: str = "",
    temp_c: int | None = None,
    metal_b: str = "",
    preheat_c: int | None = None,
    interpass_c: int | None = None,
    db_path: str | Path | None = None,
) -> dict[str, object]:
    """Normalize a single welding query and return full JSON decision payload."""
    engine = WeldingQueryEngine(db_path=db_path)
    return engine.process_query(
        raw_query=query,
        base_metal=metal,
        base_metal_b=metal_b,
        service_temp_c=temp_c,
        preheat_temp_c=preheat_c,
        interpass_temp_c=interpass_c,
    )


def run_rollout(
    action: str,
    version_tag: str = "dict-v2026.12.05-arctic",
    canary_percent: int = 25,
    expected_revision: int | None = None,
    db_path: str | Path | None = None,
) -> dict[str, object]:
    """Inspect, publish, or revert canary dictionary rollout via SQLite WAL lock."""
    engine = WeldingQueryEngine(db_path=db_path)
    current_rev = engine.rollout.active_state.revision
    target_rev = current_rev if expected_revision is None else expected_revision

    if action == "status":
        return {
            "action": "status",
            "state": engine.rollout.active_state.to_dict(),
            "history_count": len(engine.rollout.history()),
        }
    if action == "publish":
        return engine.rollout.publish_canary(
            expected_revision=target_rev,
            version_tag=version_tag,
            canary_percent=canary_percent,
            operator="cli_operator",
            reason="cli canary publish",
        ).to_dict()
    if action == "revert":
        return engine.rollout.revert_canary(
            expected_revision=target_rev,
            operator="cli_operator",
            reason="cli canary revert",
        ).to_dict()
    raise ValueError(f"Unsupported rollout action: {action}")


def build_parser() -> argparse.ArgumentParser:
    """Construct top-level CLI parser for demo, degraded, normalize, and rollout."""
    parser = argparse.ArgumentParser(
        prog="welding-rod-query",
        description="Welding electrode query normalization and canary dictionary CLI",
    )
    parser.add_argument("--db-path", default=None, help="Optional SQLite WAL database path")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("demo", help="Run baseline welder queries demo")
    sub.add_parser("degraded", help="Run dirty/degraded welding edge-case suite")

    norm_p = sub.add_parser("normalize", help="Normalize a single welder query")
    norm_p.add_argument("--query", required=True, help="Raw welder query text")
    norm_p.add_argument("--metal", default="", help="Optional base metal steel grade")
    norm_p.add_argument("--metal-b", default="", help="Optional second base metal for dissimilar joint")
    norm_p.add_argument("--temp", type=int, default=None, help="Optional service temperature (C)")
    norm_p.add_argument("--preheat", type=int, default=None, help="Optional preheat temperature (C)")
    norm_p.add_argument("--interpass", type=int, default=None, help="Optional interpass temperature (C)")

    roll_p = sub.add_parser("rollout", help="Manage canary dictionary rollout revisions")
    roll_p.add_argument("--action", choices=["status", "publish", "revert"], default="status")
    roll_p.add_argument("--version", default="dict-v2026.12.05-arctic")
    roll_p.add_argument("--canary-pct", type=int, default=25)
    roll_p.add_argument("--expected-revision", type=int, default=None)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint dispatching subcommands and printing JSON output."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "demo":
        _print_json(run_demo(db_path=args.db_path))
        return 0
    if args.command == "degraded":
        _print_json(run_degraded(db_path=args.db_path))
        return 0
    if args.command == "normalize":
        _print_json(
            run_normalize(
                query=args.query,
                metal=args.metal,
                temp_c=args.temp,
                metal_b=args.metal_b,
                preheat_c=args.preheat,
                interpass_c=args.interpass,
                db_path=args.db_path,
            )
        )
        return 0
    if args.command == "rollout":
        _print_json(
            run_rollout(
                action=args.action,
                version_tag=args.version,
                canary_percent=args.canary_pct,
                expected_revision=args.expected_revision,
                db_path=args.db_path,
            )
        )
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
