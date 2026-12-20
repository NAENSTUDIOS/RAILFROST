"""Private S3 adapter for versioned RAILFROST synthetic corridor datasets."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from railfrost.domain.constants import (
    DATASET_VERSION,
    DataMode,
    REQUIRED_INCIDENT_TEMPLATES_COUNT,
    REQUIRED_PLATFORMS_COUNT,
    REQUIRED_TRAIN_SERVICES_COUNT,
    SIMULATION_DATASET_VERSION,
    SYNTHETIC_PASSENGER_COHORT_TOTAL,
)
from railfrost.domain.exceptions import (
    ContractValidationError,
    DatasetLoadError,
    ResourceNotFoundError,
)
from railfrost.provenance.freshness import parse_utc_iso8601
from railfrost.schemas.scenario import assert_no_forbidden_pii

REQUIRED_DATASET_FILES: tuple[str, ...] = (
    "dataset_metadata.json",
    "stations.json",
    "services.json",
    "station_graphs.json",
    "baseline_counts.json",
)

REQUIRED_V2_SIMULATION_FILES: tuple[str, ...] = (
    "dataset_metadata.json",
    "stations.json",
    "services.json",
    "station_graphs.json",
    "baseline_counts.json",
    "passenger_cohorts.json",
    "incident_templates.json",
)


@dataclass(frozen=True, slots=True)
class CorridorDatasetBundle:
    """Validated versioned synthetic corridor dataset loaded from private S3."""

    dataset_version: str
    metadata: dict[str, Any]
    stations: dict[str, Any]
    services: dict[str, Any]
    station_graphs: dict[str, Any]
    baseline_counts: dict[str, Any]
    passenger_cohorts: dict[str, Any] | None = None
    incident_templates: dict[str, Any] | None = None
    interchange_connections: dict[Any, Any] = field(default_factory=dict)

    def get_corridor_payload(self, corridor_id: str) -> dict[str, Any]:
        """Return read-only corridor summary matching GET /v1/corridors/{corridorId}."""
        expected_corridor = self.stations.get("corridor_id")
        if corridor_id != expected_corridor:
            raise ResourceNotFoundError(
                "CORRIDOR_NOT_FOUND",
                f"Corridor '{corridor_id}' does not exist in dataset '{self.dataset_version}'.",
            )
        return {
            "corridor_id": expected_corridor,
            "corridor_name": self.stations.get("corridor_name"),
            "stations": self.stations["stations"],
            "services": self.services["services"],
            "propagation_defaults": self.services.get("propagation_defaults", {}),
            "default_transfer_policy": self.services.get("default_transfer_policy", {}),
        }

    def get_station_graph(self, station_id: str) -> dict[str, Any]:
        """Return station accessibility graph for station_id or raise ResourceNotFoundError."""
        for graph in self.station_graphs.get("station_graphs", []):
            if graph.get("station_id") == station_id:
                return dict(graph)
        raise ResourceNotFoundError(
            "STATION_GRAPH_NOT_FOUND",
            f"No station graph found for station '{station_id}' in '{self.dataset_version}'.",
        )

    def get_station_zones_payload(self, station_id: str) -> dict[str, Any]:
        """Return read-only station zones and baseline counts matching GET /v1/stations/{stationId}/zones."""
        target_station = next(
            (st for st in self.stations.get("stations", []) if st.get("station_id") == station_id),
            None,
        )
        if target_station is None:
            raise ResourceNotFoundError(
                "STATION_NOT_FOUND",
                f"Station '{station_id}' does not exist in dataset '{self.dataset_version}'.",
            )
        baselines_by_zone = {
            item.get("zone_id"): item
            for item in self.baseline_counts.get("zone_baselines", [])
            if item.get("station_id") == station_id
        }
        zones_with_baselines = []
        for zone in target_station.get("zones", []):
            z_id = zone.get("zone_id")
            zones_with_baselines.append(
                {
                    **zone,
                    "baseline": baselines_by_zone.get(z_id),
                }
            )
        return {
            "corridor_id": self.stations.get("corridor_id"),
            "station_id": station_id,
            "station_name": target_station.get("station_name"),
            "fog_risk_profile": target_station.get("fog_risk_profile"),
            "zones": zones_with_baselines,
        }


def build_s3_object_key(dataset_version: str, filename: str) -> str:
    """Return canonical private S3 fixture object key '<dataset_version>/<filename>'."""
    return f"{dataset_version.strip()}/{filename.strip()}"


def validate_dataset_document(
    payload: Any,
    *,
    expected_dataset_version: str,
    filename: str,
) -> dict[str, Any]:
    """Strictly validate a parsed dataset JSON document loaded from S3."""
    if not isinstance(payload, dict):
        raise DatasetLoadError(
            "INVALID_DATASET_SCHEMA",
            f"Dataset object '{filename}' must be a JSON object.",
        )
    if payload.get("dataset_version") != expected_dataset_version:
        raise DatasetLoadError(
            "DATASET_VERSION_MISMATCH",
            f"Dataset object '{filename}' dataset_version does not match '{expected_dataset_version}'.",
        )
    if payload.get("data_mode") != DataMode.DEMO_DATA.value:
        raise DatasetLoadError(
            "INVALID_DATASET_MODE",
            f"Dataset object '{filename}' must declare data_mode DEMO_DATA.",
        )
    limitations = payload.get("limitations")
    if not isinstance(limitations, list) or not limitations:
        raise DatasetLoadError(
            "MISSING_DATASET_LIMITATIONS",
            f"Dataset object '{filename}' must declare explicit limitations.",
        )
    source_ts = payload.get("source_timestamp")
    if source_ts is not None:
        parse_utc_iso8601(str(source_ts))
    assert_no_forbidden_pii(payload, filename)

    required_top_keys = {
        "dataset_metadata.json": ("required_objects", "corridor_id"),
        "stations.json": ("corridor_id", "stations"),
        "services.json": ("corridor_id", "services"),
        "station_graphs.json": ("station_graphs",),
        "baseline_counts.json": ("zone_baselines",),
        "passenger_cohorts.json": ("corridor_id", "total_passengers", "cohorts"),
        "incident_templates.json": ("corridor_id", "templates"),
    }
    for req_key in required_top_keys.get(filename, ()):
        if req_key not in payload:
            raise DatasetLoadError(
                "INVALID_DATASET_SCHEMA",
                f"Dataset object '{filename}' missing required key '{req_key}'.",
            )
    if filename == "passenger_cohorts.json":
        cohorts = payload.get("cohorts")
        if not isinstance(cohorts, list) or not cohorts:
            raise DatasetLoadError("INVALID_DATASET_SCHEMA", "passenger_cohorts.json must include non-empty cohorts.")
        total_sum = sum(int(c.get("passenger_count", 0)) for c in cohorts if isinstance(c, dict))
        if payload.get("total_passengers") != SYNTHETIC_PASSENGER_COHORT_TOTAL or total_sum != SYNTHETIC_PASSENGER_COHORT_TOTAL:
            raise DatasetLoadError(
                "INVALID_DATASET_SCHEMA",
                f"passenger_cohorts.json must total exactly {SYNTHETIC_PASSENGER_COHORT_TOTAL} passengers.",
            )
    if filename == "incident_templates.json":
        templates = payload.get("templates")
        if not isinstance(templates, list) or len(templates) != REQUIRED_INCIDENT_TEMPLATES_COUNT:
            raise DatasetLoadError(
                "INVALID_DATASET_SCHEMA",
                f"incident_templates.json must define exactly {REQUIRED_INCIDENT_TEMPLATES_COUNT} templates.",
            )
    return payload


class S3FixtureRepository:
    """Private S3 adapter retrieving versioned fixtures without local fallback."""

    def __init__(
        self,
        *,
        bucket_name: str,
        s3_client: Any | None = None,
        region_name: str = "ap-south-1",
    ) -> None:
        if not isinstance(bucket_name, str) or not bucket_name.strip():
            raise DatasetLoadError(
                "FIXTURES_BUCKET_UNCONFIGURED",
                "Private S3 fixtures bucket is not configured.",
            )
        self.bucket_name = bucket_name.strip()
        self.client = s3_client or boto3.client("s3", region_name=region_name)

    def _get_json_object(self, *, dataset_version: str, filename: str) -> dict[str, Any]:
        object_key = build_s3_object_key(dataset_version, filename)
        try:
            response = self.client.get_object(
                Bucket=self.bucket_name,
                Key=object_key,
            )
        except ClientError as exc:
            error_code = exc.response.get("Error", {}).get("Code", "S3Error")
            if error_code in {"NoSuchKey", "404", "NotFound"}:
                raise DatasetLoadError(
                    "DATASET_OBJECT_MISSING",
                    f"Required fixture object '{object_key}' is missing in private S3.",
                ) from exc
            raise DatasetLoadError(
                "DATASET_S3_ERROR",
                f"Failed to retrieve fixture '{object_key}' from private S3 ({error_code}).",
            ) from exc
        except BotoCoreError as exc:
            raise DatasetLoadError(
                "DATASET_S3_ERROR",
                f"S3 transport error retrieving fixture '{object_key}'.",
            ) from exc

        body = response.get("Body")
        if body is None:
            raise DatasetLoadError(
                "DATASET_EMPTY_BODY",
                f"S3 object '{object_key}' returned an empty body.",
            )
        raw_bytes = body.read()
        try:
            parsed = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise DatasetLoadError(
                "INVALID_DATASET_JSON",
                f"Fixture object '{object_key}' does not contain valid UTF-8 JSON.",
            ) from exc

        return validate_dataset_document(
            parsed,
            expected_dataset_version=dataset_version,
            filename=filename,
        )

    def load_dataset_bundle(
        self, dataset_version: str = DATASET_VERSION
    ) -> CorridorDatasetBundle:
        """Load and validate all versioned dataset objects from private S3."""
        clean_version = dataset_version.strip() if isinstance(dataset_version, str) else ""
        if clean_version not in {DATASET_VERSION, SIMULATION_DATASET_VERSION}:
            raise ContractValidationError(
                "UNSUPPORTED_DATASET_VERSION",
                f"Unsupported dataset_version '{clean_version}'.",
            )

        required_files = (
            REQUIRED_V2_SIMULATION_FILES
            if clean_version == SIMULATION_DATASET_VERSION
            else REQUIRED_DATASET_FILES
        )
        loaded: dict[str, dict[str, Any]] = {}
        for filename in required_files:
            loaded[filename] = self._get_json_object(
                dataset_version=clean_version,
                filename=filename,
            )

        if clean_version == SIMULATION_DATASET_VERSION:
            services = loaded["services.json"].get("services", [])
            platforms = loaded["stations.json"].get("platforms", [])
            if len(services) != REQUIRED_TRAIN_SERVICES_COUNT:
                raise DatasetLoadError(
                    "INVALID_DATASET_SCHEMA",
                    f"{clean_version} must define exactly {REQUIRED_TRAIN_SERVICES_COUNT} services.",
                )
            if len(platforms) != REQUIRED_PLATFORMS_COUNT:
                raise DatasetLoadError(
                    "INVALID_DATASET_SCHEMA",
                    f"{clean_version} must define exactly {REQUIRED_PLATFORMS_COUNT} hub platforms.",
                )

        from railfrost.network.models import InterchangeConnection, RailwayDataStatus

        interchange_connections: dict[Any, Any] = {}
        raw_stations = loaded["stations.json"].get("stations", [])
        for st in raw_stations:
            st_id = st.get("station_id")
            if not st_id:
                continue
            is_hub = bool(st.get("is_interchange") or st.get("role") == "INTERCHANGE" or st_id == "DEMO-STN-03")
            if is_hub:
                interchange_connections[st_id] = InterchangeConnection(
                    connection_id=f"IC-{st_id}",
                    from_station_id=st_id,
                    to_station_id=f"{st_id}-TRANSFER",
                    minimum_transfer_minutes=int(st.get("minimum_transfer_minutes", 8)),
                    walking_path_status=RailwayDataStatus.VERIFIED.value,
                    walking_distance_meters=float(st.get("transfer_distance_meters", 180.0)),
                    evidence_ref=f"synthetic:{clean_version}/station_graphs.json#{st_id}",
                )

        return CorridorDatasetBundle(
            dataset_version=clean_version,
            metadata=loaded["dataset_metadata.json"],
            stations=loaded["stations.json"],
            services=loaded["services.json"],
            station_graphs=loaded["station_graphs.json"],
            baseline_counts=loaded["baseline_counts.json"],
            passenger_cohorts=loaded.get("passenger_cohorts.json"),
            incident_templates=loaded.get("incident_templates.json"),
            interchange_connections=interchange_connections,
        )
