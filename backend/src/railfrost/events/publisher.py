"""EventBridge custom-bus publisher adapter for ScenarioRequested events."""

from __future__ import annotations

import json
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from railfrost.domain.constants import EVENT_SOURCE_COMMAND
from railfrost.domain.exceptions import EventPublishError
from railfrost.events.contracts import EVENT_TYPE_SCENARIO_REQUESTED, ScenarioRequestedEvent
from railfrost.provenance.freshness import parse_utc_iso8601


class EventBridgePublisher:
    """Publishes ScenarioRequested events and strictly checks PutEvents entry results."""

    def __init__(
        self,
        *,
        event_bus_name: str,
        events_client: Any | None = None,
        region_name: str = "ap-south-1",
    ) -> None:
        if not isinstance(event_bus_name, str) or not event_bus_name.strip():
            raise EventPublishError(
                "EVENT_BUS_UNCONFIGURED",
                "EventBridge custom bus name is not configured.",
            )
        self.event_bus_name = event_bus_name.strip()
        self.client = events_client or boto3.client("events", region_name=region_name)

    def publish_scenario_requested(self, event: ScenarioRequestedEvent) -> str:
        """Publish ScenarioRequested and verify FailedEntryCount == 0 and EventId presence."""
        detail_json = json.dumps(
            event.to_dict(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        try:
            response = self.client.put_events(
                Entries=[
                    {
                        "Time": parse_utc_iso8601(event.occurred_at),
                        "Source": EVENT_SOURCE_COMMAND,
                        "DetailType": EVENT_TYPE_SCENARIO_REQUESTED,
                        "Detail": detail_json,
                        "EventBusName": self.event_bus_name,
                    }
                ]
            )
        except (ClientError, BotoCoreError) as exc:
            raise EventPublishError(
                "EVENTBRIDGE_PUT_FAILED",
                "EventBridge PutEvents transport call failed.",
            ) from exc

        failed_count = int(response.get("FailedEntryCount", 0))
        entries = response.get("Entries") or []
        if failed_count != 0 or not entries:
            error_code = (
                entries[0].get("ErrorCode", "UnknownEntryFailure")
                if entries and isinstance(entries[0], dict)
                else "EmptyEntries"
            )
            raise EventPublishError(
                "EVENTBRIDGE_ENTRY_REJECTED",
                f"EventBridge rejected ScenarioRequested publication ({error_code}).",
            )

        entry = entries[0]
        eb_event_id = entry.get("EventId")
        if entry.get("ErrorCode") or not isinstance(eb_event_id, str) or not eb_event_id.strip():
            raise EventPublishError(
                "EVENTBRIDGE_ENTRY_REJECTED",
                "EventBridge entry lacked a valid EventId.",
            )
        return eb_event_id.strip()
