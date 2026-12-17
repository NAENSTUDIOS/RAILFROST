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
from typing import Any

from botocore.exceptions import ClientError
from botocore.response import StreamingBody

REPO_ROOT = Path(__file__).resolve().parents[3]
DATASET_DIR = REPO_ROOT / "datasets" / "demo-corridor-v1"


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

        target = copy.deepcopy(existing) if existing is not None else {"PK": {"S": pk}, "SK": {"S": sk}}
        update_expr = kwargs["UpdateExpression"].strip()
        if not update_expr.startswith("SET "):
            raise NotImplementedError(f"Unsupported UpdateExpression: {update_expr}")
        assignments = update_expr[4:]
        # Split top-level comma assignments cleanly (handling list_append(if_not_exists(a, b), c)).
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
                # list_append(if_not_exists(field, :empty), :items)
                inner = rhs[len("list_append(") : -1]
                # Find comma splitting the two args at depth 0 inside inner.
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
                target[attr_name] = copy.deepcopy(attr_vals[rhs])

        self.items[(pk, sk)] = target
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


class InMemorySQSClient:
    """In-memory SQS client supporting GetQueueAttributes for DLQ visibility."""

    def __init__(self, *, visible: int = 0, not_visible: int = 0) -> None:
        self.visible = visible
        self.not_visible = not_visible

    def get_queue_attributes(self, **kwargs: Any) -> dict[str, Any]:
        return {
            "Attributes": {
                "ApproximateNumberOfMessages": str(self.visible),
                "ApproximateNumberOfMessagesNotVisible": str(self.not_visible),
            }
        }
