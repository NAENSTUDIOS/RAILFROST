"""Test-only stateful in-memory AWS service emulators for offline Phase 3A tests.

Implements DynamoDB attribute-level conditional expressions, Query sorting,
S3 GetObject responses, EventBridge PutEvents capture/failure injection,
and SQS GetQueueAttributes without touching any live AWS account.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
import io
import json
from pathlib import Path
import re
from typing import Any

from botocore.exceptions import ClientError
from botocore.response import StreamingBody

from railfrost.ml.sagemaker_artifact.code import inference as sm_inference

REPO_ROOT = Path(__file__).resolve().parents[3]
DATASET_DIR = REPO_ROOT / "datasets" / "demo-corridor-v1"
DATASET_V2_DIR = REPO_ROOT / "datasets" / "demo-corridor-v2"
SM_ARTIFACT_DIR = REPO_ROOT / "backend" / "src" / "railfrost" / "ml" / "sagemaker_artifact"


@dataclass
class FakeLambdaContext:
    """Minimal AWS LambdaContext stand-in compatible with Powertools."""

    function_name: str = "railfrost-dev-worker"
    memory_limit_in_mb: int = 256
    invoked_function_arn: str = "arn:aws:lambda:ap-south-1:000000000000:function:railfrost-dev-worker"
    aws_request_id: str = "req-local-test-001"
    remaining_time_ms: int = 18000

    def get_remaining_time_in_millis(self) -> int:
        return self.remaining_time_ms


class InMemoryDynamoDBClient:
    """Low-level DynamoDB client emulator handling keys, conditions, Query, and updates."""

    def __init__(self, *, table_name: str = "railfrost-dev-state") -> None:
        self.table_name = table_name
        self.items: dict[tuple[str, str], dict[str, Any]] = {}
        self.fail_on_operation: dict[str, ClientError] = {}
        self.call_counts: dict[str, int] = {
            "put_item": 0,
            "get_item": 0,
            "update_item": 0,
            "delete_item": 0,
            "query": 0,
            "scan": 0,
            "transact_write_items": 0,
        }

    def _maybe_fail(self, op_key: str) -> None:
        if op_key in self.fail_on_operation:
            raise self.fail_on_operation.pop(op_key)

    @staticmethod
    def _num(attr: dict[str, Any]) -> int | float:
        raw = attr["N"]
        return int(raw) if "." not in raw else float(raw)

    def _evaluate_condition(
        self,
        existing: dict[str, Any] | None,
        cond_expr: str | None,
        attr_names: dict[str, str],
        attr_vals: dict[str, Any],
    ) -> bool:
        if not cond_expr:
            return True
        if cond_expr == "attribute_not_exists(PK)":
            return existing is None
        if cond_expr == "attribute_exists(PK)":
            return existing is not None
        if cond_expr == "attribute_not_exists(PK) OR expires_at < :now":
            if existing is None:
                return True
            exp = existing.get("expires_at")
            return exp is not None and self._num(exp) < self._num(attr_vals[":now"])
        if cond_expr in {
            "attribute_not_exists(scenarios_today) OR scenarios_today < :limit",
            "attribute_not_exists(active_executions) OR active_executions < :limit",
        }:
            attribute = "scenarios_today" if "scenarios_today" in cond_expr else "active_executions"
            return existing is None or attribute not in existing or self._num(
                existing[attribute]
            ) < self._num(attr_vals[":limit"])
        if cond_expr == "judge_active = :true AND owner_sub = :sub":
            return (
                existing is not None
                and existing.get("judge_active") == attr_vals[":true"]
                and existing.get("owner_sub") == attr_vals[":sub"]
            )
        if cond_expr == "active_executions >= :one":
            return (
                existing is not None
                and self._num(existing.get("active_executions", {"N": "0"}))
                >= self._num(attr_vals[":one"])
            )
        if cond_expr == "attribute_not_exists(PK) OR input_hash = :ihash":
            if existing is None:
                return True
            return existing.get("input_hash") == attr_vals[":ihash"]
        if cond_expr == "attribute_exists(PK) AND input_hash = :ihash":
            return existing is not None and existing.get("input_hash") == attr_vals[":ihash"]
        if cond_expr == "attribute_exists(PK) AND input_hash = :ihash AND #state <> :failed":
            state_attr = attr_names.get("#state", "state")
            return (
                existing is not None
                and existing.get("input_hash") == attr_vals[":ihash"]
                and existing.get(state_attr) != attr_vals[":failed"]
            )
        if cond_expr == "attribute_exists(PK) AND #state <> :complete":
            state_attr = attr_names.get("#state", "state")
            return existing is not None and existing.get(state_attr) != attr_vals[":complete"]
        if (
            cond_expr
            == "attribute_exists(PK) AND #state <> :complete AND event_id = :eid AND input_hash = :ihash"
        ):
            state_attr = attr_names.get("#state", "state")
            return (
                existing is not None
                and existing.get(state_attr) != attr_vals[":complete"]
                and existing.get("event_id") == attr_vals[":eid"]
                and existing.get("input_hash") == attr_vals[":ihash"]
            )
        if cond_expr == "attribute_exists(PK) AND #state <> :complete AND #state <> :failed":
            state_attr = attr_names.get("#state", "state")
            return (
                existing is not None
                and existing.get(state_attr) != attr_vals[":complete"]
                and existing.get(state_attr) != attr_vals[":failed"]
            )
        if cond_expr == "attribute_exists(PK) AND #state = :failed":
            state_attr = attr_names.get("#state", "state")
            return existing is not None and existing.get(state_attr) == attr_vals[":failed"]
        if cond_expr == "attribute_exists(PK) AND #state = :running":
            state_attr = attr_names.get("#state", "state")
            return existing is not None and existing.get(state_attr) == attr_vals[":running"]
        if cond_expr == "attribute_exists(PK) AND #state = :paused":
            state_attr = attr_names.get("#state", "state")
            return existing is not None and existing.get(state_attr) == attr_vals[":paused"]
        if (
            cond_expr
            == "attribute_exists(PK) AND redeemed = :false AND revoked = :false AND attempts < :max_att AND expires_at >= :now_ep"
        ):
            return (
                existing is not None
                and existing.get("redeemed", {}).get("BOOL") is False
                and existing.get("revoked", {}).get("BOOL") is False
                and self._num(existing["attempts"]) < self._num(attr_vals[":max_att"])
                and self._num(existing["expires_at"]) >= self._num(attr_vals[":now_ep"])
            )
        if cond_expr == "attribute_exists(PK) AND attempts < :max_att":
            return (
                existing is not None
                and self._num(existing["attempts"]) < self._num(attr_vals[":max_att"])
            )
        if (
            cond_expr
            == "attribute_exists(PK) AND (attribute_not_exists(current_cycle) OR current_cycle = :expected_prev)"
        ):
            if existing is None:
                return False
            if "current_cycle" not in existing:
                return True
            return self._num(existing["current_cycle"]) == self._num(attr_vals[":expected_prev"])
        if (
            cond_expr
            == "attribute_exists(PK) AND (attribute_not_exists(current_cycle) OR current_cycle = :expected_prev) AND (attribute_not_exists(state_version) OR state_version = :expected_sv) AND #state = :expected_state AND (attribute_not_exists(stop_requested) OR stop_requested = :expected_stop)"
        ):
            if existing is None:
                return False
            if "current_cycle" in existing and self._num(existing["current_cycle"]) != self._num(attr_vals[":expected_prev"]):
                return False
            if "state_version" in existing and self._num(existing["state_version"]) != self._num(attr_vals[":expected_sv"]):
                return False
            state_attr = attr_names.get("#state", "state")
            if existing.get(state_attr) != attr_vals[":expected_state"]:
                return False
            if "stop_requested" in existing and existing["stop_requested"] != attr_vals[":expected_stop"]:
                return False
            return True
        if cond_expr == "attribute_exists(PK) AND state_version = :expected_sv":
            return (
                existing is not None
                and "state_version" in existing
                and self._num(existing["state_version"]) == self._num(attr_vals[":expected_sv"])
            )
        if (
            cond_expr
            == "attribute_exists(PK) AND state_version = :expected_sv AND pending_next_dispatch.cycle_event_id = :expected_eid"
        ):
            if existing is None or "state_version" not in existing:
                return False
            if self._num(existing["state_version"]) != self._num(attr_vals[":expected_sv"]):
                return False
            disp = existing.get("pending_next_dispatch", {}).get("M", {})
            return disp.get("cycle_event_id") == attr_vals[":expected_eid"]
        if (
            cond_expr
            == "attribute_exists(PK) AND recovery_status = :pending_act"
        ):
            return existing is not None and existing.get("recovery_status") == attr_vals[":pending_act"]
        if (
            cond_expr
            == "attribute_exists(PK) AND #state = :running AND (attribute_not_exists(state_version) OR state_version = :expected_sv) AND (attribute_not_exists(current_cycle) OR current_cycle = :expected_prev)"
        ):
            if existing is None:
                return False
            state_attr = attr_names.get("#state", "state")
            if existing.get(state_attr) != attr_vals[":running"]:
                return False
            if "state_version" in existing and self._num(existing["state_version"]) != self._num(attr_vals[":expected_sv"]):
                return False
            if "current_cycle" in existing and self._num(existing["current_cycle"]) != self._num(attr_vals[":expected_prev"]):
                return False
            return True
        if (
            cond_expr
            == "attribute_exists(PK) AND #state = :rec_req AND (attribute_not_exists(state_version) OR state_version = :expected_sv)"
        ):
            if existing is None:
                return False
            state_attr = attr_names.get("#state", "state")
            if existing.get(state_attr) != attr_vals[":rec_req"]:
                return False
            if "state_version" in existing and self._num(existing["state_version"]) != self._num(attr_vals[":expected_sv"]):
                return False
            return True
        if (
            cond_expr
            == "attribute_exists(PK) AND (attribute_not_exists(state_version) OR state_version = :expected_sv)"
        ):
            if existing is None:
                return False
            if "state_version" not in existing:
                return True
            return self._num(existing["state_version"]) == self._num(attr_vals[":expected_sv"])
        if (
            cond_expr
            == "attribute_exists(PK) AND #state = :paused AND (attribute_not_exists(state_version) OR state_version = :expected_sv)"
        ):
            if existing is None:
                return False
            state_attr = attr_names.get("#state", "state")
            if existing.get(state_attr) != attr_vals[":paused"]:
                return False
            if "state_version" not in existing:
                return True
            return self._num(existing["state_version"]) == self._num(attr_vals[":expected_sv"])
        if cond_expr == "attribute_not_exists(PK) OR locked = :false OR expires_at < :now":
            if existing is None:
                return True
            if existing.get("locked", {}).get("BOOL") is False:
                return True
            exp = existing.get("expires_at")
            return exp is not None and self._num(exp) < self._num(attr_vals[":now"])
        if (
            cond_expr
            == "attribute_not_exists(runs_started) OR (runs_started < :max_d_runs AND cycles_executed < :max_d_cyc AND ai_calls_used < :max_d_ai)"
        ):
            if existing is None or "runs_started" not in existing:
                return True
            return (
                self._num(existing["runs_started"]) < self._num(attr_vals[":max_d_runs"])
                and self._num(existing.get("cycles_executed", {"N": "0"})) < self._num(attr_vals[":max_d_cyc"])
                and self._num(existing.get("ai_calls_used", {"N": "0"})) < self._num(attr_vals[":max_d_ai"])
            )
        if (
            cond_expr
            == "attribute_not_exists(cycles_executed) OR (cycles_executed < :max_d_cyc AND ai_calls_used < :max_d_ai)"
        ):
            if existing is None or "cycles_executed" not in existing:
                return True
            return (
                self._num(existing["cycles_executed"]) < self._num(attr_vals[":max_d_cyc"])
                and self._num(existing.get("ai_calls_used", {"N": "0"})) < self._num(attr_vals[":max_d_ai"])
            )
        if (
            cond_expr
            == "attribute_not_exists(cycles_executed) OR (cycles_executed < :max_m_cyc AND ai_calls_used < :max_m_ai)"
        ):
            if existing is None or "cycles_executed" not in existing:
                return True
            return (
                self._num(existing["cycles_executed"]) < self._num(attr_vals[":max_m_cyc"])
                and self._num(existing.get("ai_calls_used", {"N": "0"})) < self._num(attr_vals[":max_m_ai"])
            )

        # Powertools Idempotency ConditionExpression:
        # "attribute_not_exists(#id) OR #expiry < :now OR (#status = :inprogress AND attribute_exists(#in_progress_expiry) AND #in_progress_expiry < :now_in_millis)"
        if "attribute_not_exists(#id)" in cond_expr:
            if existing is None:
                return True
            expiry_attr = attr_names["#expiry"]
            status_attr = attr_names["#status"]
            inprog_attr = attr_names["#in_progress_expiry"]
            if expiry_attr in existing and self._num(existing[expiry_attr]) < self._num(attr_vals[":now"]):
                return True
            if (
                existing.get(status_attr) == attr_vals[":inprogress"]
                and inprog_attr in existing
                and self._num(existing[inprog_attr]) < self._num(attr_vals[":now_in_millis"])
            ):
                return True
            return False

        raise NotImplementedError(f"Unsupported test ConditionExpression: {cond_expr}")

    def put_item(self, **kwargs: Any) -> dict[str, Any]:
        self.call_counts["put_item"] += 1
        item = copy.deepcopy(kwargs["Item"])
        pk = item["PK"]["S"]
        sk = item["SK"]["S"]
        if sk == "RESULT#SUMMARY":
            self._maybe_fail("put_result_summary")
        if sk == "META":
            self._maybe_fail("put_meta")
        self._maybe_fail("put_item")

        existing = self.items.get((pk, sk))
        cond_ok = self._evaluate_condition(
            existing,
            kwargs.get("ConditionExpression"),
            kwargs.get("ExpressionAttributeNames") or {},
            kwargs.get("ExpressionAttributeValues") or {},
        )
        if not cond_ok:
            resp: dict[str, Any] = {
                "Error": {
                    "Code": "ConditionalCheckFailedException",
                    "Message": "The conditional request failed",
                }
            }
            if (
                kwargs.get("ReturnValuesOnConditionCheckFailure") == "ALL_OLD"
                and existing is not None
            ):
                resp["Item"] = copy.deepcopy(existing)
            raise ClientError(resp, "PutItem")

        self.items[(pk, sk)] = item
        return {}

    def get_item(self, **kwargs: Any) -> dict[str, Any]:
        self.call_counts["get_item"] += 1
        self._maybe_fail("get_item")
        key = kwargs["Key"]
        pk = key["PK"]["S"]
        sk = key["SK"]["S"]
        found = self.items.get((pk, sk))
        if found is None:
            return {}
        return {"Item": copy.deepcopy(found)}

    def delete_item(self, **kwargs: Any) -> dict[str, Any]:
        self.call_counts["delete_item"] += 1
        key = kwargs["Key"]
        self.items.pop((key["PK"]["S"], key["SK"]["S"]), None)
        return {}

    def _apply_update_to_target(
        self,
        *,
        pk: str,
        sk: str,
        existing: dict[str, Any] | None,
        update_expr: str,
        attr_names: dict[str, str],
        attr_vals: dict[str, Any],
    ) -> dict[str, Any]:
        target = copy.deepcopy(existing) if existing is not None else {"PK": {"S": pk}, "SK": {"S": sk}}
        expr = update_expr.strip()
        if not expr.startswith("SET "):
            raise NotImplementedError(f"Unsupported UpdateExpression: {expr}")
        assignments = expr[4:]
        parts: list[str] = []
        depth = 0
        start = 0
        for idx, ch in enumerate(assignments):
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif ch == "," and depth == 0:
                parts.append(assignments[start:idx].strip())
                start = idx + 1
        parts.append(assignments[start:].strip())

        for assign in parts:
            lhs, rhs = [piece.strip() for piece in assign.split("=", 1)]
            attr_name = attr_names.get(lhs, lhs)
            if rhs.startswith("list_append("):
                inner = rhs[len("list_append(") : -1]
                d = 0
                split_idx = -1
                for i, ch in enumerate(inner):
                    if ch == "(":
                        d += 1
                    elif ch == ")":
                        d -= 1
                    elif ch == "," and d == 0:
                        split_idx = i
                        break
                arg1 = inner[:split_idx].strip()
                arg2 = inner[split_idx + 1 :].strip()
                if arg1.startswith("if_not_exists("):
                    ine_inner = arg1[len("if_not_exists(") : -1]
                    ine_field, ine_default = [x.strip() for x in ine_inner.split(",", 1)]
                    ine_field_resolved = attr_names.get(ine_field, ine_field)
                    base_list = copy.deepcopy(
                        target.get(ine_field_resolved, attr_vals[ine_default])["L"]
                    )
                else:
                    arg1_resolved = attr_names.get(arg1, arg1)
                    base_list = copy.deepcopy(target[arg1_resolved]["L"])
                append_items = copy.deepcopy(attr_vals[arg2]["L"])
                target[attr_name] = {"L": base_list + append_items}
            else:
                ine_plus_match = re.match(
                    r"^if_not_exists\(\s*([A-Za-z0-9_#]+)\s*,\s*(:[A-Za-z0-9_]+)\s*\)\s*\+\s*(:[A-Za-z0-9_]+)$",
                    rhs,
                )
                ine_match = re.match(
                    r"^if_not_exists\(\s*([A-Za-z0-9_#]+)\s*,\s*(:[A-Za-z0-9_]+)\s*\)$",
                    rhs,
                )
                if ine_plus_match:
                    base_attr = attr_names.get(ine_plus_match.group(1), ine_plus_match.group(1))
                    default_num = self._num(attr_vals[ine_plus_match.group(2)])
                    delta_val = self._num(attr_vals[ine_plus_match.group(3)])
                    cur_num = self._num(target[base_attr]) if base_attr in target else default_num
                    target[attr_name] = {"N": str(cur_num + delta_val)}
                elif ine_match:
                    base_attr = attr_names.get(ine_match.group(1), ine_match.group(1))
                    default_val = copy.deepcopy(attr_vals[ine_match.group(2)])
                    target[attr_name] = copy.deepcopy(target[base_attr]) if base_attr in target else default_val
                else:
                    arith_match = re.match(r"^([A-Za-z0-9_#]+)\s*\+\s*(:[A-Za-z0-9_]+)$", rhs)
                    if arith_match:
                        base_attr = attr_names.get(arith_match.group(1), arith_match.group(1))
                        delta_val = self._num(attr_vals[arith_match.group(2)])
                        cur_num = self._num(target.get(base_attr, {"N": "0"}))
                        target[attr_name] = {"N": str(cur_num + delta_val)}
                    else:
                        arith_sub_match = re.match(
                            r"^([A-Za-z0-9_#]+)\s*-\s*(:[A-Za-z0-9_]+)$", rhs
                        )
                        if arith_sub_match:
                            base_attr = attr_names.get(
                                arith_sub_match.group(1), arith_sub_match.group(1)
                            )
                            delta_val = self._num(attr_vals[arith_sub_match.group(2)])
                            cur_num = self._num(target.get(base_attr, {"N": "0"}))
                            target[attr_name] = {"N": str(cur_num - delta_val)}
                            continue
                        val_copy = copy.deepcopy(attr_vals[rhs])
                        if "." in attr_name:
                            parent, child = attr_name.split(".", 1)
                            parent_resolved = attr_names.get(parent, parent)
                            child_resolved = attr_names.get(child, child)
                            if parent_resolved not in target or "M" not in target[parent_resolved]:
                                target[parent_resolved] = {"M": {}}
                            target[parent_resolved]["M"][child_resolved] = val_copy
                        else:
                            target[attr_name] = val_copy
        return target

    def update_item(self, **kwargs: Any) -> dict[str, Any]:
        self.call_counts["update_item"] += 1
        self._maybe_fail("update_item")
        key = kwargs["Key"]
        pk = key["PK"]["S"]
        sk = key["SK"]["S"]
        existing = self.items.get((pk, sk))
        attr_names = kwargs.get("ExpressionAttributeNames") or {}
        attr_vals = kwargs.get("ExpressionAttributeValues") or {}
        if not self._evaluate_condition(
            existing, kwargs.get("ConditionExpression"), attr_names, attr_vals
        ):
            raise ClientError(
                {
                    "Error": {
                        "Code": "ConditionalCheckFailedException",
                        "Message": "The conditional request failed",
                    }
                },
                "UpdateItem",
            )

        target = self._apply_update_to_target(
            pk=pk,
            sk=sk,
            existing=existing,
            update_expr=kwargs["UpdateExpression"],
            attr_names=attr_names,
            attr_vals=attr_vals,
        )
        self.items[(pk, sk)] = target
        return {}

    def transact_write_items(self, **kwargs: Any) -> dict[str, Any]:
        """Atomic multi-item transaction emulator with full condition-check rollback."""
        self.call_counts["transact_write_items"] += 1
        self._maybe_fail("transact_write_items")
        transact_items = kwargs.get("TransactItems", [])
        working = copy.deepcopy(self.items)

        for entry in transact_items:
            if "Put" in entry:
                spec = entry["Put"]
                item = copy.deepcopy(spec["Item"])
                pk, sk = item["PK"]["S"], item["SK"]["S"]
                if not self._evaluate_condition(
                    working.get((pk, sk)),
                    spec.get("ConditionExpression"),
                    spec.get("ExpressionAttributeNames") or {},
                    spec.get("ExpressionAttributeValues") or {},
                ):
                    raise ClientError(
                        {
                            "Error": {
                                "Code": "TransactionCanceledException",
                                "Message": "Transaction cancelled due to conditional check failure.",
                            }
                        },
                        "TransactWriteItems",
                    )
                working[(pk, sk)] = item
            elif "Update" in entry:
                spec = entry["Update"]
                key = spec["Key"]
                pk, sk = key["PK"]["S"], key["SK"]["S"]
                existing = working.get((pk, sk))
                attr_names = spec.get("ExpressionAttributeNames") or {}
                attr_vals = spec.get("ExpressionAttributeValues") or {}
                if not self._evaluate_condition(
                    existing, spec.get("ConditionExpression"), attr_names, attr_vals
                ):
                    raise ClientError(
                        {
                            "Error": {
                                "Code": "TransactionCanceledException",
                                "Message": "Transaction cancelled due to conditional check failure.",
                            }
                        },
                        "TransactWriteItems",
                    )
                working[(pk, sk)] = self._apply_update_to_target(
                    pk=pk,
                    sk=sk,
                    existing=existing,
                    update_expr=spec["UpdateExpression"],
                    attr_names=attr_names,
                    attr_vals=attr_vals,
                )
            else:
                raise NotImplementedError(f"Unsupported TransactItem: {list(entry.keys())}")

        self.items = working
        return {}

    def query(self, **kwargs: Any) -> dict[str, Any]:
        self.call_counts["query"] += 1
        self._maybe_fail("query")
        pk = kwargs["ExpressionAttributeValues"][":pk"]["S"]
        matching = [
            copy.deepcopy(item)
            for (item_pk, _), item in self.items.items()
            if item_pk == pk
        ]
        if "begins_with(SK, :prefix)" in str(kwargs.get("KeyConditionExpression", "")):
            prefix = kwargs["ExpressionAttributeValues"][":prefix"]["S"]
            matching = [
                item for item in matching if item["SK"]["S"].startswith(prefix)
            ]
        reverse = not kwargs.get("ScanIndexForward", True)
        matching.sort(key=lambda item: item["SK"]["S"], reverse=reverse)
        limit = kwargs.get("Limit")
        if limit is not None:
            matching = matching[: int(limit)]
        return {"Items": matching}

    def scan(self, **kwargs: Any) -> dict[str, Any]:
        self.call_counts["scan"] += 1
        raise AssertionError("DynamoDB Scan must never be used in RAILFROST.")


class InMemoryS3Client:
    """In-memory S3 GetObject emulator populated with explicit fixture bytes."""

    def __init__(
        self,
        *,
        bucket_name: str = "railfrost-dev-fixtures",
        dataset_version: str = "demo-corridor-v1",
    ) -> None:
        self.bucket_name = bucket_name
        self.objects: dict[tuple[str, str], bytes] = {}
        self.fail_on_key: dict[str, ClientError] = {}
        self.get_calls: list[tuple[str, str]] = []
        for path in DATASET_DIR.glob("*.json"):
            self.objects[(bucket_name, f"{dataset_version}/{path.name}")] = path.read_bytes()
        if DATASET_V2_DIR.exists():
            for path in DATASET_V2_DIR.glob("*.json"):
                self.objects[(bucket_name, f"demo-corridor-v2/{path.name}")] = path.read_bytes()

    def get_object(self, **kwargs: Any) -> dict[str, Any]:
        bucket = kwargs["Bucket"]
        key = kwargs["Key"]
        self.get_calls.append((bucket, key))
        if key in self.fail_on_key:
            raise self.fail_on_key[key]
        raw = self.objects.get((bucket, key))
        if raw is None:
            raise ClientError(
                {"Error": {"Code": "NoSuchKey", "Message": "The specified key does not exist."}},
                "GetObject",
            )
        return {"Body": StreamingBody(io.BytesIO(raw), len(raw))}


class InMemoryEventBridgeClient:
    """In-memory EventBridge PutEvents emulator capturing events into SQS envelopes."""

    def __init__(self, *, event_bus_name: str = "railfrost-dev-scenarios") -> None:
        self.event_bus_name = event_bus_name
        self.published_entries: list[dict[str, Any]] = []
        self.next_response_override: dict[str, Any] | None = None
        self.next_client_error: ClientError | None = None
        self._counter = 0

    def put_events(self, **kwargs: Any) -> dict[str, Any]:
        if self.next_client_error is not None:
            err = self.next_client_error
            self.next_client_error = None
            raise err
        if self.next_response_override is not None:
            resp = self.next_response_override
            self.next_response_override = None
            return resp

        entries = kwargs.get("Entries", [])
        out_entries: list[dict[str, Any]] = []
        for entry in entries:
            self._counter += 1
            eb_id = f"eb-evt-{self._counter:04d}"
            self.published_entries.append(copy.deepcopy(entry))
            out_entries.append({"EventId": eb_id})
        return {"FailedEntryCount": 0, "Entries": out_entries}

    def to_sqs_records(
        self,
        *,
        receive_count: int = 1,
        event_source_arn: str = "arn:aws:sqs:ap-south-1:000000000000:railfrost-dev-scenario-queue",
    ) -> list[dict[str, Any]]:
        """Convert captured EventBridge entries into standard or DLQ SQS event records."""
        records: list[dict[str, Any]] = []
        for idx, entry in enumerate(self.published_entries, start=1):
            envelope = {
                "version": "0",
                "id": f"eb-msg-{idx:04d}",
                "detail-type": entry["DetailType"],
                "source": entry["Source"],
                "account": "000000000000",
                "time": "2026-12-17T03:05:01Z",
                "region": "ap-south-1",
                "resources": [],
                "detail": json.loads(entry["Detail"]),
            }
            records.append(
                {
                    "messageId": f"sqs-msg-{idx:04d}",
                    "receiptHandle": f"rh-{idx:04d}",
                    "body": json.dumps(envelope),
                    "attributes": {"ApproximateReceiveCount": str(receive_count)},
                    "messageAttributes": {},
                    "md5OfBody": "",
                    "eventSource": "aws:sqs",
                    "eventSourceARN": event_source_arn,
                    "awsRegion": "ap-south-1",
                }
            )
        return records

    def to_dlq_sqs_records(self, *, receive_count: int = 3) -> list[dict[str, Any]]:
        """Convert captured EventBridge entries into DLQ-sourced SQS records."""
        return self.to_sqs_records(
            receive_count=receive_count,
            event_source_arn="arn:aws:sqs:ap-south-1:000000000000:railfrost-dev-scenario-dlq",
        )

    def to_eventbridge_dlq_sqs_records(
        self,
        *,
        error_code: str = "ERROR_FROM_TARGET",
        error_message: str = "Target SQS queue unavailable after EventBridge RetryPolicy.",
        rule_arn: str = "arn:aws:events:ap-south-1:000000000000:rule/railfrost-dev-scenarios/railfrost-dev-scenario-requested",
        target_arn: str = "arn:aws:sqs:ap-south-1:000000000000:railfrost-dev-scenario-queue",
    ) -> list[dict[str, Any]]:
        """Convert captured EventBridge entries into EventBridge target-failure DLQ SQS records."""
        records = self.to_sqs_records(
            receive_count=1,
            event_source_arn="arn:aws:sqs:ap-south-1:000000000000:railfrost-dev-scenario-dlq",
        )
        for rec in records:
            rec["messageAttributes"] = {
                "ERROR_CODE": {"stringValue": error_code, "dataType": "String"},
                "ERROR_MESSAGE": {"stringValue": error_message, "dataType": "String"},
                "RULE_ARN": {"stringValue": rule_arn, "dataType": "String"},
                "TARGET_ARN": {"stringValue": target_arn, "dataType": "String"},
            }
        return records


class InMemorySQSClient:
    """In-memory SQS client supporting GetQueueAttributes and SendMessage delay capture."""

    def __init__(self, *, visible: int = 0, not_visible: int = 0) -> None:
        self.visible = visible
        self.not_visible = not_visible
        self.sent_messages: list[dict[str, Any]] = []
        self.next_send_error: ClientError | None = None

    def get_queue_attributes(self, **kwargs: Any) -> dict[str, Any]:
        return {
            "Attributes": {
                "ApproximateNumberOfMessages": str(self.visible),
                "ApproximateNumberOfMessagesNotVisible": str(self.not_visible),
            }
        }

    def send_message(self, **kwargs: Any) -> dict[str, Any]:
        if self.next_send_error is not None:
            err = self.next_send_error
            self.next_send_error = None
            raise err
        self.sent_messages.append(copy.deepcopy(kwargs))
        return {"MessageId": f"sqs-sent-{len(self.sent_messages):04d}"}


class FakeCognitoIdpClient:
    """In-memory Cognito IDP emulator for PostConfirmation passenger group assignment."""

    def __init__(self) -> None:
        self.group_assignments: list[dict[str, str]] = []

    def admin_add_user_to_group(self, **kwargs: Any) -> dict[str, Any]:
        self.group_assignments.append(
            {
                "UserPoolId": str(kwargs["UserPoolId"]),
                "Username": str(kwargs["Username"]),
                "GroupName": str(kwargs["GroupName"]),
            }
        )
        return {}


class FakeSageMakerRuntimeClient:
    """In-memory SageMaker Runtime emulator invoking the real pure-JSON GBDT inference module."""

    def __init__(self) -> None:
        self.invocations: list[dict[str, Any]] = []
        self.fail_error: ClientError | None = None
        self._model = sm_inference.model_fn(str(SM_ARTIFACT_DIR))

    def invoke_endpoint(self, **kwargs: Any) -> dict[str, Any]:
        self.invocations.append(copy.deepcopy(kwargs))
        if self.fail_error is not None:
            err = self.fail_error
            self.fail_error = None
            raise err
        parsed = sm_inference.input_fn(
            kwargs["Body"], kwargs.get("ContentType", "application/json")
        )
        pred = sm_inference.predict_fn(parsed, self._model)
        out_bytes = sm_inference.output_fn(pred, kwargs.get("Accept", "application/json")).encode(
            "utf-8"
        )
        return {"Body": StreamingBody(io.BytesIO(out_bytes), len(out_bytes))}


class FakeBedrockRuntimeClient:
    """In-memory Bedrock Runtime Converse emulator returning strict toolUse JSON or fault responses."""

    def __init__(self, queued_outputs: list[dict[str, Any]] | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.queued_outputs: list[dict[str, Any]] = list(queued_outputs or [])
        self.fail_error: ClientError | None = None

    def converse(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(copy.deepcopy(kwargs))
        if self.fail_error is not None:
            err = self.fail_error
            self.fail_error = None
            raise err
        if self.queued_outputs:
            tool_input = self.queued_outputs.pop(0)
        else:
            tool_input = {
                "analyst_summary": "Corridor fog & interchange dwell bottleneck quantified from engine telemetry.",
                "incident_explanation": "All 5 coupled engines executed within bounded synthetic assumptions.",
                "discrepancies": ["SageMaker GBDT vs deterministic FOGCAST delta tracked cleanly."],
                "uncertainty_notes": ["Synthetic corridor timings and capacities preserve explicit UNKNOWN semantics."],
                "weaknesses_identified": ["Evaluate +2.0m dwell absorption & 15% staggered boarding relief."],
                "missing_evidence": [],
                "limitations": ["Synthetic 5-train, 2-platform, 500-passenger corridor fixture only."],
                "recommended_dwell_bonus_minutes": 2.0,
                "recommended_boarding_relief_ratio": 0.15,
                "recommended_advisory_lead_minutes": 4.0,
                "composition_mode": "DYNAMIC_COMPOSED",
                "dynamic_title": "AI Composed Dynamic Fog + Concourse Conflict",
                "dynamic_severity": "HIGH",
                "dynamic_category": "RARE_CONFLICT",
                "dynamic_disruptions": [
                    {
                        "disruption_type": "DENSE_WINTER_FOG",
                        "affected_service_id": "DEMO-SVC-101",
                        "origin_station_id": "DEMO-STN-01",
                        "seed_delay_minutes": 36,
                    },
                    {
                        "disruption_type": "CORRIDOR_VISIBILITY_DROP",
                        "affected_service_id": "DEMO-SVC-401",
                        "origin_station_id": "DEMO-STN-02",
                        "seed_delay_minutes": 28,
                    },
                ],
                "dynamic_platform_1_surge": 25,
                "dynamic_platform_2_surge": 20,
                "dynamic_lift_pf2_status": "UNKNOWN",
                "dynamic_include_unknown_annex": True,
                "dynamic_stale_telemetry": False,
                "dynamic_unknown_pf2_baseline": False,
                "dynamic_unknown_transfer_policy": False,
                "dynamic_conflicting_source": True,
                "next_selection_rationale": "Compose unseen multi-train conflict outside the fixed 20 seed examples.",
            }
        return {
            "output": {
                "message": {
                    "role": "assistant",
                    "content": [
                        {
                            "toolUse": {
                                "toolUseId": f"tooluse_{len(self.calls):03d}",
                                "name": "emit_cycle_analysis",
                                "input": tool_input,
                            }
                        }
                    ],
                }
            }
        }
