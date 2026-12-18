"""Amazon Bedrock Converse Scenario Director & AI Analyst (1 call per completed cycle).

Enforces strict structured JSON tool-schema responses, PII screening, approved template
and range bounds, anti-repeat incident coverage across the 20 templates, and honest
deterministic fallback whenever Bedrock is unconfigured, throttled, or returns invalid output.
"""

from __future__ import annotations

from collections.abc import Mapping
import json
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from railfrost.domain.constants import UNKNOWN_VALUE
from railfrost.schemas.scenario import assert_no_forbidden_pii
from railfrost.schemas.simulation import (
    APPROVED_DISRUPTION_TYPES,
    APPROVED_ORIGIN_STATIONS,
    APPROVED_SERVICE_IDS,
    CycleIncidentPlan,
    SimulationAdjustmentSpec,
)

DEFAULT_BEDROCK_MODEL_ID = "apac.amazon.nova-lite-v1:0"

_CYCLE_ANALYSIS_TOOL_SPEC: dict[str, Any] = {
    "toolSpec": {
        "name": "submit_cycle_analysis_and_next_plan",
        "description": (
            "Record grounded AI Analyst evaluation of the completed cycle and either select an uncovered "
            "seed template OR dynamically compose a novel unseen bounded disruption scenario from approved components."
        ),
        "inputSchema": {
            "json": {
                "type": "object",
                "properties": {
                    "analyst_summary": {"type": "string"},
                    "incident_explanation": {"type": "string"},
                    "discrepancies": {"type": "array", "items": {"type": "string"}},
                    "uncertainty_notes": {"type": "array", "items": {"type": "string"}},
                    "weaknesses_identified": {"type": "array", "items": {"type": "string"}},
                    "missing_evidence": {"type": "array", "items": {"type": "string"}},
                    "limitations": {"type": "array", "items": {"type": "string"}},
                    "recommended_dwell_bonus_minutes": {"type": "number"},
                    "recommended_boarding_relief_ratio": {"type": "number"},
                    "recommended_advisory_lead_minutes": {"type": "number"},
                    "composition_mode": {
                        "type": "string",
                        "enum": ["SEED_TEMPLATE", "DYNAMIC_COMPOSED"],
                    },
                    "next_template_id": {"type": "string"},
                    "dynamic_title": {"type": "string"},
                    "dynamic_severity": {"type": "string", "enum": ["LOW", "MODERATE", "HIGH", "SEVERE"]},
                    "dynamic_category": {
                        "type": "string",
                        "enum": ["COMPOUND", "CASCADING", "RARE_CONFLICT", "RECOVERY", "UNKNOWN_EVIDENCE"],
                    },
                    "dynamic_disruptions": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "disruption_type": {"type": "string"},
                                "affected_service_id": {"type": "string"},
                                "origin_station_id": {"type": "string"},
                                "seed_delay_minutes": {"type": "number"},
                            },
                            "required": [
                                "disruption_type",
                                "affected_service_id",
                                "origin_station_id",
                                "seed_delay_minutes",
                            ],
                        },
                    },
                    "dynamic_platform_1_surge": {"type": "integer"},
                    "dynamic_platform_2_surge": {"type": "integer"},
                    "dynamic_lift_pf2_status": {"type": "string", "enum": ["AVAILABLE", "UNAVAILABLE", "UNKNOWN"]},
                    "dynamic_include_unknown_annex": {"type": "boolean"},
                    "dynamic_stale_telemetry": {"type": "boolean"},
                    "dynamic_unknown_pf2_baseline": {"type": "boolean"},
                    "dynamic_unknown_transfer_policy": {"type": "boolean"},
                    "dynamic_conflicting_source": {"type": "boolean"},
                    "next_selection_rationale": {"type": "string"},
                },
                "required": [
                    "analyst_summary",
                    "incident_explanation",
                    "discrepancies",
                    "uncertainty_notes",
                    "weaknesses_identified",
                    "missing_evidence",
                    "limitations",
                    "recommended_dwell_bonus_minutes",
                    "recommended_boarding_relief_ratio",
                    "recommended_advisory_lead_minutes",
                    "composition_mode",
                    "next_selection_rationale",
                ],
                "additionalProperties": False,
            }
        },
    }
}


def select_deterministic_next_template(
    *,
    templates_catalog: list[dict[str, Any]],
    covered_template_ids: list[str],
    cycle_index: int,
) -> dict[str, Any]:
    """Pick the next distinct uncovered incident template deterministically."""
    covered_set = set(covered_template_ids)
    uncovered = [tpl for tpl in templates_catalog if tpl.get("template_id") not in covered_set]
    if uncovered:
        return dict(uncovered[0])
    last_id = covered_template_ids[-1] if covered_template_ids else ""
    candidates = [tpl for tpl in templates_catalog if tpl.get("template_id") != last_id] or templates_catalog
    return dict(candidates[cycle_index % len(candidates)])


def compose_deterministic_novel_plan(
    *,
    cycle_index: int,
    covered_signatures: set[str],
    adjustment: SimulationAdjustmentSpec,
    director_source: str,
) -> CycleIncidentPlan:
    """Synthesize a novel bounded multi-train / conflicting / recovery scenario outside fixed 20 seeds."""
    services = sorted(APPROVED_SERVICE_IDS)
    stations = sorted(APPROVED_ORIGIN_STATIONS)
    dtypes = [d for d in sorted(APPROVED_DISRUPTION_TYPES) if d != "NONE_NOMINAL"]
    for offset in range(12):
        idx = cycle_index + offset
        s1 = services[idx % len(services)]
        s2 = services[(idx + 2) % len(services)]
        plan = CycleIncidentPlan.compose_dynamic(
            title=f"Adaptive Compound Wave ({s1} + {s2}, Cycle {cycle_index + 1})",
            severity=["MODERATE", "HIGH", "SEVERE"][idx % 3],
            scenario_category=["COMPOUND", "CASCADING", "RARE_CONFLICT", "RECOVERY"][idx % 4],
            disruptions=[
                {
                    "disruption_type": dtypes[idx % len(dtypes)],
                    "affected_service_id": s1,
                    "origin_station_id": stations[idx % 2],
                    "seed_delay_minutes": 18 + ((idx * 7) % 55),
                },
                {
                    "disruption_type": dtypes[(idx + 1) % len(dtypes)],
                    "affected_service_id": s2,
                    "origin_station_id": stations[(idx + 1) % 3],
                    "seed_delay_minutes": 12 + ((idx * 5) % 45),
                },
            ],
            platform_1_surge=15 + ((idx * 9) % 45),
            platform_2_surge=10 + ((idx * 6) % 40),
            lift_pf2_status=["AVAILABLE", "UNKNOWN", "UNAVAILABLE"][idx % 3],
            include_unknown_annex=(idx % 4 == 1),
            stale_telemetry=(idx % 5 == 0),
            unknown_pf2_baseline=(idx % 6 == 0),
            unknown_transfer_policy=(idx % 7 == 0),
            conflicting_source=(idx % 3 == 2),
            director_source=director_source,
            candidate_adjustment=adjustment,
        )
        if plan.structure_signature not in covered_signatures:
            return plan
    return plan


class BedrockScenarioDirector:
    """Single-call-per-cycle Bedrock Scenario Director + AI Analyst with strict validation."""

    def __init__(
        self,
        *,
        model_id: str = DEFAULT_BEDROCK_MODEL_ID,
        bedrock_client: Any | None = None,
        region_name: str = "ap-south-1",
    ) -> None:
        self.model_id = model_id.strip() if isinstance(model_id, str) else ""
        self.region_name = region_name
        self.client = bedrock_client or (
            boto3.client(
                "bedrock-runtime",
                region_name=region_name,
                config=Config(connect_timeout=5, read_timeout=35, retries={"max_attempts": 1}),
            )
            if self.model_id
            else None
        )

    def analyze_and_plan_next_cycle(
        self,
        *,
        run_id: str,
        cycle_index: int,
        max_cycles: int,
        current_plan: CycleIncidentPlan,
        baseline_outcome: Mapping[str, Any],
        sagemaker_forecast: Mapping[str, Any],
        comparison: Mapping[str, Any],
        templates_catalog: list[dict[str, Any]],
        covered_template_ids: list[str],
        validated_playbooks: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Run AT MOST ONE Bedrock Converse call evaluating completed cycle c and planning c+1."""
        evidence_packet = self._build_grounded_evidence_packet(
            run_id=run_id,
            cycle_index=cycle_index,
            max_cycles=max_cycles,
            current_plan=current_plan,
            baseline_outcome=baseline_outcome,
            sagemaker_forecast=sagemaker_forecast,
            comparison=comparison,
            templates_catalog=templates_catalog,
            covered_template_ids=covered_template_ids,
            validated_playbooks=validated_playbooks,
        )

        fallback_tpl = select_deterministic_next_template(
            templates_catalog=templates_catalog,
            covered_template_ids=[*covered_template_ids, current_plan.template_id],
            cycle_index=cycle_index,
        )

        if not self.model_id or self.client is None:
            return self._build_fallback_analysis(
                evidence_packet=evidence_packet,
                fallback_tpl=fallback_tpl,
                current_plan=current_plan,
                baseline_outcome=baseline_outcome,
                sagemaker_forecast=sagemaker_forecast,
                comparison=comparison,
                validated_playbooks=validated_playbooks,
                cycle_index=cycle_index,
                max_cycles=max_cycles,
                director_source="BEDROCK_UNCONFIGURED_DETERMINISTIC_FALLBACK",
                error_code="BEDROCK_MODEL_UNCONFIGURED",
            )

        try:
            response = self.client.converse(
                modelId=self.model_id,
                system=[
                    {
                        "text": (
                            "You are RAILFROST AI Analyst and Open-Ended Scenario Director. "
                            "Evaluate ONLY grounded synthetic telemetry, 5 engines, SageMaker residuals, "
                            "and historical memory (both validated and failed experiments). Never invent "
                            "telemetry. Propose next scenarios via composition_mode='SEED_TEMPLATE' OR "
                            "composition_mode='DYNAMIC_COMPOSED' using strictly bounded approved service IDs "
                            "(DEMO-SVC-101..501), origin stations (DEMO-STN-01..05), and approved disruption types."
                        )
                    }
                ],
                messages=[
                    {
                        "role": "user",
                        "content": [{"text": json.dumps(evidence_packet, ensure_ascii=False)}],
                    }
                ],
                toolConfig={
                    "tools": [_CYCLE_ANALYSIS_TOOL_SPEC],
                    "toolChoice": {"tool": {"name": "submit_cycle_analysis_and_next_plan"}},
                },
                inferenceConfig={"maxTokens": 900, "temperature": 0.1},
            )
            structured, next_plan_obj = self._extract_and_validate_tool_output(
                response=response,
                templates_catalog=templates_catalog,
                covered_template_ids=[*covered_template_ids, current_plan.template_id],
                current_plan=current_plan,
                cycle_index=cycle_index,
                max_cycles=max_cycles,
            )
        except (ClientError, BotoCoreError, TimeoutError, ValueError, KeyError, Exception) as exc:
            return self._build_fallback_analysis(
                evidence_packet=evidence_packet,
                fallback_tpl=fallback_tpl,
                current_plan=current_plan,
                baseline_outcome=baseline_outcome,
                sagemaker_forecast=sagemaker_forecast,
                comparison=comparison,
                validated_playbooks=validated_playbooks,
                cycle_index=cycle_index,
                max_cycles=max_cycles,
                director_source="DETERMINISTIC_FALLBACK_ON_BEDROCK_REJECT",
                error_code=f"BEDROCK_REJECTED:{type(exc).__name__}",
                covered_template_ids=[*covered_template_ids, current_plan.template_id],
            )

        next_adj = SimulationAdjustmentSpec(
            dwell_absorption_bonus_minutes=float(structured["recommended_dwell_bonus_minutes"]),
            staggered_boarding_relief_ratio=float(structured["recommended_boarding_relief_ratio"]),
            pre_transfer_advisory_lead_minutes=float(structured["recommended_advisory_lead_minutes"]),
            adjustment_version=f"sim-adj-ai-c{cycle_index + 1}",
        )
        recalled_summaries = [
            {
                "playbook_id": pb.get("playbook_id"),
                "template_id": pb.get("template_id"),
                "validation_status": pb.get("validation_status", "VALIDATED"),
            }
            for pb in validated_playbooks[:5]
        ]

        return {
            "status": "OK",
            "model_id": self.model_id,
            "invocation_count": 1,
            "director_source": f"BEDROCK:{self.model_id}",
            "composition_mode": str(structured.get("composition_mode", "SEED_TEMPLATE")),
            "analyst_summary": structured["analyst_summary"],
            "executive_summary": structured["analyst_summary"],
            "incident_explanation": structured["incident_explanation"],
            "evidence_findings": [
                structured["incident_explanation"],
                *list(structured["weaknesses_identified"]),
            ],
            "discrepancies": list(structured["discrepancies"]),
            "discrepancies_identified": list(structured["discrepancies"]),
            "uncertainty_notes": list(structured["uncertainty_notes"]),
            "weaknesses_identified": list(structured["weaknesses_identified"]),
            "missing_evidence": list(structured["missing_evidence"]),
            "limitations": list(structured["limitations"]),
            "limitations_disclosed": list(structured["limitations"]),
            "recommended_simulation_adjustments": [
                f"+{next_adj.dwell_absorption_bonus_minutes}m dwell buffer, {int(next_adj.staggered_boarding_relief_ratio * 100)}% staggered relief, +{next_adj.pre_transfer_advisory_lead_minutes}m pre-transfer advisory."
            ],
            "recalled_playbooks": recalled_summaries,
            "recalled_playbook_ids": [str(pb.get("playbook_id")) for pb in validated_playbooks[:5] if pb.get("playbook_id")],
            "recommended_adjustment": next_adj.to_dict(),
            "next_selection_rationale": structured["next_selection_rationale"],
            "next_cycle_plan": next_plan_obj.to_dict() if next_plan_obj else None,
        }

    def _build_grounded_evidence_packet(
        self,
        *,
        run_id: str,
        cycle_index: int,
        max_cycles: int,
        current_plan: CycleIncidentPlan,
        baseline_outcome: Mapping[str, Any],
        sagemaker_forecast: Mapping[str, Any],
        comparison: Mapping[str, Any],
        templates_catalog: list[dict[str, Any]],
        covered_template_ids: list[str],
        validated_playbooks: list[dict[str, Any]],
    ) -> dict[str, Any]:
        used = {*covered_template_ids, current_plan.template_id}
        available = [
            {"template_id": t["template_id"], "category": t["category"], "severity": t["severity"]}
            for t in templates_catalog
            if t["template_id"] not in used
        ] or [
            {"template_id": t["template_id"], "category": t["category"], "severity": t["severity"]}
            for t in templates_catalog
            if t["template_id"] != current_plan.template_id
        ]

        return {
            "run_id": run_id,
            "cycle_index": cycle_index,
            "max_cycles": max_cycles,
            "current_template": current_plan.to_dict(),
            "freshness_status": baseline_outcome["freshness_status"],
            "trains_summary": baseline_outcome["trains"],
            "platforms_summary": [
                {
                    "zone_id": p["zone_id"],
                    "pressure_band": p["pressure_band"],
                    "pressure_ratio": p["pressure_ratio"],
                    "estimated_occupancy": p["estimated_occupancy"],
                    "configured_capacity": p["configured_capacity"],
                }
                for p in baseline_outcome["platforms"]
            ],
            "passenger_summary": baseline_outcome["passenger_summary"],
            "alert_gate_decision": baseline_outcome["engines"]["alert_gate"]["result"]["decision"],
            "sagemaker_status": sagemaker_forecast.get("status"),
            "sagemaker_error_metrics": sagemaker_forecast.get("error_metrics"),
            "baseline_vs_candidate": comparison,
            "prior_validated_playbooks_count": len(validated_playbooks),
            "uncovered_template_choices": available[:10],
        }

    def _extract_and_validate_tool_output(
        self,
        *,
        response: Mapping[str, Any],
        templates_catalog: list[dict[str, Any]],
        covered_template_ids: list[str],
        current_plan: CycleIncidentPlan,
        cycle_index: int,
        max_cycles: int,
    ) -> tuple[dict[str, Any], CycleIncidentPlan | None]:
        content = response.get("output", {}).get("message", {}).get("content", [])
        tool_input: dict[str, Any] | None = None
        for block in content:
            if isinstance(block, Mapping) and "toolUse" in block:
                tu = block["toolUse"]
                if isinstance(tu, Mapping) and isinstance(tu.get("input"), Mapping):
                    tool_input = dict(tu["input"])
                    break
        if tool_input is None:
            raise ValueError("Bedrock Converse response lacked toolUse JSON payload.")
        assert_no_forbidden_pii(tool_input, "bedrock_output")

        next_adj = SimulationAdjustmentSpec(
            dwell_absorption_bonus_minutes=float(tool_input["recommended_dwell_bonus_minutes"]),
            staggered_boarding_relief_ratio=float(tool_input["recommended_boarding_relief_ratio"]),
            pre_transfer_advisory_lead_minutes=float(tool_input["recommended_advisory_lead_minutes"]),
            adjustment_version=f"sim-adj-ai-c{cycle_index + 1}",
        )

        comp_mode = str(tool_input.get("composition_mode") or "SEED_TEMPLATE").strip().upper()
        if comp_mode not in {"SEED_TEMPLATE", "DYNAMIC_COMPOSED"}:
            raise ValueError(f"Unsupported composition_mode '{comp_mode}'.")

        next_plan_obj: CycleIncidentPlan | None = None
        if comp_mode == "DYNAMIC_COMPOSED":
            raw_disruptions = tool_input.get("dynamic_disruptions")
            if not isinstance(raw_disruptions, list) or not raw_disruptions:
                raise ValueError("DYNAMIC_COMPOSED requires non-empty dynamic_disruptions.")
            composed = CycleIncidentPlan.compose_dynamic(
                title=str(tool_input.get("dynamic_title") or "AI Composed Dynamic Challenge"),
                severity=str(tool_input.get("dynamic_severity") or "HIGH"),
                scenario_category=str(tool_input.get("dynamic_category") or "COMPOUND"),
                disruptions=raw_disruptions,
                platform_1_surge=int(tool_input.get("dynamic_platform_1_surge", 20)),
                platform_2_surge=int(tool_input.get("dynamic_platform_2_surge", 15)),
                lift_pf2_status=str(tool_input.get("dynamic_lift_pf2_status") or "UNKNOWN"),
                include_unknown_annex=bool(tool_input.get("dynamic_include_unknown_annex", False)),
                stale_telemetry=bool(tool_input.get("dynamic_stale_telemetry", False)),
                unknown_pf2_baseline=bool(tool_input.get("dynamic_unknown_pf2_baseline", False)),
                unknown_transfer_policy=bool(tool_input.get("dynamic_unknown_transfer_policy", False)),
                conflicting_source=bool(tool_input.get("dynamic_conflicting_source", False)),
                director_source=f"BEDROCK_DYNAMIC_COMPOSE:{self.model_id}",
                candidate_adjustment=next_adj,
            )
            if composed.structure_signature == current_plan.structure_signature:
                raise ValueError("Bedrock dynamic composition repeated exact current scenario structure.")
            if cycle_index < max_cycles:
                next_plan_obj = composed
        else:
            catalog_ids = {t["template_id"] for t in templates_catalog}
            next_tid = str(tool_input.get("next_template_id", "")).strip()
            if next_tid not in catalog_ids:
                raise ValueError(f"Bedrock returned unapproved template ID '{next_tid}'.")
            if len(set(covered_template_ids)) < len(catalog_ids) and next_tid in set(covered_template_ids):
                raise ValueError(f"Bedrock repeated already covered template '{next_tid}'.")
            chosen_tpl = next(t for t in templates_catalog if t["template_id"] == next_tid)
            if cycle_index < max_cycles:
                next_plan_obj = CycleIncidentPlan.from_template_dict(
                    chosen_tpl,
                    director_source=f"BEDROCK:{self.model_id}",
                    candidate_adjustment=next_adj,
                )

        return tool_input, next_plan_obj

    def _build_fallback_analysis(
        self,
        *,
        evidence_packet: Mapping[str, Any],
        fallback_tpl: dict[str, Any],
        current_plan: CycleIncidentPlan,
        baseline_outcome: Mapping[str, Any],
        sagemaker_forecast: Mapping[str, Any],
        comparison: Mapping[str, Any],
        validated_playbooks: list[dict[str, Any]],
        cycle_index: int,
        max_cycles: int,
        director_source: str,
        error_code: str,
        covered_template_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        pax = baseline_outcome["passenger_summary"]
        sm_mae = sagemaker_forecast.get("error_metrics", {}).get("mae_minutes", UNKNOWN_VALUE)
        deltas = comparison.get("deltas", {})
        next_adj = SimulationAdjustmentSpec(
            dwell_absorption_bonus_minutes=2.0,
            staggered_boarding_relief_ratio=0.15,
            pre_transfer_advisory_lead_minutes=4.0,
            adjustment_version=f"sim-adj-fallback-c{cycle_index + 1}",
        )
        used_ids = set(covered_template_ids or []) | {current_plan.template_id}
        all_seeds_covered = len(used_ids) >= 20
        next_plan: CycleIncidentPlan | None = None
        if cycle_index < max_cycles:
            if all_seeds_covered:
                next_plan = compose_deterministic_novel_plan(
                    cycle_index=cycle_index,
                    covered_signatures={current_plan.structure_signature},
                    adjustment=next_adj,
                    director_source=director_source,
                )
            else:
                next_plan = CycleIncidentPlan.from_template_dict(
                    fallback_tpl,
                    director_source=director_source,
                    candidate_adjustment=next_adj,
                )
        missing_ev = [
            f"{z['zone_id']}:{z['reason_code']}"
            for z in baseline_outcome["all_zone_estimates"]
            if z.get("pressure_band") == "UNKNOWN"
        ]
        if current_plan.lift_pf2_status.value != "AVAILABLE":
            missing_ev.append(f"NODE-LIFT-PF2:{current_plan.lift_pf2_status.value}")

        summary_text = (
            f"Evidence summary for Cycle {cycle_index} ({current_plan.template_id}): "
            f"{pax['at_risk_passengers']} AT_RISK passenger cohort members out of {pax['total_passengers']}; "
            f"SageMaker batch MAE vs FOGCAST is {sm_mae} min; candidate adjustment changed AT_RISK passengers by "
            f"{deltas.get('at_risk_passengers_delta', 0)}."
        )
        explanation_text = (
            f"Simulated {len(current_plan.disruptions)} disrupted service(s) across 2 interchange platforms; "
            f"Alert Gate resolved {baseline_outcome['engines']['alert_gate']['result']['decision']}."
        )
        discrepancies_list = [
            f"SageMaker GBDT batch MAE vs deterministic FOGCAST = {sm_mae} min (status={sagemaker_forecast.get('status')})."
        ]
        limitations_list = [
            "Bedrock AI narrative fell back to deterministic evidence synthesis without modifying safety thresholds.",
            "Never represents live railway or NTES/CRIS conditions.",
        ]

        return {
            "status": UNKNOWN_VALUE,
            "model_id": self.model_id or "UNCONFIGURED",
            "invocation_count": 0 if error_code == "BEDROCK_MODEL_UNCONFIGURED" else 1,
            "director_source": director_source,
            "composition_mode": next_plan.composition_mode if next_plan else current_plan.composition_mode,
            "reason_code": error_code,
            "analyst_summary": summary_text,
            "executive_summary": summary_text,
            "incident_explanation": explanation_text,
            "evidence_findings": [explanation_text, *(missing_ev or [])],
            "discrepancies": discrepancies_list,
            "discrepancies_identified": discrepancies_list,
            "uncertainty_notes": [
                "Predictions and engine outcomes strictly reflect synthetic fixtures; unknown facility states are withheld."
            ],
            "weaknesses_identified": missing_ev or ["None detected beyond synthetic corridor limitations."],
            "missing_evidence": missing_ev,
            "limitations": limitations_list,
            "limitations_disclosed": limitations_list,
            "recommended_simulation_adjustments": [
                "Fallback bounded mitigation: +2.0m dwell bonus, 15% staggered boarding relief."
            ],
            "recalled_playbooks": [
                {
                    "playbook_id": pb.get("playbook_id"),
                    "template_id": pb.get("template_id"),
                    "validation_status": pb.get("validation_status", "VALIDATED"),
                }
                for pb in validated_playbooks[:5]
            ],
            "recalled_playbook_ids": [str(pb.get("playbook_id")) for pb in validated_playbooks[:5] if pb.get("playbook_id")],
            "recommended_adjustment": next_adj.to_dict(),
            "next_selection_rationale": (
                f"Selected open-ended {'dynamic' if all_seeds_covered else 'uncovered'} plan "
                f"{next_plan.template_id if next_plan else 'TERMINAL'}."
            ),
            "next_cycle_plan": next_plan.to_dict() if next_plan else None,
        }
