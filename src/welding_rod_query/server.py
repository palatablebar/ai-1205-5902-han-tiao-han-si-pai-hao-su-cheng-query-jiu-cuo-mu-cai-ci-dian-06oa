"""Pure-stdlib ThreadingHTTPServer and orchestration engine for welding_rod_query."""

from __future__ import annotations

import argparse
import json
import os
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Sequence
from urllib.parse import urlparse

from welding_rod_query.arc_spec_calibrator import ArcSpecCalibratorService
from welding_rod_query.arc_spec_calibrator.contracts import CandidateFeatureVector
from welding_rod_query.base_metal_norm import BaseMetalNormService, DissimilarJointNormalization
from welding_rod_query.core import (
    ConfigHashMismatchError,
    OptimisticLockConflictError,
    WeldSqliteStore,
)
from welding_rod_query.electrode_code_lexer import ElectrodeLexerService
from welding_rod_query.filler_alias_graph import FillerAliasGraphService
from welding_rod_query.toughness_floor_gate import ToughnessFloorGateService
from welding_rod_query.weld_audit_ledger import WeldAuditLedgerService
from welding_rod_query.weld_dict_rollout import WeldDictRolloutService

ROUTE_CATALOG: tuple[dict[str, str], ...] = (
    {"method": "GET", "path": "/healthz", "summary": "Service liveness and active config_hash"},
    {"method": "GET", "path": "/routes", "summary": "Available HTTP routes"},
    {"method": "POST", "path": "/api/v1/welding/query", "summary": "Execute full rewrite, gate, calibration, and ledger trace"},
    {"method": "POST", "path": "/api/v1/welding/canary/publish", "summary": "Publish canary dictionary revision with optimistic lock"},
    {"method": "POST", "path": "/api/v1/welding/canary/revert", "summary": "Revert canary dictionary to baseline under optimistic lock"},
    {"method": "GET", "path": "/api/v1/welding/ledger/summary", "summary": "Retrieve cached or aggregated audit ledger summary"},
)


class WeldingQueryEngine:
    """Thread-safe pipeline coordinator linking M1..M7 subpackages."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self._lock = threading.RLock()
        self.store = WeldSqliteStore(db_path=db_path)
        self.lexer = ElectrodeLexerService()
        self.metal_norm = BaseMetalNormService()
        self.alias_graph = FillerAliasGraphService()
        self.toughness_gate = ToughnessFloorGateService()
        self.calibrator = ArcSpecCalibratorService()
        self.ledger = WeldAuditLedgerService(store=self.store)
        self.rollout = WeldDictRolloutService(
            store=self.store,
            alias_service=self.alias_graph,
            toughness_service=self.toughness_gate,
            ledger_service=self.ledger,
        )

    def process_query(
        self,
        raw_query: str,
        base_metal: str = "",
        service_temp_c: int | None = None,
        expected_config_hash: str | None = None,
        override_logits: Sequence[float] | None = None,
        base_metal_b: str = "",
        preheat_temp_c: int | None = None,
        interpass_temp_c: int | None = None,
    ) -> dict[str, object]:
        """Run end-to-end M1->M2->M3->M4->M5->M7 welding rod query pipeline."""
        with self._lock:
            lex_res = self.lexer.tokenize(raw_query)
            target_metal_a, target_metal_b = self._resolve_joint_metals(
                base_metal=base_metal,
                base_metal_b=base_metal_b,
                metal_hints=lex_res.extracted_metal_hints,
            )

            dissimilar_joint: DissimilarJointNormalization | None = None
            if target_metal_b:
                candidate_joint = self.metal_norm.normalize_pair(
                    target_metal_a,
                    target_metal_b,
                    service_temp_c=service_temp_c
                    if service_temp_c is not None
                    else lex_res.detected_temp_c,
                )
                if candidate_joint.is_dissimilar:
                    dissimilar_joint = candidate_joint
                    metal_res = candidate_joint.governing_base_metal()
                else:
                    # Two sides that share one equivalence class are the same base
                    # metal, not a dissimilar joint; fall back to single-metal path.
                    metal_res = candidate_joint.side_a
            else:
                metal_res = self.metal_norm.normalize(target_metal_a)

            # Thermal conditions are resolved independently so that preheat and
            # interpass never contaminate the service (impact test) temperature.
            effective_temp = self._resolve_service_temp(
                explicit_temp_c=service_temp_c,
                detected_temp_c=lex_res.detected_temp_c,
                metal_default_c=metal_res.default_impact_temp_c,
            )
            effective_preheat = self._resolve_optional_temp(
                explicit_temp_c=preheat_temp_c,
                detected_temp_c=lex_res.detected_preheat_temp_c,
            )
            effective_interpass = self._resolve_optional_temp(
                explicit_temp_c=interpass_temp_c,
                detected_temp_c=lex_res.detected_interpass_temp_c,
            )

            rewrite_res = self.alias_graph.rewrite_query(
                lexer_result=lex_res,
                base_metal=metal_res,
                expected_config_hash=expected_config_hash,
                service_temp_c=effective_temp,
                dissimilar_joint=dissimilar_joint,
            )

            candidate_specs = [cand.spec for cand in rewrite_res.candidates]
            gate_res = self.toughness_gate.evaluate(
                candidate_specs=candidate_specs,
                base_metal=metal_res,
                service_temp_c=effective_temp,
                expected_config_hash=expected_config_hash,
                dissimilar_joint=dissimilar_joint,
            )

            passed_map = {item.filler_code: item for item in gate_res.passed}
            features: list[CandidateFeatureVector] = []
            for cand in rewrite_res.candidates:
                passed_item = passed_map.get(cand.code)
                margin_ratio = passed_item.margin_ratio if passed_item is not None else -0.8
                features.append(
                    CandidateFeatureVector(
                        code=cand.code,
                        raw_logit=0.0,
                        lexical_similarity=cand.lexical_similarity,
                        metallurgical_fit=cand.metallurgical_fit,
                        toughness_margin_ratio=margin_ratio,
                    )
                )

            cal_res = self.calibrator.calibrate_candidates(
                features=features,
                domain_token_coverage=lex_res.domain_token_coverage,
                has_base_metal_match=metal_res.matched,
                override_logits=override_logits,
            )

            ledger_entry = self.ledger.record_execution(
                raw_query=raw_query,
                rewrite_result=rewrite_res,
                toughness_result=gate_res,
                calibration_report=cal_res,
            )

            recommended_codes: list[dict[str, object]] = []
            if not cal_res.is_ood:
                for cal_cand in cal_res.candidates:
                    if cal_cand.code in passed_map:
                        passed_info = passed_map[cal_cand.code]
                        recommended_codes.append(
                            {
                                "code": cal_cand.code,
                                "probability": round(cal_cand.probability, 6),
                                "kv2_joules": round(passed_info.actual_kv2_joules, 2),
                                "diffusible_hydrogen_ml": round(passed_info.actual_hydrogen_ml, 2),
                            }
                        )

            return {
                "trace_id": ledger_entry.trace_id,
                "config_hash": rewrite_res.config_hash,
                "version_tag": rewrite_res.version_tag,
                "effective_service_temp_c": effective_temp,
                "effective_preheat_temp_c": effective_preheat,
                "effective_interpass_temp_c": effective_interpass,
                "thermal_conditions": {
                    "service_temp_c": effective_temp,
                    "preheat_temp_c": effective_preheat,
                    "interpass_temp_c": effective_interpass,
                },
                "dissimilar_joint": dissimilar_joint.to_dict() if dissimilar_joint is not None else None,
                "lexer": lex_res.to_dict(),
                "base_metal": metal_res.to_dict(),
                "rewrite_graph": rewrite_res.to_dict(),
                "toughness_gate": gate_res.to_dict(),
                "calibration": cal_res.to_dict(),
                "final_recommendations": recommended_codes,
                "ledger_entry": ledger_entry.to_dict(),
            }

    @staticmethod
    def _resolve_joint_metals(
        base_metal: str,
        base_metal_b: str,
        metal_hints: Sequence[str],
    ) -> tuple[str, str]:
        """Resolve the two base-metal sides of a possibly dissimilar joint.

        Explicit ``base_metal``/``base_metal_b`` fields win. When only one side
        is given explicitly, the second side is taken from the remaining metal
        hint in the query text (i.e. the other half of a dissimilar joint).
        """
        explicit_a = base_metal.strip()
        explicit_b = base_metal_b.strip()
        if explicit_a and explicit_b:
            return explicit_a, explicit_b

        hints = [h for h in metal_hints if h and h.strip()]
        if explicit_a:
            for hint in hints:
                if hint != explicit_a:
                    return explicit_a, hint
            return explicit_a, ""

        if explicit_b:
            for hint in hints:
                if hint != explicit_b:
                    return hint, explicit_b
            return "", explicit_b

        if len(hints) >= 2:
            # Corpus order is not a contract: ordering is canonicalized by M2.
            return hints[0], hints[1]
        if len(hints) == 1:
            return hints[0], ""
        return "", ""

    @staticmethod
    def _resolve_service_temp(
        explicit_temp_c: int | None,
        detected_temp_c: int | None,
        metal_default_c: int,
    ) -> int:
        """Resolve service temperature from explicit/decimal-lexed input or metal default."""
        if explicit_temp_c is not None:
            return int(explicit_temp_c)
        if detected_temp_c is not None:
            return int(detected_temp_c)
        return int(metal_default_c)

    @staticmethod
    def _resolve_optional_temp(
        explicit_temp_c: int | None,
        detected_temp_c: int | None,
    ) -> int | None:
        """Resolve optional preheat/interpass temperature without service fallback."""
        if explicit_temp_c is not None:
            return int(explicit_temp_c)
        if detected_temp_c is not None:
            return int(detected_temp_c)
        return None


def _make_handler(engine: WeldingQueryEngine) -> type[BaseHTTPRequestHandler]:
    class WeldingRequestHandler(BaseHTTPRequestHandler):
        server_version = "WeldingRodQueryHTTP/0.1"

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, status: int, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json_body(self) -> dict[str, Any]:
            length_hdr = self.headers.get("Content-Length", "0")
            try:
                length = int(length_hdr)
            except ValueError as exc:
                raise ValueError("Invalid Content-Length header") from exc
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("JSON request body must be an object")
            return data

        def do_GET(self) -> None:
            path = urlparse(self.path).path
            if path == "/healthz":
                state = engine.rollout.active_state
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "status": "ok",
                        "service": "welding-rod-query",
                        "revision": state.revision,
                        "version_tag": state.version_tag,
                        "config_hash": state.config_hash,
                        "journal_mode": state.journal_mode,
                    },
                )
                return

            if path == "/routes":
                self._send_json(HTTPStatus.OK, {"routes": list(ROUTE_CATALOG)})
                return

            if path == "/api/v1/welding/ledger/summary":
                summary = engine.ledger.get_summary()
                self._send_json(HTTPStatus.OK, summary.to_dict())
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found", "path": path})

        def do_POST(self) -> None:
            path = urlparse(self.path).path
            try:
                body = self._read_json_body()
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid_json", "detail": str(exc)})
                return

            try:
                if path == "/api/v1/welding/query":
                    raw_query = str(body.get("query", "")).strip()
                    if not raw_query:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": "query is required"})
                        return
                    temp_raw = body.get("service_temp_c")
                    service_temp = int(temp_raw) if temp_raw is not None else None
                    preheat_raw = body.get("preheat_temp_c")
                    preheat_temp = int(preheat_raw) if preheat_raw is not None else None
                    interpass_raw = body.get("interpass_temp_c")
                    interpass_temp = int(interpass_raw) if interpass_raw is not None else None
                    result = engine.process_query(
                        raw_query=raw_query,
                        base_metal=str(body.get("base_metal", "")),
                        service_temp_c=service_temp,
                        expected_config_hash=body.get("expected_config_hash"),
                        override_logits=body.get("override_logits"),
                        base_metal_b=str(body.get("base_metal_b", "")),
                        preheat_temp_c=preheat_temp,
                        interpass_temp_c=interpass_temp,
                    )
                    self._send_json(HTTPStatus.OK, result)
                    return

                if path == "/api/v1/welding/canary/publish":
                    expected_rev = int(body.get("expected_revision", engine.rollout.active_state.revision))
                    transition = engine.rollout.publish_canary(
                        expected_revision=expected_rev,
                        version_tag=str(body.get("version_tag", "dict-v2026.12.05-arctic")),
                        canary_percent=int(body.get("canary_percent", 25)),
                        policy_overrides=body.get("policy_overrides"),
                        operator=str(body.get("operator", "api_operator")),
                        reason=str(body.get("reason", "http canary publish")),
                    )
                    self._send_json(HTTPStatus.OK, transition.to_dict())
                    return

                if path == "/api/v1/welding/canary/revert":
                    expected_rev = int(body.get("expected_revision", engine.rollout.active_state.revision))
                    transition = engine.rollout.revert_canary(
                        expected_revision=expected_rev,
                        operator=str(body.get("operator", "api_operator")),
                        reason=str(body.get("reason", "http canary revert")),
                    )
                    self._send_json(HTTPStatus.OK, transition.to_dict())
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found", "path": path})
            except OptimisticLockConflictError as exc:
                self._send_json(
                    HTTPStatus.CONFLICT,
                    {
                        "error": "optimistic_lock_conflict",
                        "expected_revision": exc.expected_revision,
                        "actual_revision": exc.actual_revision,
                        "detail": str(exc),
                    },
                )
            except ConfigHashMismatchError as exc:
                self._send_json(
                    HTTPStatus.CONFLICT,
                    {
                        "error": "config_hash_mismatch",
                        "expected_hash": exc.expected_hash,
                        "active_hash": exc.actual_hash,
                        "module": exc.module_name,
                        "detail": str(exc),
                    },
                )
            except (TypeError, ValueError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "bad_request", "detail": str(exc)})

    return WeldingRequestHandler


def create_server(
    host: str = "127.0.0.1",
    port: int = 8000,
    db_path: str | Path | None = None,
) -> tuple[ThreadingHTTPServer, WeldingQueryEngine]:
    """Create configured ThreadingHTTPServer bound to host:port."""
    engine = WeldingQueryEngine(db_path=db_path)
    handler_cls = _make_handler(engine)
    httpd = ThreadingHTTPServer((host, port), handler_cls)
    return httpd, engine


def main(argv: Sequence[str] | None = None) -> int:
    """Launch HTTP server from CLI arguments or environment configuration."""
    parser = argparse.ArgumentParser(description="Welding rod query HTTP server")
    parser.add_argument("--host", default=os.environ.get("WELD_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("WELD_PORT", "8000")))
    parser.add_argument("--db-path", default=None)
    args = parser.parse_args(argv)

    httpd, _ = create_server(host=args.host, port=args.port, db_path=args.db_path)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
